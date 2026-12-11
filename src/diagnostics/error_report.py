"""Local failure reports; automatic incident capture never uploads anything.

The optional automatic writer saves a bounded incident ZIP on this computer. The manual
"send" UI still only opens a pre-filled GitHub issue after confirmation; the user must
attach and submit the report themselves.
"""
from __future__ import annotations

from collections import deque
import json
import os
import platform
import re
import queue
import sys
import threading
import time
import zipfile
import weakref
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

LOG_TAIL_BYTES = 512 * 1024
MAX_FAILURES = 10
MERGE_SECONDS = 5
ISSUE_MESSAGE_CHARS = 300
LOG_SOURCES = (('logs/ok-script.log', 'ok-script.log'), ('logs/runtime.log', 'runtime.log'),
               ('.log/log.txt', 'game-engine.log'))
# Keys that are, or end with, a secret word ('password', 'game_account', '账号'); not keys that merely
# start with one, such as the daily's 「账号 01 执行计划」 (2026-10-28 report).
SECRET_KEY = re.compile(
    r'(account|password|passwd|pwd|token|secret|cookie|authorization|phone|mobile|api[_-]?key|'
    r'webhook(?:_url)?|账号|密码|手机号?)$|(?:^|[_-])key$', re.I)
SECRET_VALUE = re.compile(
    r'(?i)(?P<prefix>(?<![a-z])(?:password|passwd|pwd|token|secret|cookie|authorization|'
    r'account|phone|mobile|access_token|api[_-]?key|apikey|key|账号|密码|手机号?)["\']?\s*[:=：]\s*)'
    r'(?P<value>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|(?:bearer\s+)?[^\s"\',}&]+)')
WEBHOOK_PATH = re.compile(
    r'(?i)(/(?:open-apis/bot/v2/hook|webhooks?|hooks?|services)/)[^\s"\'<>?\\]+')
TELEGRAM_BOT = re.compile(r'(?i)/bot\d+:[a-z0-9_%+-]+')


def _mask_secret(match) -> str:
    value = match.group('value')
    quote = value[0] if value.startswith(('"', "'")) else ''
    return match.group('prefix') + quote + '***' + quote


@dataclass
class Failure:
    time: float
    task_name: str
    message: str
    task_class: str | None = None
    info: dict = field(default_factory=dict)
    config: dict = field(default_factory=dict)
    frame: object = None
    runtime: dict = field(default_factory=dict)
    incident: object = field(default=None, repr=False)
    archive: Path | None = None
    _auto_scheduled: bool = field(default=False, repr=False)
    _auto_package: bool = field(default=True, repr=False)
    attachments: dict[str, Path] = field(default_factory=dict, repr=False)


class FailureRegistry:
    """Recent failures; UI listeners stay synchronous, automatic writers never do."""

    def __init__(self):
        self._lock = threading.Lock()
        self._failures: list[Failure] = []
        self.listeners = []
        self._auto_package = None
        self._package_queue = queue.Queue(maxsize=MAX_FAILURES)
        self._package_worker = None
        self._package_stop = threading.Event()
        self._closed = False

    def set_auto_package(self, callback):
        """Install/disable a local writer accepting Failure; invoke it once per merged record."""
        with self._lock:
            if not self._closed:
                self._auto_package = callback

    def _write_packages(self):
        try:
            while not self._package_stop.is_set() or not self._package_queue.empty():
                try:
                    callback, failure = self._package_queue.get(timeout=.1)
                except queue.Empty:
                    continue
                try:
                    # Only this writer waits for a second notification to enrich the record.
                    remaining = min(MERGE_SECONDS, max(0, failure.time + MERGE_SECONDS - time.time()))
                    self._package_stop.wait(remaining)
                    callback(failure)
                except Exception:
                    # Disk/codec/callback errors must never break a failure notification.
                    pass
                finally:
                    self._package_queue.task_done()
        finally:
            with self._lock:
                self._package_worker = None

    def close(self, timeout=10):
        """Reject new automatic jobs and drain accepted work, without a blocking sentinel."""
        with self._lock:
            self._closed = True
            self._auto_package = None
            self._package_stop.set()
            worker = self._package_worker
        if worker is not None and worker is not threading.current_thread():
            worker.join(timeout=timeout)
        return worker is None or not worker.is_alive()

    def record(self, message, task_name=None, task=None, frame=None, runtime=None, now=None,
               *, auto_package=True, attachments=None) -> Failure:
        from src.diagnostics.incident import collector, sensitive_capture
        now = time.time() if now is None else now
        message = sanitize_text(str(message or ''))
        name = sanitize_text(str(task_name or getattr(task, 'name', None) or '程序'))
        with self._lock:
            last = self._failures[-1] if self._failures else None
            # A task's log_error(notify) and the executor's exception report the same failure.
            if last is not None and now - last.time < MERGE_SECONDS and (
                    last.task_name == name or '程序' in (last.task_name, name)) and (
                    auto_package or not last._auto_package):
                failure = last
                if name != '程序':
                    failure.task_name = name
                if message and message not in failure.message:
                    failure.message = f'{failure.message}\n{message}' if failure.message else str(message)
            else:
                failure = Failure(time=now, task_name=name, message=str(message or ''),
                                  _auto_package=auto_package)
                self._failures.append(failure)
                del self._failures[:-MAX_FAILURES]
            if task is not None:
                failure.task_class = type(task).__name__
                failure.info = sanitize_config(_plain(getattr(task, 'info', {}) or {}))
                failure.config = sanitize_config(_plain(getattr(task, 'config', {}) or {}))
            if frame is not None and failure.frame is None and sensitive_capture.allows(frame):
                failure.frame = frame.copy() if hasattr(frame, 'copy') else frame
            if runtime and not failure.runtime:
                failure.runtime = sanitize_config(runtime)
            if attachments:
                failure.attachments.update(attachments)
            if failure.incident is None and collector.enabled:
                try:
                    collector.record('failure', task=name, message=message[:240])
                    failure.incident = collector.freeze()
                except Exception:
                    pass
            callback = self._auto_package if failure._auto_package and not failure._auto_scheduled else None
            if callback is not None:
                # Full queues drop this automatic job; manual reporting remains available.
                failure._auto_scheduled = True
                try:
                    self._package_queue.put_nowait((callback, failure))
                except queue.Full:
                    failure.incident = None
                else:
                    if self._package_worker is None:
                        self._package_worker = threading.Thread(target=self._write_packages,
                            name='incident-report-writer', daemon=False)
                        self._package_worker.start()
        for listener in list(self.listeners):
            try:
                listener(failure)
            except Exception:
                pass
        return failure

    def latest(self) -> Failure | None:
        with self._lock:
            return self._failures[-1] if self._failures else None

    def all(self) -> list[Failure]:
        with self._lock:
            return list(self._failures)


registry = FailureRegistry()


def _plain(mapping) -> dict:
    try:
        return json.loads(json.dumps(dict(mapping), ensure_ascii=False, default=str))
    except Exception:
        return {str(k): str(v) for k, v in dict(mapping).items()}


def sanitize_text(text: str, secrets=()) -> str:
    """Remove the user's home path, known secrets and password/token-like values from log text."""
    text = str(text).replace('\r\n', '\n').replace('\r', '\n')
    home = os.path.expanduser('~')
    for variant in {home, home.replace('\\', '/'), home.replace('\\', '\\\\')}:
        if variant and len(variant) > 3:
            text = re.sub(re.escape(variant), '%USERPROFILE%', text, flags=re.I)
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, '***')
    text = SECRET_VALUE.sub(_mask_secret, text)
    text = WEBHOOK_PATH.sub(r'\1***', text)
    text = TELEGRAM_BOT.sub('/bot***', text)
    text = re.sub(r'(?i)(\b(?:uid|user_id)["\']?\s*[:=：]?\s*|用户\s*UID\s*[:=：]?\s*)\d{5,}',
                  r'\1***', text)
    # Log tails may contain text sent to the game. Preserve the event, never its contents.
    return re.sub(r'(?im)^([^"\n]*?(?:输入文本|输入内容|typed_text|input_text|user_input|ocr_text|'
                  r'recognized_text|识别文本|输入|\btext)\s*[:=：]).*$', r'\1***', text)


def sanitize_config(value, secrets=()):
    if isinstance(value, (tuple, list)):
        return [sanitize_config(v, secrets) for v in value]
    if isinstance(value, dict):
        return {sanitize_text(k, secrets) if isinstance(k, str) else k:
                ('***' if (SECRET_KEY.search(str(k)) or re.fullmatch(
                    r'(?i)(?:uid|user_id|user_input|input_text|typed_text|ocr_text|recognized_text|'
                    r'text|content|args|kwargs|输入文本|输入内容|文本)', str(k)))
                    and v not in ('', None) else sanitize_config(v, secrets))
                for k, v in value.items()}
    if isinstance(value, str):
        return sanitize_text(value, secrets)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return sanitize_text(str(value), secrets)


def _session_secrets(root: Path):
    try:
        data = json.loads((root/'debug/live/session.json').read_text(encoding='utf-8'))
        return [str(data.get('token') or '')]
    except (OSError, ValueError):
        return []


def _tail(path: Path, size=LOG_TAIL_BYTES) -> str | None:
    try:
        with path.open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - size))
            data = stream.read(size)
    except OSError:
        return None
    text = data.decode('utf-8', errors='replace')
    return text.split('\n', 1)[-1] if len(data) == size else text  # Drop a cut first line.


def _slug(text):
    text = re.sub(r'[^\w一-鿿-]+', '', str(text))
    return text[:24] or 'report'


def system_info(version=None) -> dict:
    return {'version': version, 'python': sys.version.split()[0], 'os': platform.platform(),
            'frozen': bool(getattr(sys, 'frozen', False))}


_report_lock = threading.Lock()
_recent_reports = deque(maxlen=MAX_FAILURES * 2)


def build_report(failure: Failure, root, version=None, now=None, *, automatic=False) -> Path:
    """Write locally; merged notifications/manual/stage writers share one completed ZIP."""
    root = Path(root).resolve()
    with _report_lock:
        for previous, _, _, previous_root, archive in reversed(_recent_reports):
            # FailureRegistry 已负责把同一故障的重复通知合并；不同 Failure
            # 即使任务名和时间接近，也必须各自保留现场与错误正文。
            if root == previous_root and archive.exists() and previous() is failure:
                failure.archive = archive
                return archive
        archive = _write_report(failure, root, version, automatic=automatic)
        _recent_reports.append((weakref.ref(failure), failure.task_name, failure.time, root, archive))
        failure.archive = archive
        return archive


def _write_report(failure, root, version, *, automatic):
    import cv2
    root = Path(root)
    stamp = datetime.fromtimestamp(failure.time).strftime('%Y%m%d-%H%M%S')
    slug = _slug(sanitize_text(failure.task_name))
    suffix = '-incident' if automatic else ''
    reports = root / 'debug' / 'reports'
    folder = reports / f'{stamp}-{slug}{suffix}'
    serial = 2
    while folder.exists() or folder.with_suffix('.zip').exists():
        folder = reports / f'{stamp}-{slug}-{serial}{suffix}'
        serial += 1
    (folder / 'logs').mkdir(parents=True, exist_ok=True)
    if automatic:
        (folder/'automatic-incident.json').write_text('{}', encoding='utf-8')
    secrets = _session_secrets(root)
    contents = []
    from src.diagnostics.incident import sensitive_capture
    if failure.frame is not None and sensitive_capture.allows(failure.frame):
        from src.runtime.frame_geometry import mask_uid
        frame = mask_uid(failure.frame.copy())
        ok, encoded = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if ok:
            (folder/'screenshot.jpg').write_bytes(encoded.tobytes())
            contents.append('失败时游戏画面（UID 已遮挡）')
    for source, name in LOG_SOURCES:
        text = _tail(root/source)
        if text is not None:
            (folder/'logs'/name).write_text(sanitize_text(text, secrets), encoding='utf-8')
    if any((folder/'logs').iterdir()):
        contents.append('最近的软件日志（已移除用户目录与密钥）')
    message = sanitize_text(failure.message, secrets)
    report = sanitize_config({'time': datetime.fromtimestamp(failure.time).isoformat(timespec='seconds'),
              'task': failure.task_name, 'task_class': failure.task_class, 'error': message,
              'task_info': failure.info, 'task_config': failure.config,
              'runtime': failure.runtime, 'system': system_info(version)}, secrets)
    (folder/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    from src.diagnostics.incident import collector, write_incident
    incident = failure.incident
    if incident is None and collector.enabled:
        incident = collector.freeze()
    if incident is not None:
        write_incident(folder, incident, secrets)
        contents.append('故障前300秒的采样关键帧、运行事件、系统性能与线程堆栈（仅本机保存）')
    contents.append('任务设置与运行状态、软件版本与系统信息（不含账号密码）')
    (folder/'说明.md').write_text(
        f'# ok-zzz 错误报告\n\n- 时间：{report["time"]}\n- 任务：{report["task"]}\n'
        f'- 版本：{report["system"]["version"] or "未知"}\n- 系统：{report["system"]["os"]}\n\n## 错误\n\n{message}\n\n'
        '## 包含内容\n\n' + ''.join(f'- {item}\n' for item in contents) +
        '\n不包含账号、密码、游戏账号配置和实时调试会话。\n', encoding='utf-8')
    archive = folder.with_suffix('.zip')
    temporary = archive.with_suffix('.zip.tmp')
    try:
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as bundle:
            for path in sorted(folder.rglob('*')):
                if path.is_file():
                    bundle.write(path, folder.name + '/' + path.relative_to(folder).as_posix())
            for name, path in failure.attachments.items():
                bundle.write(path, name)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    return archive


def issue_url(failure: Failure, repository: str, archive: Path | None = None, version=None, root=None) -> str:
    """Create a pre-filled issue link, redacting local session secrets when ``root`` is supplied."""
    secrets = _session_secrets(Path(root)) if root is not None else ()
    message = sanitize_text(failure.message, secrets)
    task_name = sanitize_text(failure.task_name, secrets)
    version = sanitize_text(str(version), secrets) if version is not None else None
    archive_name = sanitize_text(archive.name, secrets) if archive else '错误报告 ZIP'
    if len(message) > ISSUE_MESSAGE_CHARS:
        message = message[:ISSUE_MESSAGE_CHARS] + '…'
    first_line = message.splitlines()[0] if message else '运行失败'
    title = f'[错误报告] {task_name}：{first_line[:60]}'
    body = (f'**任务**：{task_name}\n'
            f'**时间**：{datetime.fromtimestamp(failure.time).isoformat(timespec="seconds")}\n'
            f'**版本**：{version or "未知"}\n**系统**：{platform.platform()}\n\n'
            f'**错误信息**\n```\n{message}\n```\n\n'
            '**发生前在做什么**（选填）：\n\n'
            f'**错误报告**：请把 `{archive_name}` 拖到这里上传'
            '（已自动打开所在文件夹；画面已遮挡 UID，不含账号密码）。\n')
    return f'{repository.rstrip("/")}/issues/new?title={quote(title)}&body={quote(body)}'
