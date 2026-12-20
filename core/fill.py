"""Flood fill on RGBA images (P6.3). Pure numpy/OpenCV, no Qt."""
import cv2
import numpy as np

from core.image_doc import equal_pixels

MODES = ("Regular", "Include Diagonals", "Similar Color", "Diagonals + Similar", "To Contours", "To Color", "Fill Lines")


def fill_region(image, seed, mode="Regular", tolerance=0, fill_color=None, limit_color=None, region=None, contour_mask=None):
    """Pixels reached by a flood fill from seed=(x, y). Returns a bool mask (H, W).

    Regular / Include Diagonals       same RGBA as the seed pixel (4- / 8-connected)
    Similar Color / Diagonals + Similar  RGBA distance to the seed colour <= tolerance
    To Contours                       everything up to the contour pixels (contour_mask)
    To Color                          everything up to pixels of limit_color
    Fill Lines                        seed colour, but only where fill_color lies within `tolerance` pixels
    region: optional bool mask the fill must stay inside (active mask / background of all masks).
    """
    x, y = seed
    image = np.asarray(image)
    target = image[y, x]
    if mode in ("Regular", "Include Diagonals"):
        allowed = equal_pixels(image, target)
    elif mode in ("Similar Color", "Diagonals + Similar"):
        allowed = np.empty(image.shape[:2], dtype=bool)
        for row in range(0, len(image), 256):  # in parts: large images would need many times their size in memory
            diff = image[row:row + 256].astype(np.int32) - target
            allowed[row:row + 256] = np.einsum("ijk,ijk->ij", diff, diff) <= tolerance * tolerance
    elif mode == "To Contours":
        if contour_mask is None or not contour_mask.any():
            return np.zeros(image.shape[:2], dtype=bool)  # no contours: nothing to fill up to
        allowed = ~contour_mask
    elif mode == "To Color":
        allowed = ~equal_pixels(image, limit_color)
    elif mode == "Fill Lines":
        size = 2 * int(tolerance) + 1
        near_fill = cv2.dilate(equal_pixels(image, fill_color).astype(np.uint8), np.ones((size, size), np.uint8))
        allowed = equal_pixels(image, target) & near_fill.astype(bool)
    else:
        raise ValueError(f"Unknown fill mode {mode!r}")
    if region is not None:
        allowed &= region.astype(bool)  # B32: also for the colour-independent modes
    allowed = allowed.astype(np.uint8)
    allowed[y, x] = 1  # the clicked pixel is always filled
    connectivity = 8 if mode in ("Include Diagonals", "Diagonals + Similar") else 4
    cv2.floodFill(allowed, None, (int(x), int(y)), 2, flags=connectivity)
    return allowed == 2
