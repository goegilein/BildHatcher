"""Hatch masks (Clustering section): shapes on an image that divide one of its colours into clusters for Smart
Hatching. They never change the image. Pure numpy / cv2, no Qt.

A hatch mask is a dict, stored with its image (ImageDocument.hatch_masks):
    color   (r, g, b)  the image colour it divides
    shape   "rectangle" | "ellipse" | "polygon"
    points  [(x, y), ...] image pixels: rectangle / ellipse two corners (inclusive pixel bounds, before turning),
            polygon its corners
    rotation  rectangle / ellipse: degrees, clockwise on the screen, about their middle (polygons are turned by
            moving their corners)
    name    optional name (list entry, renamed by the user)

For editing, rectangles and ellipses are also given as a box (cx, cy, w, h, rotation) in image coordinates with
pixel edges (pixel i covers [i, i + 1]): see box / from_box.
"""
import math

import cv2
import numpy as np

from core import image_doc

SHAPES = ("rectangle", "ellipse", "polygon")


def make(color, shape, points, name=None, rotation=0.0):
    if shape not in SHAPES:
        raise ValueError(f"unknown hatch mask shape {shape!r}")
    points = [(int(round(x)), int(round(y))) for x, y in points]
    if shape != "polygon":
        (x0, y0), (x1, y1) = points[0], points[-1]
        points = [(min(x0, x1), min(y0, y1)), (max(x0, x1), max(y0, y1))]
    rotation = 0.0 if shape == "polygon" else float(rotation) % 360
    return {"color": tuple(int(v) for v in color[:3]), "shape": shape, "points": points, "name": name,
            "rotation": rotation}


def box(mask):
    """Rectangle / ellipse as (cx, cy, w, h, rotation): middle and size in pixel-edge coordinates."""
    (x0, y0), (x1, y1) = mask["points"][0], mask["points"][-1]
    return (x0 + x1 + 1) / 2, (y0 + y1 + 1) / 2, x1 - x0 + 1, y1 - y0 + 1, mask.get("rotation", 0.0)


def from_box(mask, cx, cy, w, h, rotation):
    """A copy of the rectangle / ellipse `mask` with the box (cx, cy, w, h, rotation) - whole pixels."""
    w, h = max(1, int(round(w))), max(1, int(round(h)))
    x0, y0 = int(round(cx - w / 2)), int(round(cy - h / 2))
    return make(mask["color"], mask["shape"], [(x0, y0), (x0 + w - 1, y0 + h - 1)], mask.get("name"), rotation)


def moved(mask, dx, dy):
    """A copy moved by whole pixels."""
    return make(mask["color"], mask["shape"], [(x + dx, y + dy) for x, y in mask["points"]], mask.get("name"),
                mask.get("rotation", 0.0))


def polygon_center(mask):
    pts = np.asarray(mask["points"], dtype=float)
    return (pts.min(axis=0) + pts.max(axis=0)) / 2


def turned(mask, degrees):
    """A copy turned clockwise (on the screen) by `degrees` about its middle."""
    if mask["shape"] != "polygon":
        return make(mask["color"], mask["shape"], mask["points"], mask.get("name"),
                    mask.get("rotation", 0.0) + degrees)
    cx, cy = polygon_center(mask)
    a = math.radians(degrees)
    ca, sa = math.cos(a), math.sin(a)
    points = [(cx + (x - cx) * ca - (y - cy) * sa, cy + (x - cx) * sa + (y - cy) * ca) for x, y in mask["points"]]
    return make(mask["color"], "polygon", points, mask.get("name"))


def rasterize(mask, shape):
    """bool (H, W) array of the pixels inside the hatch mask (image orientation, row 0 = top)."""
    h, w = shape[:2]
    out = np.zeros((h, w), dtype=np.uint8)
    pts = np.asarray(mask["points"], dtype=np.int64)
    if mask["shape"] == "polygon":
        if len(pts) >= 3:
            cv2.fillPoly(out, [pts.astype(np.int32)], 1)
        return out.astype(bool)
    # pixels whose centres lie in the (turned) shape; unturned exactly as the colour masks (Masks._fill_mask_shape)
    cx, cy, bw, bh, rotation = box(mask)
    a = math.radians(rotation)
    ca, sa = math.cos(a), math.sin(a)
    reach = math.hypot(bw, bh) / 2 + 1
    xs = slice(max(0, int(math.floor(cx - reach))), max(0, min(w, int(math.ceil(cx + reach)))))
    ys = slice(max(0, int(math.floor(cy - reach))), max(0, min(h, int(math.ceil(cy + reach)))))
    y, x = np.ogrid[ys, xs]
    dx, dy = x + 0.5 - cx, y + 0.5 - cy
    u, v = dx * ca + dy * sa, -dx * sa + dy * ca  # in the shape's own (unturned) axes
    eps = 1e-9
    if mask["shape"] == "rectangle":
        inside = (np.abs(u) <= (bw - 1) / 2 + 0.5 - eps) & (np.abs(v) <= (bh - 1) / 2 + 0.5 - eps)
    else:  # ellipse in the rectangle
        rx, ry = (bw - 1) / 2.0, (bh - 1) / 2.0
        if rx <= 0 or ry <= 0:
            return out.astype(bool)
        inside = (u / rx) ** 2 + (v / ry) ** 2 <= 1.0 + eps
    out[ys, xs][inside] = 1
    return out.astype(bool)


def map_points(masks, point_map, mirror=False):
    """Copies of the masks with every point moved by point_map(x, y) -> (x, y) (rotate / mirror / crop the image);
    rectangles and ellipses stay given by their two corners, mirror: their turn changes its sense."""
    out = []
    for mask in masks:
        points = [point_map(x, y) for x, y in mask["points"]]
        rotation = mask.get("rotation", 0.0)
        out.append(make(mask["color"], mask["shape"], points, mask.get("name"), -rotation if mirror else rotation))
    return out


def image_colors(image, color_counts=None):
    """The opaque colours (r, g, b) of an RGBA image, most frequent first. color_counts: image_doc.color_counts of
    the image if known."""
    if image is None:
        return []
    colors, counts = color_counts or image_doc.color_counts(image)
    keys = ((colors & 255) << 16) | (colors & 0xFF00) | ((colors >> 16) & 255)  # r, g, b from the highest byte on
    order = np.lexsort((keys, -counts))  # equally frequent ones by r, g, b
    return [(int(k >> 16), int((k >> 8) & 255), int(k & 255)) for k in keys[order]]


def color_pixels(image, color):
    """bool (H, W): the opaque pixels of `color`."""
    r, g, b = (int(v) for v in color[:3])
    return image_doc.packed(image) == np.uint32(0xFF000000 | b << 16 | g << 8 | r)


def cluster_ids(image, color, masks):
    """Cluster id per pixel of `color` (-1 elsewhere) as Smart Hatching will hatch it: the connected areas of the
    colour, cut by the hatch masks of that colour (image orientation)."""
    from core import smart_hatch
    pixels = color_pixels(image, color)
    rasters = [rasterize(m, pixels.shape) for m in masks if tuple(m["color"]) == tuple(color[:3])]
    if not rasters:
        ids = cv2.connectedComponents(pixels.astype(np.uint8), connectivity=8)[1]
        ids -= 1
        return ids
    labels = np.where(pixels, np.int32(0), np.int32(-1))
    labels, targets = smart_hatch.split_sections(labels, 0, rasters)
    return smart_hatch.cluster_map(labels, targets)
