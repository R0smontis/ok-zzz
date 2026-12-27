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
from functools import lru_cache
from pathlib import Path
from stat import S_ISREG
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
    r'webhook(?:_url)?|signature|账号|密码|手机号?)$|(?:^|[_-])(?:key|sig)$', re.I)
LOG_KEYS = ('password', 'passwd', 'pwd', 'token', 'secret', 'cookie', 'authorization', 'account',
            'phone', 'mobile', 'access_token', 'accesstoken', 'refreshtoken', 'api_key', 'api-key',
            'apikey', 'key', 'signature', 'sig', 'webhook', 'webhook_url', '账号', '密码', '手机号', '手机')
TEXT_KEYS = ('text', 'user_input', 'typed_text', 'input_text', 'ocr_text', 'recognized_text',
             '识别文本', '输入内容', '输入文本', '输入')
PRIVATE_FIELDS = frozenset((*TEXT_KEYS, 'uid', 'user_id', 'content', 'args', 'kwargs', '文本'))
QUOTED_KEYS = tuple(key + quote for key in TEXT_KEYS for quote in ('"', "'"))
LOG_KEY_PATTERN = '|'.join(LOG_KEYS)
QUOTED_KEY_PATTERN = '|'.join(QUOTED_KEYS)
SECRET_VALUE = re.compile(
    rf'(?im)(?P<prefix>(?<![a-z])(?:(?:{LOG_KEY_PATTERN})["\']?|{QUOTED_KEY_PATTERN})[ \t]*[:=：][ \t]*)'
    r'(?P<value>"(?:\\.|[^"\\\n])*(?:"|\\?$)|\'(?:\\.|[^\'\\\n])*(?:\'|\\?$)|'
    r'(?:(?:bearer|basic)[ \t]+)?[^\s"\',}&]+)')
UID_VALUE = re.compile(r'(?i)(\b(?:uid|user_id)|用户[ \t]*UID)(["\']?[ \t]*[:=：]?[ \t]*)(["\']?)\d{5,}')
INPUT_LINE = re.compile(r'(?im)^([^"\n]*?(?:输入(?:文本|内容)?|识别文本|'
                        r'(?=[a-z])(?:typed_text|input_text|user_input|ocr_text|recognized_text|\btext))[ \t]*[:=：]).*$')
HTTP_HEADER = re.compile(r'(?im)^([^"\n]*?\b(?:cookie|authorization)[ \t]*[:=][ \t]*).+$')
URL_USERINFO = re.compile(r'(?i)(\b(?:https?|socks[45]h?)://)[^/?#\s"\']+@')
WEBHOOK_PATH = re.compile(
    r'(?i)(/(?:open-apis/bot/v2/hook|webhooks?|hooks?|services)/)[^\s"\'<>?\\]+')
TELEGRAM_BOT = re.compile(r'(?i)/bot\d+:[a-z0-9_%+-]+')


def _mask_secret(match) -> str:
    value = match.group('value')
    quote = value[0] if value.startswith(('"', "'")) else ''
    prefix = match.group('prefix')
    if not quote and '"' in prefix:
        quote = '"'
    return prefix + quote + '***' + quote


def _mask_uid(match) -> str:
    key, separator, quote = match.groups()
    # A numeric JSON field needs a quoted replacement. Existing quotes stay in place.
    if separator.startswith('"') and not quote:
        return key + separator + '"***"'
    return key + separator + quote + '***'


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


@lru_cache(maxsize=4)
def _home_pattern(home):
    variants = {home, home.replace('\\', '/'), home.replace('\\', '\\\\')}
    return re.compile('|'.join(map(re.escape, variants)), re.I)


def sanitize_text(text: str, secrets=()) -> str:
    """Remove the user's home path, known secrets and password/token-like values from log text."""
    text = str(text).replace('\r\n', '\n').replace('\r', '\n')
    if '/' in text or '\\' in text:
        home = os.path.expanduser('~')
        if len(home) > 3:
            text = _home_pattern(home).sub('%USERPROFILE%', text)
    for secret in secrets:
        if secret and len(secret) >= 8:
            text = text.replace(secret, '***')
    lower = text.lower()
    if 'uid' in lower or 'user_id' in lower:
        text = UID_VALUE.sub(_mask_uid, text)
    if '/' in text:
        if '://' in text and '@' in text:
            text = URL_USERINFO.sub(r'\1***@', text)
        text = WEBHOOK_PATH.sub(r'\1***', text)
        text = TELEGRAM_BOT.sub('/bot***', text)
    if not (':' in text or '=' in text or '：' in text):
        return text
    if 'cookie' in lower or 'authorization' in lower:
        text = HTTP_HEADER.sub(r'\1***', text)
    # Full exports scan many megabytes of ordinary status lines. Only parse values
    # when the batch contains a candidate key, using the same keys as the matcher.
    if any(key in lower for key in LOG_KEYS) or any(key in lower for key in QUOTED_KEYS):
        text = SECRET_VALUE.sub(_mask_secret, text)
    # Log tails may contain text sent to the game. Preserve the event, never its contents.
    if not ('输入' in text or '识别文本' in text or 'text' in lower or 'user_input' in lower):
        return text
    return INPUT_LINE.sub(r'\1***', text)


def sanitize_config(value, secrets=()):
    if isinstance(value, (tuple, list)):
        return [sanitize_config(v, secrets) for v in value]
    if isinstance(value, dict):
        return {sanitize_text(k, secrets) if isinstance(k, str) else k:
                ('***' if (SECRET_KEY.search(str(k)) or str(k).lower() in PRIVATE_FIELDS)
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
        return [str(data.get('token') or '')] if isinstance(data, dict) else []
    except (OSError, ValueError):
        return []


def is_local_file(path: Path) -> bool:
    """Skip links and files that rotated away between enumeration and reading."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    return S_ISREG(info.st_mode) and info.st_nlink == 1


def sanitized_log_tail(path: Path, secrets=(), size=LOG_TAIL_BYTES) -> str | None:
    """Read a bounded lookback so a cut credential is never treated as a fresh log line."""
    limit = size + 4096
    try:
        if path.parent.is_symlink() or path.parent.is_junction() or not is_local_file(path):
            return None
        with path.open('rb') as stream:
            stream.seek(0, 2)
            start = max(0, stream.tell() - limit)
            stream.seek(start)
            data = stream.read(limit)
    except OSError:
        return None
    if start:
        data = data.partition(b'\n')[2]
    text = sanitize_text(data.decode('utf-8', errors='replace'), secrets)
    return text.encode('utf-8')[-size:].decode('utf-8', errors='ignore')


def _slug(text):
    text = re.sub(r'[^\w一-鿿-]+', '', str(text))
    return text[:24] or 'report'


def _os_version():
    # CPython's platform.platform() can start asynchronous WMI workers on
    # Windows. Reports only need the kernel version already exposed by sys.
    if hasattr(sys, 'getwindowsversion'):
        version = sys.getwindowsversion()
        major, minor, build = version.platform_version or version[:3]
        return f'Windows NT {major}.{minor}.{build}'
    return platform.platform()


def system_info(version=None) -> dict:
    return {'version': version, 'python': sys.version.split()[0], 'os': _os_version(),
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
    secrets = _session_secrets(root)
    slug = _slug(sanitize_text(failure.task_name, secrets))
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
        text = sanitized_log_tail(root/source, secrets)
        if text is not None:
            (folder/'logs'/name).write_text(text, encoding='utf-8', newline='')
    if any((folder/'logs').iterdir()):
        contents.append('最近的软件日志（已遮挡用户目录与常见凭据）')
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
    contents.append('任务设置与运行状态、软件版本与系统信息')
    (folder/'说明.md').write_text(
        f'# ok-zzz 错误报告\n\n- 时间：{report["time"]}\n- 任务：{report["task"]}\n'
        f'- 版本：{report["system"]["version"] or "未知"}\n- 系统：{report["system"]["os"]}\n\n## 错误\n\n{message}\n\n'
        '## 包含内容\n\n' + ''.join(f'- {item}\n' for item in contents) +
        '\n未附加游戏账号配置文件或实时调试会话文件。分享前请检查日志和画面中的个人信息。\n', encoding='utf-8')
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
            f'**版本**：{version or "未知"}\n**系统**：{_os_version()}\n\n'
            f'**错误信息**\n```\n{message}\n```\n\n'
            '**发生前在做什么**（选填）：\n\n'
            f'**错误报告**：请先检查日志和画面中的个人信息，再拖入 `{archive_name}`。\n')
    return f'{repository.rstrip("/")}/issues/new?title={quote(title)}&body={quote(body)}'
