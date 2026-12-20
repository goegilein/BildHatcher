"""ImageDocument and the RGBA image conventions (docs/archive/REVISION_PLAN.md section 2).

Images are uint8 RGBA arrays (H, W, 4) with a binary alpha: 255 = opaque (hatched), 0 = transparent
(background, never hatched). Transparent pixels are always stored as (0, 0, 0, 0), so a whole pixel can be
compared as one value. `normalize` establishes this invariant and is applied whenever an image is stored.
"""
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

TRANSPARENT = (0, 0, 0, 0)
ALPHA_THRESHOLD = 128  # alpha >= threshold counts as opaque when binarizing


_OPAQUE = np.uint32(0xFF000000)  # alpha 255 in a packed pixel


def packed(image):
    """Each pixel of an uint8 RGBA image as one uint32 (H, W), alpha in the highest byte. Working on whole pixels
    is many times faster than on the four channels (large images)."""
    return np.ascontiguousarray(image).view("<u4")[..., 0]


def _unpacked(pixels):
    return np.ascontiguousarray(pixels, dtype="<u4")[..., None].view(np.uint8)


def normalize(image):
    """Copy of `image` as RGBA with binary alpha and zeroed transparent pixels. Accepts gray, RGB or RGBA."""
    image = np.asarray(image)
    if image.ndim == 2:
        image = np.stack([image] * 3, axis=-1)
    image = image.astype(np.uint8, copy=False)
    if image.shape[2] == 3:
        return np.dstack([image, np.full(image.shape[:2], 255, np.uint8)])
    pixels = packed(image)
    return _unpacked(np.where(pixels >= np.uint32(ALPHA_THRESHOLD << 24), pixels | _OPAQUE, np.uint32(0)))


def from_rgb(rgb, white_is_background=True):
    """RGB image -> RGBA; pure white becomes transparent if white_is_background."""
    rgba = normalize(rgb)
    if white_is_background:
        packed(rgba)[packed(rgba) == np.uint32(0xFFFFFFFF)] = 0
    return rgba


def from_rgba(rgba):
    """RGBA with arbitrary alpha -> binary alpha; kept pixels are composited over white so soft edges keep their look."""
    rgba = np.asarray(rgba)
    image = normalize(rgba)
    alpha = rgba[..., 3]
    soft = np.flatnonzero((alpha >= ALPHA_THRESHOLD) & (alpha < 255))  # only these change their colour
    if len(soft):
        pixels = rgba.reshape(-1, 4)[soft].astype(np.float32)
        a = pixels[:, 3:4] / 255
        image.reshape(-1, 4)[soft, :3] = np.round(pixels[:, :3] * a + 255 * (1 - a)).astype(np.uint8)
    return image


def color_counts(image):
    """(colours, counts) of the opaque pixels of a normalized image; colours packed as in `packed`, ascending."""
    pixels = packed(image).reshape(-1)
    starts = np.flatnonzero(pixels[1:] != pixels[:-1]) + 1  # runs of one colour: few in drawings
    if len(starts) > len(pixels) // 8:  # a photo: no gain
        colors, counts = np.unique(pixels, return_counts=True)
    else:
        starts = np.concatenate([[0], starts]) if len(pixels) else starts
        lengths = np.diff(starts, append=len(pixels))
        colors, index = np.unique(pixels[starts], return_inverse=True)
        counts = np.bincount(index, weights=lengths, minlength=len(colors)).astype(np.int64)
    opaque = colors >= _OPAQUE
    return colors[opaque], counts[opaque]


def opaque_mask(image):
    return image[..., 3] > 0


def rgb_filled(image, fill=255):
    """RGB copy with transparent pixels set to `fill` (input for filters that need every pixel)."""
    rgb = image[..., :3].copy()
    rgb[image[..., 3] == 0] = fill
    return rgb


def with_rgb(image, rgb):
    """New RGBA image with the colours of `rgb` and the alpha of `image`."""
    return normalize(np.dstack([np.asarray(rgb, dtype=np.uint8), image[..., 3]]))


def composite(image, background=255):
    """RGB image with transparent pixels replaced by `background` (for formats without alpha)."""
    return rgb_filled(image, background)


@dataclass
class ImageDocument:
    image_matrix: np.ndarray           # (H, W, 4) uint8 RGBA, the current (edited) image
    original_image_matrix: np.ndarray  # state for "restore", set on load / keep changes
    pixel_per_mm: float
    pixel_per_mm_original: float
    center: Optional[list] = None          # hatch centre (x, y) in image pixels; None: the middle of the image
    center_shape: Optional[tuple] = None   # (H, W) of the image the centre was set for
    hatch_masks: list = field(default_factory=list)  # Clustering: core.hatch_masks dicts (never change the image)
    puzzle: Optional[dict] = None  # Puzzler: {"mode", "pieces", "seed"} - the cut lines span the whole image

    def __post_init__(self):
        # normalize() copies, so edits can never leak into the restore state
        self.image_matrix = normalize(self.image_matrix)
        self.original_image_matrix = normalize(self.original_image_matrix)

    def default_center(self):
        h, w = self.image_matrix.shape[:2]
        return [(w - 1) / 2, (h - 1) / 2]

    def hatch_center(self):
        """The hatch centre (x, y) in image pixels. Set for another pixel size of the image: scaled along when the
        image was only scaled (upscaling), else the middle of the image."""
        h, w = self.image_matrix.shape[:2]
        if self.center is None or self.center_shape is None:
            return self.default_center()
        h0, w0 = self.center_shape
        if (h0, w0) == (h, w):
            return [float(self.center[0]), float(self.center[1])]
        kx, ky = w / w0, h / h0
        if abs(kx - ky) <= 0.01 * kx:
            return [(self.center[0] + 0.5) * kx - 0.5, (self.center[1] + 0.5) * ky - 0.5]
        return self.default_center()

    def set_center(self, x, y):
        self.center = [float(x), float(y)]
        self.center_shape = tuple(self.image_matrix.shape[:2])
