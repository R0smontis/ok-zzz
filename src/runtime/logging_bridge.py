"""Forward engine progress to the framework's existing log file and UI."""
import logging
import threading
import time
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.runtime.status_hub import status_hub

LOG_CAPACITY = 500
_pending_logs = deque(maxlen=LOG_CAPACITY)
_log_lock = threading.Lock()


def append_runtime_log(message, level=logging.INFO, created=None):
    with _log_lock:
        _pending_logs.append((time.time() if created is None else created, level, message[:1024]))


def take_runtime_logs():
    """首页按批获取本次运行的日志。页面隐藏时也只保留最近一段。"""
    with _log_lock:
        batch = list(_pending_logs)
        _pending_logs.clear()
    return batch


_event_times = {}
_event_lock = threading.Lock()


def _admit(cache, key, now, capacity):
    """Caller holds the lock. Bound even a burst of all-unique messages."""
    if now - cache.get(key, -10) < 1:
        return False
    cache.pop(key, None)
    if len(cache) >= capacity:
        del cache[next(iter(cache))]
    cache[key] = now
    return True


_EVENT_TITLES = {
    'assistant_combat_start': '开始10秒战斗',
    'assistant_input_phase': '输入阶段',
    'realtime_response': '实时战斗响应',
    'dialogue_input': '对话操作',
    'video_segment': '录制视频分段',
    'battle_entry': '进入战斗',
    'assistant_warning_rejected': '预警未采用',
}
_EVENT_LABELS = {
    'task': '任务', 'source': '依据', 'phase': '阶段', 'reason': '原因',
    'warning': '预警', 'response': '响应', 'fallback_reason': '回退原因',
    'video': '文件', 'action': '操作',
}
_EVENT_DETAIL_KEYS = frozenset(_EVENT_LABELS)
_STATUS_TITLES = {
    **_EVENT_TITLES,
    'operation_node': '任务阶段', 'assistant_suspend': '战斗助手暂停',
    'enemy_detection': '敌人识别', 'chain_detection': '连携技识别',
    'dialogue_detection': '对话识别', 'dialogue_input_request': '对话输入检查',
    'inference_backend': '识别后端', 'battle_state': '战斗识别',
    'battle_start': '战斗启动', 'battle_stop': '战斗停止',
    'battle_action': '战斗操作', 'battle_action_blocked': '战斗输入拦截',
    'input_call': '程序输入', 'window_input': '窗口输入',
    'dodge_detection': '闪避识别', 'assistant_dodge_event': '闪避响应',
    'enemy_panel': '敌人血条识别', 'enemy_direction_arrow': '敌人方向识别',
    'frame_geometry_changed': '窗口尺寸变化', 'stage_timeout': '阶段超时',
}


def _publish_status(kind, message, **details):
    from src.diagnostics.error_report import sanitize_text
    status = status_hub.publish(kind, sanitize_text(message),
        **{key: sanitize_text(str(details.get(key) or '')) for key in ('task', 'phase', 'state')})
    if status is not None:
        from src.diagnostics.incident import collector
        collector.record('status', event_kind=status.kind, message=status.message, task=status.task,
                         phase=status.phase, state=status.state, sequence=status.sequence)


def _publish_event_status(kind, details):
    title = _STATUS_TITLES.get(kind)
    if title is None:
        return
    task = details.get('task') or details.get('operation') or ''
    phase = details.get('phase') or details.get('node') or details.get('stage') or ''
    state = details.get('state') or details.get('status') or details.get('action') or ''
    if kind == 'dialogue_detection':
        state = details.get('action') or '等待对话'
    elif kind == 'enemy_detection':
        state = details.get('evidence') or '等待敌人'
    elif kind == 'battle_state':
        state = '攻击界面可见' if details.get('attack_hud_visible') else '等待攻击界面'
    elif kind in ('input_call', 'dialogue_input_request') and details.get('allowed') is False:
        state = '已拦截'
    elif kind == 'inference_backend':
        state = details.get('provider') or details.get('device') or details.get('model') or state
    parts = [title] + [str(value)[:40] for value in (task, phase, state) if value]
    _publish_status(kind, ' · '.join(parts), task=task, phase=phase, state=state)


class RuntimeStatusHandler(logging.Handler):
    """Important framework/engine messages only; no Qt or frame work on log threads."""

    def emit(self, record):
        if record.levelno < logging.INFO:
            return
        try:
            message = record.getMessage()
            # 不保留 LogRecord、异常栈或帧引用，工作线程不访问 Qt。
            # Keep individual inputs in the file only. They otherwise displace
            # user-facing events in the bounded queue before the next UI poll.
            if record.levelno >= logging.WARNING or not message.startswith('输入:'):
                append_runtime_log(message, record.levelno, record.created)
            if getattr(record, '_zzz_runtime_event', False):
                return
            if message.startswith('输入:'):
                message = '程序输入操作'
            elif record.levelno < logging.WARNING and not (
                    message.startswith('一条龙:') and any(word in message for word in
                        ('开始', '完成', '执行', '节点', '运行', '暂停', '识别', '切换'))):
                return
            _publish_status('runtime_log', message, state=record.levelname)
        except Exception:
            pass


def log_runtime_event(kind, details):
    _publish_event_status(kind, details)
    title = _EVENT_TITLES.get(kind)
    if title is None:
        return
    content = '，'.join(f'{_EVENT_LABELS[key]}={value}' for key, value in details.items()
        if key in _EVENT_DETAIL_KEYS)
    message = f'{title}：{content}'
    now = time.monotonic()
    with _event_lock:
        if not _admit(_event_times, message, now, 128):
            return
    logging.getLogger('ok').info('执行状态:%s', message, extra={'_zzz_runtime_event': True})


def log_input(text):
    """Navigation inputs (not combat) in the log, each press on its own line."""
    logging.getLogger('ok').info('输入:%s', text)


class FrameworkLogBridge(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self._recent = {}
        self._lock = threading.Lock()

    def emit(self, record):
        message = record.getMessage()
        now = time.monotonic()
        with self._lock:
            key = (record.levelno, message)
            if not _admit(self._recent, key, now, 512):
                return
        logging.getLogger('ok').log(record.levelno, '一条龙:%s', message)


def install_runtime_logging():
    framework = logging.getLogger('ok')
    if not any(isinstance(handler, RuntimeStatusHandler) for handler in framework.handlers):
        framework.addHandler(RuntimeStatusHandler())
    if not any(getattr(handler, '_zzz_runtime_file', False) for handler in framework.handlers):
        from onedragon.utils import os_utils
        path = Path(os_utils.get_path_under_work_dir('logs')) / 'runtime.log'
        handler = RotatingFileHandler(path, maxBytes=4 * 1024 * 1024, backupCount=5, encoding='utf-8')
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter('%(asctime)s %(levelname)s %(message)s'))
        handler._zzz_runtime_file = True
        framework.addHandler(handler)
    from onedragon.utils.log_utils import log
    if not any(isinstance(handler, FrameworkLogBridge) for handler in log.handlers):
        log.addHandler(FrameworkLogBridge())
    from ok import og
    from onedragon.utils import os_utils
    from src.diagnostics.incident import install_incident_collection
    settings = (getattr(og, 'config', None) or {}).get('diagnostics', {})
    install_incident_collection(os_utils.get_work_dir(),
        enabled=settings.get('rolling_incidents', True),
        auto_package=settings.get('auto_package', True),
        version=(getattr(og, 'config', None) or {}).get('version'))
    from src.runtime.status_hub import install_start_card_status
    install_start_card_status()
