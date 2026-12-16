"""Read the in-run countdown without treating an unreadable frame as zero.

The countdown is a seven-segment display whose unlit segments stay faintly visible.
OCR reads those ghosts: on live frames it returned nothing for most captures and
``15:03`` for a display showing ``16:09``. The segments sit at fixed pixels, so they
are sampled directly; the colon and the decimal point locate the display and reject
every other picture.
"""
from __future__ import annotations

from math import isfinite
from typing import TYPE_CHECKING

import cv2
import numpy as np
from src.runtime.frame_geometry import FrameGeometry

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext


_MARGIN = 6
_LEFT, _TOP = 1604 - _MARGIN, 66 - _MARGIN
_WIDTH, _HEIGHT = 152 + 2 * _MARGIN, 31 + 2 * _MARGIN
"""Display crop in the 16:9 reference frame, with room for a few pixels of drift."""
_LIT = 150
"""Lit segments are near white; ghost segments stay below 100."""
_RUN_SECONDS = 25 * 60
_FIRST_READ_TIMEOUT = 30
"""两段录像同局相邻有效读数的最长间隔为 27 秒，首读额外留 3 秒。"""
_COLON_X, _COLON_TOP, _POINT_GAP = 51, 8, 51
_DIGIT_X = (7, 29, 58, 80, 110, 131)
"""Left edge of MM, SS and the two hundredths digits, relative to the display."""
_SEGMENTS = (
    ('a', 8, 5, 3, 1), ('b', 15, 10, 1, 2), ('c', 15, 20, 1, 2), ('d', 8, 25, 3, 1),
    ('e', 1, 20, 1, 2), ('f', 1, 10, 1, 2), ('g', 8, 15, 3, 1),
)
"""Segment name, centre offset inside a digit and half extents of the sampled box."""
_DIGITS = {
    'abcdef': 0, 'bc': 1, 'abdeg': 2, 'abcdg': 3, 'bcfg': 4, 'acdfg': 5, 'acdefg': 6,
    'abc': 7, 'abcdefg': 8, 'abcdfg': 9,
}


def _display(ctx: ZContext, screen: MatLike) -> MatLike:
    """Crop the display, undoing the stretch of clients that are not 16:9."""
    geometry = getattr(ctx.controller, 'frame_geometry', None)
    if isinstance(geometry, dict) and geometry.get('source'):
        size = FrameGeometry(*geometry['source'])
        sx, sy = size.ui_scale
        if (sx, sy) != (1, 1):
            x, y = size.ui_point(_LEFT, _TOP, anchor=(1919, 0))
            matrix = np.array([[sx, 0, x], [0, sy, y]], dtype=np.float32)
            return cv2.warpAffine(screen, matrix, (_WIDTH, _HEIGHT),
                                  flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    return screen[_TOP:_TOP + _HEIGHT, _LEFT:_LEFT + _WIDTH]


def _mark(lit: MatLike, left: int, minimum: int) -> tuple[int, int, int] | None:
    """Two adjacent lit columns of the colon or the point: column, first row, last row."""
    columns = lit[:, left:left + 10].sum(axis=0)
    best = int(np.argmax(columns[:-1] + columns[1:]))
    if columns[best] < minimum or columns[best + 1] < minimum:
        return None
    rows = np.nonzero(lit[:, left + best:left + best + 2].any(axis=1))[0]
    return left + best, int(rows[0]), int(rows[-1])


def read_remaining_seconds(ctx: ZContext, screen: MatLike) -> int | None:
    if screen is None or screen.shape != (1080, 1920, 3):
        return None
    lit = _display(ctx, screen).max(axis=2) > _LIT
    seconds = _read_display(lit, 0)
    if seconds is not None:
        return seconds
    # 录像 B 的 1152×720 画面校正纵向拉伸后，冒号与小数点仍同时左移了 6 px。
    geometry = getattr(ctx.controller, 'frame_geometry', None)
    source = geometry.get('source') if isinstance(geometry, dict) else None
    if source and source[0] * 10 == source[1] * 16:
        return _read_display(lit, -6)
    return None


def _read_display(lit: MatLike, shift: int) -> int | None:
    left = _MARGIN + _COLON_X - 4 + shift
    colon = _mark(lit, left, 8)
    point = _mark(lit, left + _POINT_GAP, 4)
    if colon is None or point is None:
        return None
    dx, dy = colon[0] - _MARGIN - _COLON_X, colon[1] - _MARGIN - _COLON_TOP
    if (abs(dx - shift) > 4 or abs(dy) > 4 or abs(point[0] - colon[0] - _POINT_GAP) > 1
            or abs(point[2] - colon[2] - 3) > 2):
        return None
    digits = []
    for left in _DIGIT_X[:4]:
        x, y = _MARGIN + dx + left, _MARGIN + dy
        shown = ''.join(
            name for name, cx, cy, half_width, half_height in _SEGMENTS
            if lit[y + cy - half_height:y + cy + half_height + 1,
                   x + cx - half_width:x + cx + half_width + 1].mean() >= .4
        )
        if shown not in _DIGITS:
            return None
        digits.append(_DIGITS[shown])
    seconds = digits[2] * 10 + digits[3]
    total = (digits[0] * 10 + digits[1]) * 60 + seconds
    if seconds > 59 or total > _RUN_SECONDS:
        return None
    return total


class ExtractionBudget:
    """Keep counting through gaps and require corroboration before extending a deadline."""

    def __init__(self, closes_at: int, margin: int) -> None:
        self.threshold = closes_at + margin
        self._read_after = float('-inf')
        self._first_attempt: float | None = None
        self._expires_at: float | None = None
        self._last_seconds: int | None = None
        self._pending_expiry: float | None = None

    def observe(self, ctx: ZContext, screen: MatLike, now: float) -> None:
        if not isfinite(now) or now < self._read_after:
            return
        if self._first_attempt is None:
            self._first_attempt = now
        seconds = read_remaining_seconds(ctx, screen)
        self._read_after = now + 5
        if seconds is None or not 0 <= seconds <= _RUN_SECONDS:
            self._pending_expiry = None
            if self._expires_at is None:
                self._read_after = now + 1
            return
        if self._last_seconds is not None and seconds > self._last_seconds:
            self._pending_expiry = None
            return
        expiry = now + seconds
        if self._expires_at is not None and expiry > self._expires_at:
            # 游戏暂停会推迟截止时间。要求两次读数推算的截止时刻一致，容许整秒截断。
            if self._pending_expiry is None or abs(expiry - self._pending_expiry) > 1:
                self._pending_expiry = expiry
                return
            expiry = min(expiry, self._pending_expiry)
        self._expires_at = expiry
        self._last_seconds = seconds
        self._pending_expiry = None

    def decision(self, now: float, remaining_containers: int) -> str | None:
        if not isfinite(now):
            return 'exit'
        if self._expires_at is None:
            if self._first_attempt is not None and now - self._first_attempt >= _FIRST_READ_TIMEOUT:
                return 'exit'
            return None
        remaining = self._expires_at - now
        if remaining <= self.threshold:
            return 'exit'
        if remaining <= self.threshold + 20 * remaining_containers:
            return 'skip'
        return None
