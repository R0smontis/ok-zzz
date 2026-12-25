"""Reuse the image part of masked portrait correlation within one HUD crop."""
import cv2
import numpy as np

from onedragon.base.matcher.template_matcher import TemplateMatcher

_THRESHOLD = 0.8
_MIN_CANDIDATES = 8
_MIN_STD = 8


def _window_norms(image, mask, count):
    """Per-position RGB norm after subtracting each masked channel mean."""
    weights = (mask != 0).astype(np.float32)
    # Sum over channels of sum(x²) - sum(x)² / count, for each mask position.
    squares = cv2.transform(cv2.multiply(image, image), np.ones((1, 3), np.float32))
    energy = cv2.matchTemplate(squares, weights, cv2.TM_CCORR)
    for channel in cv2.split(image):
        sums = cv2.matchTemplate(channel, weights, cv2.TM_CCORR)
        energy -= sums * sums / count
    # On nearly uniform patches the subtraction loses precision. Let the
    # original matcher handle the entire mask, including its NaN/Inf policy.
    if not np.isfinite(energy).all() or energy.min() < 3 * count * _MIN_STD**2:
        return None
    return np.sqrt(energy)


class PortraitSearch:
    """Discard only clear misses. Original OpenCV scores still decide every match."""

    def __init__(self, ctx, image, candidate_count, *, shared_mask=False):
        self.ctx = ctx
        self.image = image
        self._norms = {}
        self._source = None
        # Backup and quick-assist portraits usually have one common mask.
        # This is a cost hint only. _clear_miss still compares every mask.
        minimum = 3 if shared_mask else _MIN_CANDIDATES
        if (candidate_count >= minimum and isinstance(ctx.tm, TemplateMatcher)
                and ctx.tm.template_loader is ctx.template_loader
                and isinstance(image, np.ndarray) and image.dtype == np.uint8
                and image.ndim == 3 and image.shape[2] == 3):
            self._source = image.astype(np.float32)

    def _clear_miss(self, raw, mask):
        if (raw is None or mask is None or raw.dtype != np.uint8 or mask.dtype != np.uint8
                or raw.ndim != 3 or raw.shape[2] != 3 or mask.shape != raw.shape[:2]
                or raw.shape[0] > self.image.shape[0] or raw.shape[1] > self.image.shape[1]):
            return False
        key = mask.shape, mask.tobytes()
        if key not in self._norms:
            count = cv2.countNonZero(mask)
            norms = _window_norms(self._source, mask, count) if count else None
            self._norms[key] = norms, count
        norms, count = self._norms[key]
        if norms is None:
            return False
        # For a binary mask the centered template sums to zero per channel.
        # Its dot product with the uncentered image gives the CCOEFF numerator.
        centered = cv2.subtract(raw, cv2.mean(raw, mask), mask=mask, dtype=cv2.CV_32F)
        norm = cv2.norm(centered)
        if norm * norm < 3 * count * _MIN_STD**2:
            return False
        dots = cv2.matchTemplate(self._source, centered, cv2.TM_CCORR)
        # Stay well away from the decision boundary despite float32 rounding.
        return bool(np.all(dots < norms * (norm * (_THRESHOLD - 0.1))))

    def match(self, name):
        template = self.ctx.template_loader.get_template('battle', name)
        if template is None:
            return None
        if self._source is not None and self._clear_miss(template.raw, template.mask):
            return None
        return self.ctx.tm.match_template(self.image, 'battle', name, threshold=_THRESHOLD).max
