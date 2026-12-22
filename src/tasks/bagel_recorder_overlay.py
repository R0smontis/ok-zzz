# -*- coding: utf-8 -*-
"""贝果录制悬浮窗的宿主：Qt 对象的创建、快照桥接与销毁。

录制节点跑在任务执行线程，Qt 控件只能在 GUI 线程创建与销毁；
这里用一个常驻 GUI 线程的 QObject 做开关，执行线程把任务包经 Signal
排队到 GUI 线程并等待完成（与 ``src.live.runtime.GuiCalls`` 同一套握手），
同步拿到快照桥（或确认面板不可用）。宿主必须建在 GUI 主线程：非主线程
首次调用时拒绝创建，避免 Qt 对象落在线程外。之后录制线程只碰
``RecorderOverlayBridge``——快照经 Signal 排队刷新，不再直接接触 Qt。

Qt 不可用、没有 QApplication、面板创建失败时全部静默降级：
录制本身不依赖悬浮窗。
"""

from __future__ import annotations

import threading
from typing import TYPE_CHECKING

from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from zzz_od.application.bagel.bagel_config import BagelConfig
    from zzz_od.application.bagel.route.recorder_bindings import RecorderBindings
    from zzz_od.application.bagel.route.recorder_overlay import RecorderOverlayBridge
    from zzz_od.context.zzz_context import ZContext

_MARSHAL_TIMEOUT = 5.0
"""执行线程等 GUI 线程接管的最长秒数；超时按面板不可用降级。"""


class _GuiOwner:
    """GUI 线程宿主；open/close 都经 ``job`` Signal 在宿主所在线程执行。"""

    def __init__(self) -> None:
        from PySide6.QtCore import QObject, Signal, Slot

        outer = self

        class _Owner(QObject):
            job = Signal(object)

            def __init__(self) -> None:
                super().__init__()
                self.job.connect(self._execute)

            @Slot(object)
            def _execute(self, box: dict) -> None:
                with box['lock']:
                    if box['cancelled']:
                        return
                    box['started'] = True
                try:
                    box['result'] = box['call']()
                except Exception as error:
                    log.warning('贝果录制悬浮窗界面操作失败', exc_info=True)
                    box['error'] = error
                finally:
                    box['done'].set()
        self.qt: QObject = _Owner()
        self.window = None
        """当前面板（RecorderOverlayWindow）；只在 GUI 线程读写。"""

    def call(self, callback, blocking: bool = True):
        """在 GUI 线程执行回调；执行线程阻塞等结果，GUI 线程直接调用。

        Args:
            callback: 无参 callable，在宿主线程执行。
            blocking: False 时只排队不等结果（close 用）。

        Returns:
            回调返回值；GUI 无响应或出错时返回 None。
        """
        from PySide6.QtCore import QThread
        if self.qt.thread() is QThread.currentThread():
            try:
                return callback()
            except Exception:
                log.warning('贝果录制悬浮窗界面操作失败', exc_info=True)
                return None
        box = {
            'call': callback,
            'done': threading.Event(),
            'result': None,
            'lock': threading.Lock(),
            'cancelled': False,
            'started': False,
        }
        self.qt.job.emit(box)
        if not blocking:
            return None
        if not box['done'].wait(_MARSHAL_TIMEOUT):
            with box['lock']:
                if not box['started']:
                    box['cancelled'] = True
                    log.warning('贝果录制悬浮窗界面没有响应，本次不显示悬浮窗')
                    return None
            # 回调已开始执行：短暂等待其返回，避免丢弃句柄导致悬浮窗孤立
            if not box['done'].wait(0.5):
                log.warning('贝果录制悬浮窗界面没有响应，本次不显示悬浮窗')
                return None
        if 'error' in box:
            return None
        return box['result']


_owner: _GuiOwner | None = None
"""常驻 GUI 线程的宿主单例；None 表示 Qt 不可用或尚未初始化。"""


def _gui_owner() -> _GuiOwner | None:
    """取（或建）GUI 线程宿主；非 GUI 环境返回 None。"""
    global _owner
    if _owner is not None:
        try:
            _owner.qt.thread()
            return _owner
        except RuntimeError:
            return None
    try:
        from PySide6.QtCore import QThread
        from PySide6.QtWidgets import QApplication
    except ImportError:
        return None
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    if app.thread() is not QThread.currentThread():
        # 宿主必须长在 GUI 主线程；任务线程里的首次调用只能空手而归，
        # 由主线程先行初始化（录制节点开面板前先在主线程碰一次）。
        return None
    try:
        _owner = _GuiOwner()
    except Exception:
        return None
    return _owner

def prime_recorder_overlay_owner() -> bool:
    """在 GUI 主线程预建悬浮窗宿主；之后任务线程的首次录制就能开面板。

    Qt 不可用、无 QApplication 或不在主线程时什么都不做。
    启动时调用一次即可（见 ``src.globals.Globals``）。

    Returns:
        宿主就绪（新建或已有）时为 True。
    """
    try:
        return _gui_owner() is not None
    except Exception:
        return False


def _open_in_gui(ctx: ZContext, config: BagelConfig, bindings: RecorderBindings,
                 owner: _GuiOwner) -> RecorderOverlayBridge | None:
    """GUI 线程里创建面板并接上快照桥；已开着时先关掉上一轮。

    Returns:
        快照桥；面板创建失败返回 None。
    """
    _close_in_gui(owner)
    from zzz_od.application.bagel.route.recorder_overlay import (
        RecorderOverlayBridge,
        create_overlay_window,
    )
    overlay = config.record_overlay

    def persist(x: int, y: int, w: int, h: int) -> None:
        try:
            config.update_record_overlay_geometry(x, y, w, h)
        except Exception:
            log.warning('贝果录制悬浮窗几何写配置失败', exc_info=True)

    window = create_overlay_window(bindings, overlay, persist)
    if window is None:
        return None
    hwnd = 0
    controller = getattr(ctx, 'controller', None)
    game_win = getattr(controller, 'game_win', None) if controller is not None else None
    if game_win is not None:
        try:
            hwnd = int(game_win.get_hwnd() or 0)
        except Exception:
            hwnd = 0
    bridge = RecorderOverlayBridge(bindings, '')
    window.attach(bridge, hwnd)
    window.start()
    owner.window = window
    return bridge


def _close_in_gui(owner: _GuiOwner) -> None:
    """GUI 线程里销毁面板；重复调用安全。"""
    window = owner.window
    owner.window = None
    if window is not None:
        try:
            window.close()
        except Exception:
            log.warning('贝果录制悬浮窗关闭异常', exc_info=True)


def open_recorder_overlay(
    ctx: ZContext,
    config: BagelConfig,
    bindings: RecorderBindings,
    name: str = '',
) -> RecorderOverlayBridge | None:
    """在 GUI 线程创建录制悬浮窗并返回快照桥；不可用时返回 None。

    任何线程可调用。返回的桥可以在任何线程喂快照（内部经 Signal 排队）。
    用户在配置里关掉显示（``record_overlay.show``）时直接返回 None。

    Args:
        ctx: 上下文，取游戏窗口句柄用于失焦隐藏。
        config: 贝果配置，读悬浮窗设置、回写拖拽后的几何。
        bindings: 生效的按键绑定，生成按键提示。
        name: 路线显示名称。

    Returns:
        ``RecorderOverlayBridge``；悬浮窗不可用时为 None。
    """
    try:
        if not config.record_overlay.get('show', True):
            return None
        owner = _gui_owner()
        if owner is None:
            return None
        bridge = owner.call(lambda: _open_in_gui(ctx, config, bindings, owner))
        if bridge is not None and name:
            bridge.on_status('准备录制')
        return bridge
    except Exception:
        log.warning('贝果录制悬浮窗打开失败，本次录制不显示悬浮窗', exc_info=True)
        return None


def close_recorder_overlay() -> None:
    """关闭录制悬浮窗；任何线程可调用，重复调用安全。"""
    owner = _owner
    if owner is None:
        return
    try:
        owner.call(lambda: _close_in_gui(owner), blocking=False)
    except Exception:
        log.warning('贝果录制悬浮窗关闭调度失败', exc_info=True)
