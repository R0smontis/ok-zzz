"""Read the in-run countdown without treating an unreadable frame as zero."""
from __future__ import annotations

import re
from typing import TYPE_CHECKING

from .screen import read_area

if TYPE_CHECKING:
    from cv2.typing import MatLike
    from zzz_od.context.zzz_context import ZContext


_COUNTDOWN = re.compile(r'([0-9]{1,2})[:：]([0-5][0-9])(?:[.．:：][0-9]{1,2})?')
# The seven-segment colon is sometimes read as 1. Require the fractional suffix.
_MISREAD_COLON = re.compile(r'([0-9]{1,2})1([0-5][0-9])[.．][0-9]{2}')


def read_remaining_seconds(ctx: ZContext, screen: MatLike) -> int | None:
    text = read_area(ctx, screen, '贝果-局内', '计时')
    compact = ''.join(text.split())
    match = _COUNTDOWN.fullmatch(compact) or _MISREAD_COLON.fullmatch(compact)
    if match is None:
        return None
    return int(match[1]) * 60 + int(match[2])


class ExtractionBudget:
    """Retain the last credible read and count down while the HUD is obscured."""

    def __init__(self, closes_at: int, margin: int) -> None:
        self.threshold = closes_at + margin
        self._read_after = float('-inf')
        self._expires_at: float | None = None

    def observe(self, ctx: ZContext, screen: MatLike, now: float) -> None:
        if now < self._read_after:
            return
        self._read_after = now + 5
        seconds = read_remaining_seconds(ctx, screen)
        if seconds is not None:
            self._expires_at = now + seconds

    def decision(self, now: float, remaining_containers: int) -> str | None:
        if self._expires_at is None:
            return None
        remaining = self._expires_at - now
        if remaining <= self.threshold:
            return 'exit'
        if remaining <= self.threshold + 20 * remaining_containers:
            return 'skip'
        return None
