"""Canonical recognition pixels and current client pixels share one transform."""
import ctypes
import weakref
from collections import deque
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from numpy.lib.array_utils import byte_bounds


_RGB_SHAPE = (1080, 1920, 3)
_RgbOwner = ctypes.c_uint8 * (1080 * 1920 * 3)
_idle_rgb = deque(maxlen=1)


def _recycle_rgb(storage):
    if not _idle_rgb:
        storage.fill(0)
        _idle_rgb.append(storage)


def _rgb_buffer():
    """One spare allocation. An outstanding frame never blocks the next capture."""
    try:
        storage = _idle_rgb.pop()
    except IndexError:
        storage = np.empty(_RGB_SHAPE, np.uint8)
    # A worker may retain only a crop, a reshaped view or a buffer export.
    # Recycle on release of the shared buffer owner, not the top-level array.
    owner = _RgbOwner.from_buffer(storage)
    weakref.finalize(owner, _recycle_rgb, storage).atexit = False
    return np.ndarray(_RGB_SHAPE, np.uint8, buffer=owner)


@dataclass(frozen=True)
class FrameGeometry:
    width: int
    height: int
    standard_width: int = 1920
    standard_height: int = 1080

    def __post_init__(self):
        if min(self.width, self.height, self.standard_width, self.standard_height) <= 0:
            raise ValueError('Frame dimensions must be positive')

    def to_client(self, x, y):
        return (x*self.width/self.standard_width, y*self.height/self.standard_height)

    def to_standard(self, x, y):
        return (x*self.standard_width/self.width, y*self.standard_height/self.height)

    @property
    def ui_scale(self):
        """Scale of aspect-preserving UI within the stretched recognition frame."""
        x = self.width / self.standard_width
        y = self.height / self.standard_height
        scale = min(x, y)
        return scale / x, scale / y

    def ui_point(self, x, y, *, anchor):
        ax, ay = anchor
        sx, sy = self.ui_scale
        return ax + (x - ax) * sx, ay + (y - ay) * sy

    def snapshot(self):
        return {'source': [self.width, self.height],
                'recognition': [self.standard_width, self.standard_height],
                'scale': [self.width/self.standard_width, self.height/self.standard_height]}


def bgra_view(frame):
    """Return the packed 4-channel view behind ok-script's `bgra[..., :3]` frame, else None.

    OpenCV processes the 3-of-4 channel view about twice as slowly as the packed buffer.
    """
    if (frame is None or frame.size == 0 or frame.dtype != np.uint8 or frame.ndim != 3
            or frame.shape[2] != 3 or frame.strides[2] != 1 or frame.strides[1] != 4):
        return None
    root = frame
    while isinstance(root.base, np.ndarray):
        root = root.base
    # The alpha byte after the last pixel must lie inside the owning buffer.
    if byte_bounds(frame)[1] + 1 > byte_bounds(root)[1]:
        return None
    return np.lib.stride_tricks.as_strided(frame, (*frame.shape[:2], 4), frame.strides, writeable=False)


def copy_bgr(frame, *, downscale_to=None):
    """Own a BGR snapshot without materializing a strided WGC slice in NumPy."""
    packed = bgra_view(frame)
    if downscale_to is not None:
        # INTER_AREA treats channels independently. Drop alpha on the smaller image.
        image = cv2.resize(frame if packed is None else packed, downscale_to, interpolation=cv2.INTER_AREA)
        return image if packed is None else cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    return frame.copy() if packed is None else cv2.cvtColor(packed, cv2.COLOR_BGRA2BGR)


def mask_uid(frame):
    """Black out the in-game UID area in place (1920×1080 reference: x 1814–1920, y 1059–1080)."""
    if frame is None or frame.ndim < 2:
        return frame
    height, width = frame.shape[:2]
    frame[int(height * 1059 / 1080):height, int(width * 1814 / 1920):width] = 0
    return frame


def resize_for_recognition(frame, width=1920, height=1080):
    if frame is None or frame.size == 0 or frame.ndim not in (2, 3):
        return None
    if frame.shape[:2] == (height, width):
        return frame
    interpolation = cv2.INTER_AREA if frame.shape[1] > width or frame.shape[0] > height else cv2.INTER_CUBIC
    return cv2.resize(frame, (width, height), interpolation=interpolation)


@lru_cache(maxsize=1)
def _frame_converter():
    """Load only the versioned converter shipped next to the desktop executable."""
    from src.desktop.host import executable

    try:
        library = ctypes.CDLL(str(executable().with_name('ok_zzz_pixels.dll')))
        convert = library.NormalizeBgra1080V1
    except (OSError, AttributeError):
        # Source-only runs and older desktop bundles use OpenCV.
        return None
    convert.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_ssize_t, ctypes.c_void_p)
    convert.restype = ctypes.c_int
    return convert


def normalize_bgr(frame, width=1920, height=1080):
    bgra = bgra_view(frame)
    if bgra is not None:
        # bgra_view has checked the pixel layout and the final alpha byte.
        # The converter accepts a padded row pitch and owns no frame references.
        h, w = bgra.shape[:2]
        if (w, h) == (width, height) == (1920, 1080):
            return cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB, dst=_rgb_buffer())
        if ((width, height) == (1920, 1080) and (w, h) in ((2560, 1440), (3840, 2160))
                and bgra.strides[0] >= w * 4):
            convert = _frame_converter()
            if convert is not None:
                rgb = _rgb_buffer()
                if convert(bgra.ctypes.data, w, h, bgra.strides[0], rgb.ctypes.data):
                    return rgb
        # For 4K -> 1080p INTER_AREA averages independent 2x2 blocks. Resize
        # the packed pixels first so the channel swap touches only 1/4 as many.
        if bgra.shape[:2] == (height * 2, width * 2):
            return cv2.cvtColor(resize_for_recognition(bgra, width, height), cv2.COLOR_BGRA2RGB)
        # Other ratios benefit from dropping alpha before resizing.
        return resize_for_recognition(cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB), width, height)
    normalized = resize_for_recognition(frame, width, height)
    if normalized is None:
        return None
    if normalized.ndim == 2:
        return cv2.cvtColor(normalized, cv2.COLOR_GRAY2RGB)
    if normalized.shape[2] not in (3, 4):
        return None
    return cv2.cvtColor(normalized, cv2.COLOR_BGR2RGB)
