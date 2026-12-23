# -*- coding: utf-8 -*-
# 移植自 zzz-bagel-plugin (GPL-3.0)
# 来源: https://github.com/Cora093/zzz-bagel-plugin (v1.2.1, 1975f74b)
# 路径: bagel/gui/local_web_server.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""路线编辑器的本机 HTTP + SSE 服务。

只绑定在 ``127.0.0.1`` 的随机端口上，负责把插件里的静态网页、分层底图以及
路线编辑器的 JSON REST / SSE 事件接口提供给系统默认浏览器。

安全边界：
- 仅监听 ``127.0.0.1``，外部主机不可达。
- 所有请求校验 ``Host`` 与可选的 ``Origin`` / ``Sec-Fetch-Site``，防范跨站请求与 DNS 重绑定。
- 所有 ``/api/*`` 接口要求携带本次会话随机生成的访问令牌（``X-Bagel-Token`` 请求头或 ``?token=`` 查询参数）。
- 静态文件严格按白名单映射到插件目录内，拒绝目录穿越与反斜杠路径。
"""

from __future__ import annotations

import json
import mimetypes
import queue
import secrets
import sys
import threading
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlsplit

from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from collections.abc import Callable

INDEX_URL_PATH: str = '/'
"""首页路径，对应 ``assets/game_data/bagel/web/index.html``。"""

SERVED_PREFIXES: tuple[str, ...] = ('assets/game_data/map_locator/',)
"""除首页外允许读取的相对路径前缀，其余一律 404。"""

TOKEN_HEADER: str = 'X-Bagel-Token'
"""API 请求携带会话令牌的 HTTP 头。"""

TOKEN_QUERY_KEY: str = 'token'
"""URL 查询参数中的会话令牌键名（首页打开与 SSE 连接使用）。"""

API_STATE_PATH: str = '/api/state'
"""获取路线编辑器完整当前状态的 GET 接口。"""

API_EVENTS_PATH: str = '/api/events'
"""服务端向浏览器实时推送状态的 SSE（text/event-stream）接口。"""

API_COMMANDS: dict[str, str] = {
    '/api/routes': 'create',
    '/api/routes/save': 'save',
    '/api/routes/copy': 'copy',
    '/api/routes/rename': 'rename',
    '/api/routes/delete': 'delete',
    '/api/routes/activate': 'activate',
    '/api/routes/activate-keycard': 'activate_keycard',
    '/api/routes/validate': 'validate',
}
"""POST API 路径到编辑器命令名的映射。"""

MAX_BODY_BYTES: int = 4 * 1024 * 1024
"""单个 API 请求允许的最大 JSON 体积（4 MiB）。"""

SSE_KEEPALIVE_SECONDS: float = 15.0
"""SSE 空闲心跳间隔（秒），用于保活并及时发现断开的连接。"""

SSE_POLL_SECONDS: float = 0.5
"""SSE 队列等待轮询片长（秒），配合停机哨兵保证关服不阻塞。"""

SSE_QUEUE_LIMIT: int = 256
"""单个 SSE 订阅队列容量；慢客户端溢出时丢弃最旧消息，不阻塞发布方。"""

EventQueue = queue.Queue[tuple[int, str] | None]
EventSubscription = tuple[EventQueue, str, int]


def resolve_request(root: Path, request_path: str) -> Path | None:
    """把静态请求路径映射为白名单内的文件。

    Args:
        root: 插件根目录。
        request_path: 请求行里的路径，可能带查询串。

    Returns:
        可读取的文件；不在白名单、含 ``..`` / 反斜杠、符号链接逃逸白名单目录或不是文件时为 None。
    """
    path = unquote(urlsplit(request_path).path)
    if '..' in path.split('/') or '\\' in path or '\x00' in path:
        return None
    root_resolved = root.resolve()
    if path == INDEX_URL_PATH:
        web_dir = (root_resolved / 'assets/game_data/bagel/web').resolve()
        target = (web_dir / 'index.html').resolve()
        if not target.is_relative_to(web_dir):
            return None
        return target if target.is_file() else None
    relative = path.lstrip('/')
    matched_prefix = next(
        (prefix for prefix in SERVED_PREFIXES if relative.startswith(prefix)),
        None,
    )
    if matched_prefix is None:
        return None
    allowed_dir = (root_resolved / matched_prefix).resolve()
    target = (root_resolved / relative).resolve()
    if not target.is_relative_to(allowed_dir):
        return None
    return target if target.is_file() else None


class _BagelHTTPServer(ThreadingHTTPServer):
    """不因残留连接线程卡死关服的回环多线程 HTTP 服务器。"""

    daemon_threads: bool = True
    block_on_close: bool = False
    allow_reuse_address: bool = False

    def handle_error(self, request: Any, client_address: Any) -> None:
        """浏览器主动取消或断开连接属于正常行为，不向 stderr 刷异常堆栈。"""
        exc = sys.exc_info()[1]
        if isinstance(
            exc,
            (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError),
        ):
            return
        super().handle_error(request, client_address)


class LocalWebServer:
    """绑定在回环地址、随机端口上的静态文件 + JSON REST + SSE 服务。"""

    def __init__(
        self,
        plugin_dir: Path,
        *,
        state_provider: Callable[[], dict[str, Any]] | None = None,
        theme_provider: Callable[[], str] | None = None,
        command_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = None,
        event_subscriber: Callable[[], EventSubscription | None] | None = None,
        token: str | None = None,
    ) -> None:
        """
        Args:
            plugin_dir: 插件根目录；首页取其下 ``assets/game_data/bagel/web/index.html``。
            state_provider: 返回编辑器完整状态字典的回调，供 ``/api/state`` 与 SSE 初始帧使用。
            theme_provider: 返回首页首屏使用的亮暗主题，可由 HTTP 工作线程调用。
            command_handler: 执行 ``(cmd, args)`` 并返回 JSON 响应字典的回调。
            event_subscriber: 在状态所属线程调用 subscribe_events，串行建立订阅与快照。
            token: 可选固定会话令牌（测试用）；未传时自动生成 192 位随机令牌。
        """
        self._root: Path = plugin_dir
        self._state_provider: Callable[[], dict[str, Any]] | None = state_provider
        self._command_handler: Callable[[str, dict[str, Any]], dict[str, Any]] | None = (
            command_handler
        )
        self._token: str = token if token is not None else secrets.token_urlsafe(24)
        self._event_subscriber = event_subscriber
        self._closed: threading.Event = threading.Event()
        self._close_lock: threading.Lock = threading.Lock()
        self._sub_lock: threading.RLock = threading.RLock()
        self._subscribers: set[EventQueue] = set()
        self._event_seq: int = 0

        owner = self

        class _Handler(BaseHTTPRequestHandler):
            protocol_version = 'HTTP/1.1'
            timeout = 10.0

            def _send_security_headers(self) -> None:
                self.send_header('Cache-Control', 'no-store')
                self.send_header('X-Content-Type-Options', 'nosniff')
                self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
                self.send_header('Referrer-Policy', 'no-referrer')

            def _send_json(
                self, status: HTTPStatus, payload: dict[str, Any], *, close: bool = False,
            ) -> None:
                body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
                self.send_response(status)
                self.send_header('Content-Type', 'application/json; charset=utf-8')
                self.send_header('Content-Length', str(len(body)))
                if close:
                    self.close_connection = True
                    self.send_header('Connection', 'close')
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(body)

            def _is_valid_host_and_origin(self) -> bool:
                expected_host = f'127.0.0.1:{owner.port}'
                host = (self.headers.get('Host') or '').strip().lower()
                if host != expected_host:
                    return False
                origin = (self.headers.get('Origin') or '').strip().lower()
                if origin and origin != f'http://{expected_host}':
                    return False
                fetch_site = (self.headers.get('Sec-Fetch-Site') or '').strip().lower()
                return not (fetch_site and fetch_site not in ('same-origin', 'none'))

            def _has_valid_token(self) -> bool:
                provided = (self.headers.get(TOKEN_HEADER) or '').strip()
                if not provided:
                    query = parse_qs(urlsplit(self.path).query, keep_blank_values=False)
                    values = query.get(TOKEN_QUERY_KEY)
                    if values:
                        provided = values[0].strip()
                if not provided:
                    return False
                return secrets.compare_digest(provided, owner._token)

            def _reject_forbidden(
                self, message: str, *, as_json: bool, close: bool = False,
            ) -> None:
                if as_json:
                    self._send_json(
                        HTTPStatus.FORBIDDEN,
                        {'ok': False, 'message': message, 'data': None},
                        close=close,
                    )
                else:
                    body = message.encode('utf-8')
                    self.send_response(HTTPStatus.FORBIDDEN)
                    self.send_header('Content-Type', 'text/plain; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    if close:
                        self.close_connection = True
                        self.send_header('Connection', 'close')
                    self._send_security_headers()
                    self.end_headers()
                    self.wfile.write(body)

            def do_OPTIONS(self) -> None:  # noqa: N802
                """拒绝跨域预检请求，不开放任何 CORS 权限。"""
                self._reject_forbidden('禁止跨域预检请求', as_json=True, close=True)

            def do_GET(self) -> None:  # noqa: N802
                clean_path = unquote(urlsplit(self.path).path)
                is_api = clean_path.startswith('/api/')
                if not self._is_valid_host_and_origin():
                    self._reject_forbidden('非法来源或 Host 头', as_json=is_api)
                    return
                if is_api:
                    if not self._has_valid_token():
                        self._reject_forbidden('无效的访问令牌', as_json=True)
                        return
                    if clean_path == API_STATE_PATH:
                        self._handle_state()
                        return
                    if clean_path == API_EVENTS_PATH:
                        self._handle_events()
                        return
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {'ok': False, 'message': f'未知接口：{clean_path}', 'data': None},
                    )
                    return
                self._serve_static()

            def do_POST(self) -> None:  # noqa: N802
                # 未读取请求体就提前拒绝时必须关闭连接，防止 HTTP/1.1 keep-alive 流错位。
                clean_path = unquote(urlsplit(self.path).path)
                if not self._is_valid_host_and_origin():
                    self._reject_forbidden('非法来源或 Host 头', as_json=True, close=True)
                    return
                if not clean_path.startswith('/api/'):
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {'ok': False, 'message': f'未知接口：{clean_path}', 'data': None},
                        close=True,
                    )
                    return
                if not self._has_valid_token():
                    self._reject_forbidden('无效的访问令牌', as_json=True, close=True)
                    return
                cmd = API_COMMANDS.get(clean_path)
                if cmd is None:
                    self._send_json(
                        HTTPStatus.NOT_FOUND,
                        {'ok': False, 'message': f'未知接口：{clean_path}', 'data': None},
                        close=True,
                    )
                    return
                self._handle_command(cmd)

            def _serve_static(self) -> None:
                target = resolve_request(owner._root, self.path)
                if target is None:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header('Content-Length', '0')
                    self._send_security_headers()
                    self.end_headers()
                    return
                try:
                    data = target.read_bytes()
                except OSError:
                    self.send_response(HTTPStatus.NOT_FOUND)
                    self.send_header('Content-Length', '0')
                    self._send_security_headers()
                    self.end_headers()
                    return
                if theme_provider is not None and urlsplit(self.path).path == INDEX_URL_PATH:
                    theme = theme_provider()
                    if theme in ('light', 'dark'):
                        data = data.replace(b'data-theme=""', f'data-theme="{theme}"'.encode(), 1)
                content_type = (
                    mimetypes.guess_type(target.name)[0] or 'application/octet-stream'
                )
                if content_type.startswith('text/') or content_type == 'application/json':
                    content_type += '; charset=utf-8'
                self.send_response(HTTPStatus.OK)
                self.send_header('Content-Type', content_type)
                self.send_header('Content-Length', str(len(data)))
                self._send_security_headers()
                self.end_headers()
                self.wfile.write(data)

            def _handle_state(self) -> None:
                if owner._closed.is_set():
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {'ok': False, 'message': '服务已关闭', 'data': None},
                    )
                    return
                try:
                    payload = owner._read_state()
                except Exception as error:
                    log.error('贝果路线编辑器读取状态失败', exc_info=True)
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {'ok': False, 'message': f'内部错误：{error}', 'data': None},
                    )
                    return
                self._send_json(HTTPStatus.OK, {'ok': True, **payload})

            def _handle_command(self, cmd: str) -> None:
                if owner._closed.is_set() or owner._command_handler is None:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {'ok': False, 'message': '编辑器服务未就绪或已关闭', 'data': None},
                        close=True,
                    )
                    return
                if self.headers.get('Transfer-Encoding'):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {'ok': False, 'message': '不支持 Transfer-Encoding 分块请求', 'data': None},
                        close=True,
                    )
                    return
                raw_length = self.headers.get('Content-Length', '0')
                try:
                    length = int(raw_length)
                except ValueError:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {'ok': False, 'message': '无效的 Content-Length', 'data': None},
                        close=True,
                    )
                    return
                if length < 0:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {'ok': False, 'message': '无效的 Content-Length', 'data': None},
                        close=True,
                    )
                    return
                if length > MAX_BODY_BYTES:
                    self._send_json(
                        HTTPStatus.REQUEST_ENTITY_TOO_LARGE,
                        {'ok': False, 'message': '请求体过大', 'data': None},
                        close=True,
                    )
                    return
                body = self.rfile.read(length) if length > 0 else b'{}'
                try:
                    args = json.loads(body.decode('utf-8')) if body.strip() else {}
                except (UnicodeDecodeError, json.JSONDecodeError):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {'ok': False, 'message': '请求体不是合法 JSON', 'data': None},
                    )
                    return
                if not isinstance(args, dict):
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {'ok': False, 'message': '请求体必须是 JSON 对象', 'data': None},
                    )
                    return
                try:
                    result = owner._command_handler(cmd, args)
                except Exception as error:
                    log.error('贝果路线编辑器接口 %s 异常', cmd, exc_info=True)
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {'ok': False, 'message': f'内部错误：{error}', 'data': None},
                    )
                    return
                self._send_json(HTTPStatus.OK, result)

            def _handle_events(self) -> None:
                try:
                    subscribe = owner._event_subscriber or owner.subscribe_events
                    subscription = subscribe()
                except Exception as error:
                    log.error('贝果路线编辑器初始化 SSE 状态失败', exc_info=True)
                    self._send_json(
                        HTTPStatus.INTERNAL_SERVER_ERROR,
                        {'ok': False, 'message': f'内部错误：{error}', 'data': None},
                        close=True,
                    )
                    return
                if subscription is None:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {'ok': False, 'message': '服务已关闭', 'data': None},
                        close=True,
                    )
                    return
                sub, initial, snapshot_version = subscription
                self.close_connection = True
                try:
                    # 防止对端停止读取时 write 永久阻塞关服线程。
                    self.connection.settimeout(5.0)
                    self.send_response(HTTPStatus.OK)
                    self.send_header('Content-Type', 'text/event-stream; charset=utf-8')
                    self.send_header('Cache-Control', 'no-cache, no-store')
                    self.send_header('Connection', 'close')
                    self.send_header('X-Accel-Buffering', 'no')
                    self.send_header('X-Content-Type-Options', 'nosniff')
                    self.send_header('Cross-Origin-Resource-Policy', 'same-origin')
                    self.send_header('Referrer-Policy', 'no-referrer')
                    self.end_headers()

                    self.wfile.write(initial.encode('utf-8'))
                    self.wfile.flush()

                    idle_elapsed = 0.0
                    while not owner._closed.is_set():
                        try:
                            item = sub.get(timeout=SSE_POLL_SECONDS)
                        except queue.Empty:
                            idle_elapsed += SSE_POLL_SECONDS
                            if idle_elapsed >= SSE_KEEPALIVE_SECONDS:
                                idle_elapsed = 0.0
                                self.wfile.write(b': keepalive\n\n')
                                self.wfile.flush()
                            continue
                        idle_elapsed = 0.0
                        if item is None:
                            break
                        version, frame = item
                        if version <= snapshot_version:
                            continue
                        self.wfile.write(frame.encode('utf-8'))
                        self.wfile.flush()
                    # 停机时若队列中已有 server_closing 尚未写出，尽量刷出最后一条通知。
                    while True:
                        try:
                            tail = sub.get_nowait()
                        except queue.Empty:
                            break
                        if tail is None:
                            break
                        version, frame = tail
                        if version <= snapshot_version:
                            continue
                        self.wfile.write(frame.encode('utf-8'))
                        self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                    return
                finally:
                    owner._unsubscribe(sub)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                """不往控制台刷访问日志。"""

        self._server: _BagelHTTPServer = _BagelHTTPServer(('127.0.0.1', 0), _Handler)
        self._thread: threading.Thread = threading.Thread(
            target=self._server.serve_forever,
            kwargs={'poll_interval': 0.2},
            name='bagel-web-server',
            daemon=True,
        )
        self._thread.start()

    @property
    def host(self) -> str:
        """监听主机，固定为回环地址 127.0.0.1。"""
        return str(self._server.server_address[0])

    @property
    def port(self) -> int:
        """操作系统分配的随机监听端口。"""
        return int(self._server.server_address[1])

    @property
    def token(self) -> str:
        """本次会话的随机访问令牌。"""
        return self._token

    @property
    def base_url(self) -> str:
        """不含路径与查询参数的源地址。"""
        return f'http://{self.host}:{self.port}'

    @property
    def index_url(self) -> str:
        """带会话令牌的编辑器首页地址。"""
        return f'{self.base_url}{INDEX_URL_PATH}?{TOKEN_QUERY_KEY}={self._token}'

    @property
    def is_closed(self) -> bool:
        """服务是否已停止。"""
        return self._closed.is_set()

    def _read_state(self) -> dict[str, Any]:
        """读取当前编辑器状态；未注入回调时返回空字典。"""
        if self._state_provider is None:
            return {}
        return self._state_provider()

    def _format_sse_locked(self, event: str, data: Any) -> str:
        """在已持有 ``_sub_lock`` 时把事件名与数据编码为标准 SSE 帧。"""
        self._event_seq += 1
        seq = self._event_seq
        encoded = json.dumps(data, ensure_ascii=False)
        return f'id: {seq}\nevent: {event}\ndata: {encoded}\n\n'

    def _subscribe(self) -> EventQueue | None:
        """注册一个新的 SSE 客户端队列；服务已关闭时返回 None。"""
        with self._sub_lock:
            if self._closed.is_set():
                return None
            sub: EventQueue = queue.Queue(maxsize=SSE_QUEUE_LIMIT)
            self._subscribers.add(sub)
            return sub

    def _unsubscribe(self, sub: EventQueue) -> None:
        """移除已断开的 SSE 客户端队列。"""
        with self._sub_lock:
            self._subscribers.discard(sub)

    def subscribe_events(self) -> EventSubscription | None:
        """在状态所属线程建立订阅和快照，并记录快照已包含的事件版本。"""
        with self._sub_lock:
            sub = self._subscribe()
            if sub is None:
                return None
            try:
                state = self._read_state()
                version = self._event_seq
                encoded = json.dumps(state, ensure_ascii=False)
                initial = f'id: {version}\nevent: state\ndata: {encoded}\n\n'
                return sub, initial, version
            except Exception:
                self._unsubscribe(sub)
                raise

    def unsubscribe_events(self, subscription: EventSubscription) -> None:
        """释放取消或超时的订阅请求，避免遗留无人消费的队列。"""
        self._unsubscribe(subscription[0])

    def _enqueue(self, sub: EventQueue, item: tuple[int, str] | None) -> None:
        """非阻塞向单个订阅队列投递帧；满队时先丢最旧条目，保证不卡发布方。"""
        while True:
            try:
                sub.put_nowait(item)
                return
            except queue.Full:
                try:
                    sub.get_nowait()
                except queue.Empty:
                    continue

    def publish(self, event: str, data: Any) -> None:
        """向所有已连接的浏览器标签页广播一条 SSE 事件。

        Args:
            event: 事件名，如 ``data``、``status``、``located``。
            data: 可序列化为 JSON 的事件载荷。
        """
        with self._sub_lock:
            if self._closed.is_set():
                return
            frame = self._format_sse_locked(event, data)
            for sub in self._subscribers:
                self._enqueue(sub, (self._event_seq, frame))

    def close(self) -> None:
        """停止服务、唤醒并结束所有 SSE 连接、释放监听端口。可重复调用。"""
        with self._close_lock, self._sub_lock:
            if self._closed.is_set():
                return
            closing_frame = self._format_sse_locked(
                'server_closing', {'message': '主程序已关闭路线编辑器服务'},
            )
            targets = list(self._subscribers)
            # 在置位 _closed 前把停机通知与哨兵原子入队，避免 _handle_events 退出循环后漏发。
            for sub in targets:
                self._enqueue(sub, (self._event_seq, closing_frame))
                self._enqueue(sub, None)
            self._closed.set()
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=2.0)
