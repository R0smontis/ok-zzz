# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon/utils/gpu_executor.py
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
import threading
import weakref
from collections.abc import Callable, Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TypeVar

from onedragon.utils import thread_utils
from onedragon.utils.log_utils import log

T = TypeVar("T")
_THREAD_PREFIX = "od_gpu"
_DML_PROVIDER = "DmlExecutionProvider"
_executor_local = threading.local()
_session_serialize_cache: weakref.WeakKeyDictionary = weakref.WeakKeyDictionary()
_session_cache_lock = threading.Lock()


def _mark_executor_thread() -> None:
    _executor_local.is_gpu_executor_thread = True


# 限制只能有一个方法访问 DirectML GPU 避免多 session 并发崩溃
_executor = ThreadPoolExecutor(
    thread_name_prefix=_THREAD_PREFIX,
    max_workers=1,
    initializer=_mark_executor_thread,
)


def is_executor_thread() -> bool:
    return bool(getattr(_executor_local, "is_gpu_executor_thread", False))


def submit(fn: Callable[..., T], /, *args, **kwargs) -> Future[T]:
    f = _executor.submit(fn, *args, **kwargs)
    f.add_done_callback(thread_utils.handle_future_result)
    return f


def run_sync(fn: Callable[..., T], /, *args, **kwargs) -> T:
    if is_executor_thread():
        return fn(*args, **kwargs)
    return submit(fn, *args, **kwargs).result()


def should_serialize_providers(providers: Sequence[str] | None) -> bool:
    return providers is not None and _DML_PROVIDER in providers


def create_onnx_session(
        factory: Callable[[], T],
        providers: Sequence[str] | None,
) -> T:
    if should_serialize_providers(providers):
        return run_sync(factory)
    return factory()


def should_serialize_session(session) -> bool:
    with _session_cache_lock:
        try:
            cached = _session_serialize_cache.get(session)
        except TypeError:
            cached = None
    if cached is not None:
        return cached
    try:
        providers = session.get_providers()
    except Exception:
        log.warning('获取ONNX Runtime执行提供程序失败，将保守串行化执行', exc_info=True)
        return True
    result = should_serialize_providers(providers)
    with _session_cache_lock:
        try:
            _session_serialize_cache[session] = result
        except TypeError:
            pass
    return result


def invalidate_session_cache(session) -> None:
    """Discard cached provider policy after a session changes providers."""
    with _session_cache_lock:
        try:
            _session_serialize_cache.pop(session, None)
        except TypeError:
            pass


def run_session(session, output_names, input_feed=None, **kwargs):
    if should_serialize_session(session):
        return run_sync(session.run, output_names, input_feed, **kwargs)
    return session.run(output_names, input_feed, **kwargs)


def shutdown(wait: bool = True) -> None:
    _executor.shutdown(wait=wait)
