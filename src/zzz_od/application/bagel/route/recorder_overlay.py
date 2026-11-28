# -*- coding: utf-8 -*-
# 移植自 ZenlessZoneZero-OneDragon (GPL-3.0)
# 来源: https://github.com/OneDragon-Anything/ZenlessZoneZero-OneDragon
# 路径: one_dragon_qt/overlay/panels/resizable_panel.py（精简适配）
# 本文件随 ok-zzz 以 GPL-3.0 继续分发。
"""贝果录制悬浮窗：录制状态与打点的被动显示面板。

窗口交互（无边框拖拽/边缘缩放、置顶不抢焦、排除截图）精简自 one_dragon_qt 的
overlay 系统；本模块只保留一个录制面板所需的交互，不含编辑模式与多面板管理。

设计要点：

- 录制是前台手动操作：面板绝不抢游戏焦点（Tool + ShowWithoutActivating + NoFocus），
  按键监听仍是 pynput 被动观察，面板不吞任何游戏输入。
- 面板可能盖住右上角小地图：必须 ``SetWindowDisplayAffinity`` 排除出截图，
  否则定位把小地图里的面板当画面内容。需要 Windows build ≥ 19041，低版本静默跳过。
- 录制回调在后台线程，严禁直接触碰控件；快照经 ``RecorderOverlayBridge`` 的
  Signal 排队到 GUI 线程。
- 几何持久化只在拖拽/缩放结束的信号里写（release 天然防抖）；
  屏幕坐标是 Qt 逻辑像素，启用了 PassThrough 高 DPI 时与物理像素一致。
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import TYPE_CHECKING
from onedragon.utils.log_utils import log

if TYPE_CHECKING:
    from collections.abc import Callable

    from zzz_od.application.bagel.route.recorder_bindings import RecorderBindings

WDA_EXCLUDEFROMCAPTURE = 0x11
"""窗口排除出截图/录屏的 display affinity。"""

MINIMIZED_POSITION = -32000
"""最小化窗口的坐标停在这个值附近。"""

DEFAULT_WIDTH = 300
DEFAULT_HEIGHT = 240
"""未配置位置尺寸时的默认大小。"""

MAX_POINTS_SHOWN = 8
"""面板里最多列出的最近打点数，超出只留计数。"""

EDGE_MARGIN = 6
"""边缘缩放的热区宽度（像素）。"""

EDGE_LEFT = 1
EDGE_RIGHT = 2
EDGE_TOP = 4
EDGE_BOTTOM = 8
EDGE_NONE = 0


def exclude_from_capture(hwnd: int) -> bool:
    """把窗口排除出截图与录屏；不支持时静默失败。

    Args:
        hwnd: 窗口句柄。

    Returns:
        设置成功为 True。
    """
    if not sys.platform.startswith('win'):
        return False
    try:
        if sys.getwindowsversion().build < 19041:
            return False
        return bool(ctypes.windll.user32.SetWindowDisplayAffinity(int(hwnd), WDA_EXCLUDEFROMCAPTURE))
    except (AttributeError, OSError):
        return False


def hwnd_minimized(hwnd: int) -> bool:
    """窗口是否已最小化；坐标停在 -32000 的也算。"""
    if not sys.platform.startswith('win'):
        return False
    try:
        if ctypes.windll.user32.IsIconic(int(hwnd)):
            return True
        placement = _WINDOWPLACEMENT()
        placement.length = ctypes.sizeof(_WINDOWPLACEMENT)
        if not ctypes.windll.user32.GetWindowPlacement(int(hwnd), ctypes.byref(placement)):
            return False
        return placement.showCmd == 2 or placement.rcNormalPosition.left <= MINIMIZED_POSITION
    except (AttributeError, OSError):
        return False


class _WINDOWPLACEMENT(ctypes.Structure):
    _fields_ = [
        ('length', wintypes.UINT),
        ('flags', wintypes.UINT),
        ('showCmd', wintypes.UINT),
        ('ptMinPosition', wintypes.POINT),
        ('ptMaxPosition', wintypes.POINT),
        ('rcNormalPosition', wintypes.RECT),
    ]


def hint_lines(bindings: RecorderBindings) -> list[str]:
    """按配置的绑定生成按键提示行，供界面与测试共用。

    Args:
        bindings: 当前生效的按键绑定。

    Returns:
        每行一条「按键 说明」。
    """
    from zzz_od.application.bagel.route.route_model import POINT_KIND_LIST
    lines = [
        f'{bindings.display(bindings.key_of(kind))} {label}'
        for kind, label in POINT_KIND_LIST
    ]
    lines.append(f'{bindings.display(bindings.undo_key)} 删除上一个点')
    lines.append(f'{bindings.display(bindings.save_key)} 保存并结束')
    return lines


class RecorderOverlayBridge:
    """后台线程到 GUI 线程的快照桥。

    录制器的回调在后台线程，快照经 Qt Signal 排队到 GUI 线程刷新面板；
    快照本身用锁保护，两边都不会读到写了一半的状态。
    """

    def __init__(self, bindings: RecorderBindings, name: str) -> None:
        """
        Args:
            bindings: 生效的按键绑定，生成按键提示用。
            name: 路线显示名称。
        """
        import threading

        from PySide6.QtCore import QObject, Signal

        class _Signals(QObject):
            updated = Signal(object)

        self._signals = _Signals()
        self.updated = self._signals.updated
        self._lock = threading.Lock()
        self._snapshot: dict[str, object] = {
            'name': name,
            'status': '准备录制',
            'points': [],
            'count': 0,
            'hints': hint_lines(bindings),
            'layer': None,
            'center': None,
            'fps': None,
            'score': None,
        }

    def snapshot(self) -> dict[str, object]:
        """当前快照的副本；测试与面板初始化用。"""
        with self._lock:
            return {**self._snapshot, 'points': list(self._snapshot['points'])}

    def on_status(self, text: str) -> None:
        """录制器阶段/结果文字。"""
        self._update(status=str(text))

    def on_point(self, point) -> None:
        """打下一个点：追加到末尾列表。"""
        from zzz_od.application.bagel.route.route_model import KIND_LABELS
        points = list(self._snapshot['points'])
        points.append(f'{len(points) + 1}. {KIND_LABELS.get(point.kind, point.kind)}')
        self._update(points=points, count=len(points))

    def on_undo(self) -> None:
        """删掉一个点：去掉末尾。"""
        points = list(self._snapshot['points'])
        if points:
            points.pop()
        self._update(points=points, count=len(points))

    def on_stats(self, stats: dict) -> None:
        """每帧定位统计；只取面板要显示的字段。"""
        layer = stats.get('layer')
        center = stats.get('center')
        self._update(
            layer=layer if type(layer) is str or layer is None else str(layer),
            center=tuple(center) if center is not None else None,
            fps=float(stats['fps']) if stats.get('fps') else None,
            score=float(stats['score']) if stats.get('score') is not None else None,
        )

    def _update(self, **changes) -> None:
        """合并快照并通知 GUI 线程；任何线程都可调用。"""
        with self._lock:
            self._snapshot.update(changes)
            snapshot = {**self._snapshot, 'points': list(self._snapshot['points'])}
        self.updated.emit(snapshot)


def create_overlay_window(
    bindings: RecorderBindings,
    overlay_config: dict[str, object],
    on_geometry: Callable[[int, int, int, int], None] | None = None,
) -> object | None:
    """创建录制悬浮窗；Qt 不可用或无显示时返回 None，录制照常进行。

    Args:
        bindings: 生效的按键绑定，生成按键提示。
        overlay_config: ``BagelConfig.record_overlay`` 读出的设置。
        on_geometry: 拖拽/缩放结束后的几何回写回调 (x, y, w, h)。

    Returns:
        ``RecorderOverlayWindow`` 实例；创建失败返回 None。
    """
    try:
        from PySide6.QtWidgets import QApplication
        if QApplication.instance() is None:
            return None
        return RecorderOverlayWindow(bindings, overlay_config, on_geometry)
    except Exception:
        return None


class RecorderOverlayWindow:
    """录制状态面板：无边框、置顶、不抢焦、排除截图、可拖拽可缩放。

    本体是组合而非继承 ``QFrame``：模块导入不依赖 PySide6（无显示环境可导入），
    Qt 类型在使用时解析。
    """

    def __init__(
        self,
        bindings: RecorderBindings,
        overlay_config: dict[str, object],
        on_geometry: Callable[[int, int, int, int], None] | None = None,
    ) -> None:
        """
        Args:
            bindings: 生效的按键绑定。
            overlay_config: 持久化的 show/x/y/w/h 设置。
            on_geometry: 几何变化回写回调。
        """
        from PySide6.QtCore import QPoint, QRect, Qt, QTimer
        from PySide6.QtGui import QColor, QMouseEvent, QPainter, QPainterPath, QPen
        from PySide6.QtWidgets import QFrame

        outer = self

        self._user_visible: bool = bool(overlay_config.get('show', True))

        self._qt = Qt
        self._header_height = 26
        self._dragging = False
        self._resizing = False
        self._active_edge = EDGE_NONE
        self._press_pos = QPoint()
        self._press_geometry = QRect()
        self._on_geometry = on_geometry

        class _Panel(QFrame):
            """无边框面板本体；头部拖拽、边缘缩放。"""

            def mousePressEvent(self, event: QMouseEvent) -> None:
                if event.button() != Qt.MouseButton.LeftButton:
                    return super().mousePressEvent(event)
                outer._press_pos = event.globalPosition().toPoint()
                outer._press_geometry = self.geometry()
                pos = event.position().toPoint()
                outer._active_edge = outer._hit_test(pos)
                if outer._active_edge != EDGE_NONE:
                    outer._resizing = True
                elif pos.y() <= outer._header_height:
                    outer._dragging = True
                super().mousePressEvent(event)

            def mouseMoveEvent(self, event: QMouseEvent) -> None:
                pos = event.position().toPoint()
                if not outer._dragging and not outer._resizing:
                    outer._update_cursor(pos)
                    return super().mouseMoveEvent(event)
                delta = event.globalPosition().toPoint() - outer._press_pos
                geom = QRect(outer._press_geometry)
                if outer._dragging:
                    geom.moveTopLeft(outer._press_geometry.topLeft() + delta)
                else:
                    if outer._active_edge & EDGE_LEFT:
                        geom.setLeft(outer._press_geometry.left() + delta.x())
                    if outer._active_edge & EDGE_RIGHT:
                        geom.setRight(outer._press_geometry.right() + delta.x())
                    if outer._active_edge & EDGE_TOP:
                        geom.setTop(outer._press_geometry.top() + delta.y())
                    if outer._active_edge & EDGE_BOTTOM:
                        geom.setBottom(outer._press_geometry.bottom() + delta.y())
                self.setGeometry(outer._normalize(geom))
                super().mouseMoveEvent(event)

            def mouseReleaseEvent(self, event: QMouseEvent) -> None:
                changed = outer._dragging or outer._resizing
                outer._dragging = False
                outer._resizing = False
                outer._active_edge = EDGE_NONE
                self.unsetCursor()
                if changed:
                    geom = self.geometry()
                    outer._persist_geometry(geom.x(), geom.y(), geom.width(), geom.height())
                super().mouseReleaseEvent(event)

            def paintEvent(self, event) -> None:
                painter = QPainter(self)
                painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
                rect = self.rect().adjusted(1, 1, -1, -1)
                path = QPainterPath()
                path.addRoundedRect(rect, 8, 8)
                painter.fillPath(path, QColor(12, 12, 14, 190))
                painter.setPen(QPen(QColor(255, 255, 255, 46), 1))
                painter.drawPath(path)
                painter.end()
                super().paintEvent(event)

        self._panel = _Panel()
        self._setup_window(overlay_config)
        self._build_content(bindings)

        # 游戏失焦隐藏/回焦恢复的检查定时器；hwnd 由 attach 提供。
        self._hwnd: int | None = None
        self._follow_timer = QTimer(self._panel)
        self._follow_timer.setInterval(200)
        self._follow_timer.timeout.connect(self._follow_game)
        self._follow_timer.start()

    def _setup_window(self, overlay_config: dict[str, object]) -> None:
        """置顶不抢焦、半透明背景、排除截图；恢复持久化的几何。"""
        Qt = self._qt
        panel = self._panel
        panel.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowStaysOnTopHint
        )
        panel.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        panel.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        panel.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        panel.setMouseTracking(True)
        panel.setMinimumSize(220, 140)

        width = overlay_config.get('w') or DEFAULT_WIDTH
        height = overlay_config.get('h') or DEFAULT_HEIGHT
        x = overlay_config.get('x')
        y = overlay_config.get('y')
        if x is None or y is None:
            x, y = 40, 60
        panel.setGeometry(int(x), int(y), int(width), int(height))
        panel.setGeometry(self._normalize(panel.geometry()))
        exclude_from_capture(int(panel.winId()))

    def _build_content(self, bindings: RecorderBindings) -> None:
        """状态、定位、打点列表与按键提示。"""
        from PySide6.QtWidgets import QLabel, QVBoxLayout

        panel = self._panel
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(10, 6, 10, 8)
        layout.setSpacing(2)

        title = QLabel('贝果录制', panel)
        title.setStyleSheet('color: #f0f0f0; font-size: 12px; font-weight: 600; background: transparent;')
        title.setFixedHeight(self._header_height - 4)
        layout.addWidget(title)

        self._status_label = QLabel('准备录制', panel)
        self._status_label.setStyleSheet('color: #ffd666; font-size: 12px; background: transparent;')
        self._status_label.setWordWrap(True)
        layout.addWidget(self._status_label)

        self._locate_label = QLabel('', panel)
        self._locate_label.setStyleSheet('color: #9ad1ff; font-size: 11px; background: transparent;')
        layout.addWidget(self._locate_label)

        self._points_label = QLabel('', panel)
        self._points_label.setStyleSheet('color: #e8e8e8; font-size: 11px; background: transparent;')
        self._points_label.setWordWrap(True)
        layout.addWidget(self._points_label, 1)

        self._hints_label = QLabel('\n'.join(hint_lines(bindings)), panel)
        self._hints_label.setStyleSheet('color: #909090; font-size: 10px; background: transparent;')
        layout.addWidget(self._hints_label)

    # ------------------------------------------------------------------
    # 生命周期与跟随
    # ------------------------------------------------------------------

    @property
    def widget(self):
        """面板控件本体；测试与宿主管理生命周期用。"""
        return self._panel

    def attach(self, bridge: RecorderOverlayBridge, hwnd: int) -> None:
        """绑定快照桥与游戏窗口；快照更新排队到 GUI 线程刷新。

        Args:
            bridge: 录制回调汇集的快照桥。
            hwnd: 游戏窗口句柄，失焦/最小化时隐藏面板。
        """
        self._hwnd = int(hwnd) if hwnd else None
        bridge.updated.connect(self.refresh, self._qt.ConnectionType.QueuedConnection)
        self.refresh(bridge.snapshot())

    def set_visible(self, visible: bool) -> None:
        """配置里的显示开关；关闭后跟随逻辑不再自动显示。"""
        self._user_visible = bool(visible)
        if not self._user_visible and self._panel.isVisible():
            self._panel.hide()

    def start(self) -> None:
        """亮起面板；游戏不在前台时跟随逻辑会立即隐藏，hwnd 未知时也先藏。"""
        if self._user_visible and self._hwnd:
            self._panel.show()
            self._panel.raise_()
        self._follow_game()

    def close(self) -> None:
        """结束录制：停跟随定时器并销毁窗口。"""
        self._follow_timer.stop()
        self._panel.close()
        self._panel.deleteLater()

    def _follow_game(self) -> None:
        """游戏前台且未最小化才显示；切出游戏立即隐藏，录制本身不受影响。"""
        if self._hwnd is None or not self._user_visible:
            if self._panel.isVisible():
                self._panel.hide()
            return
        try:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        except (AttributeError, OSError):
            return
        active = hwnd == self._hwnd and not hwnd_minimized(self._hwnd)
        if active and not self._panel.isVisible():
            self._panel.show()
            self._panel.raise_()
        elif not active and self._panel.isVisible():
            self._panel.hide()

    # ------------------------------------------------------------------
    # 快照刷新（GUI 线程）
    # ------------------------------------------------------------------

    def refresh(self, snapshot: dict[str, object]) -> None:
        """用快照刷新全部文案；只经 Signal 在 GUI 线程触发。"""
        status = snapshot.get('status') or ''
        self._status_label.setText(str(status))
        count = int(snapshot.get('count') or 0)
        layer = snapshot.get('layer')
        center = snapshot.get('center')
        fps = snapshot.get('fps')
        if center is not None and layer:
            locate = f'{layer} · ({center[0]:.0f}, {center[1]:.0f})'
        elif layer:
            locate = str(layer)
        else:
            locate = '未定位'
        if fps:
            locate = f'{locate} · {fps:.0f}fps'
        self._locate_label.setText(locate)

        points = list(snapshot.get('points') or [])
        if not points:
            points_text = f'已打 {count} 点' if count == 0 else ''
        else:
            shown = points[-MAX_POINTS_SHOWN:]
            points_text = f'已打 {count} 点\n' + '\n'.join(shown)
        self._points_label.setText(points_text)

    # ------------------------------------------------------------------
    # 拖拽与缩放
    # ------------------------------------------------------------------

    def _hit_test(self, pos) -> int:
        """边缘命中测试；角部是位并集。"""
        edge = EDGE_NONE
        if pos.x() <= EDGE_MARGIN:
            edge |= EDGE_LEFT
        elif pos.x() >= self._panel.width() - EDGE_MARGIN:
            edge |= EDGE_RIGHT
        if pos.y() <= EDGE_MARGIN:
            edge |= EDGE_TOP
        elif pos.y() >= self._panel.height() - EDGE_MARGIN:
            edge |= EDGE_BOTTOM
        return edge

    def _update_cursor(self, pos) -> None:
        """按命中位置切换拖拽/缩放的鼠标形状。"""
        Qt = self._qt
        edge = self._hit_test(pos)
        if edge in (EDGE_LEFT, EDGE_RIGHT):
            self._panel.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edge in (EDGE_TOP, EDGE_BOTTOM):
            self._panel.setCursor(Qt.CursorShape.SizeVerCursor)
        elif edge in (EDGE_LEFT | EDGE_TOP, EDGE_RIGHT | EDGE_BOTTOM):
            self._panel.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edge in (EDGE_RIGHT | EDGE_TOP, EDGE_LEFT | EDGE_BOTTOM):
            self._panel.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif pos.y() <= self._header_height:
            self._panel.setCursor(Qt.CursorShape.SizeAllCursor)
        else:
            self._panel.unsetCursor()

    def _normalize(self, geom):
        """钳制最小尺寸并保持在屏幕可用范围内。"""
        from PySide6.QtGui import QGuiApplication

        min_width, min_height = 220, 140
        if geom.width() < min_width:
            if self._active_edge & EDGE_LEFT:
                geom.setLeft(geom.right() - min_width + 1)
            else:
                geom.setWidth(min_width)
        if geom.height() < min_height:
            if self._active_edge & EDGE_TOP:
                geom.setTop(geom.bottom() - min_height + 1)
            else:
                geom.setHeight(min_height)
        screen = QGuiApplication.screenAt(geom.center()) or QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            if geom.left() < avail.left():
                geom.moveLeft(avail.left())
            if geom.top() < avail.top():
                geom.moveTop(avail.top())
            if geom.right() > avail.right():
                geom.moveLeft(max(avail.left(), avail.right() - geom.width() + 1))
            if geom.bottom() > avail.bottom():
                geom.moveTop(max(avail.top(), avail.bottom() - geom.height() + 1))
        return geom

    def _persist_geometry(self, x: int, y: int, w: int, h: int) -> None:
        """拖拽/缩放结束时回写几何；只在 release 触发，移动中不写盘。"""
        if self._on_geometry is not None:
            try:
                self._on_geometry(x, y, w, h)
            except Exception:
                log.warning('贝果录制悬浮窗几何保存失败', exc_info=True)
