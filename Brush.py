"""The round pen of the colour tools: which image pixels a stroke paints, exactly.

Qt's own round pen caps are no good without antialiasing (width 1 and 2 paint nothing / a dash, even widths come
out lopsided), and the pen draws on image pixels. So the pen tip is a pixel disc of the pen width, and a stroke is
the union of that disc stamped on every pixel along the mouse path (Bresenham lines between the mouse positions).
The stroke is a QRegion of whole pixels; its path is filled without a pen - on the canvas and when imprinted, so
what you see is what gets painted.
"""
from functools import lru_cache

import numpy as np
from PyQt6 import QtCore, QtGui


def disc(width):
    """(w, w) bool mask of the round pen tip: the pixels whose centres lie in the circle of the pen width.
    The radius is a quarter pixel smaller than half the width: no single pixels sticking out at the four sides,
    a width of 3 is a small plus, 5 a square without corners, ... (1 is one pixel, 2 a 2 x 2 square)."""
    w = max(int(width), 1)
    c = (w - 1) / 2
    r = w / 2 if w <= 2 else w / 2 - 0.25
    y, x = np.mgrid[0:w, 0:w]
    return (x - c) ** 2 + (y - c) ** 2 <= r * r + 1e-9


def offset(width):
    """The disc's top left pixel lies this many pixels left of / above the pixel under the pen."""
    return (max(int(width), 1) - 1) // 2


@lru_cache(maxsize=64)
def disc_region(width):
    """The pen tip as a QRegion (pixel (0, 0) = the disc's top left pixel), one rectangle per row."""
    region = QtGui.QRegion()
    for row, line in enumerate(disc(width)):
        cols = np.flatnonzero(line)
        region = region.united(QtGui.QRegion(int(cols[0]), row, int(cols[-1] - cols[0] + 1), 1))
    return region


def footprint_region(x, y, width):
    """Pixels the pen paints when put on image pixel (x, y)."""
    o = offset(width)
    return disc_region(max(int(width), 1)).translated(int(x) - o, int(y) - o)


def footprint_outline(x, y, width):
    """The outline of footprint_region as one path (for the pen outline at the mouse)."""
    path = QtGui.QPainterPath()
    path.addRegion(footprint_region(x, y, width))
    return path.simplified()


def line_pixels(a, b):
    """Pixels on the line from pixel a to pixel b, both included (Bresenham)."""
    x0, y0 = int(a[0]), int(a[1])
    x1, y1 = int(b[0]), int(b[1])
    dx, dy = abs(x1 - x0), -abs(y1 - y0)
    sx, sy = (1 if x0 < x1 else -1), (1 if y0 < y1 else -1)
    err = dx + dy
    points = [(x0, y0)]
    while (x0, y0) != (x1, y1):
        e2 = 2 * err
        if e2 >= dy:
            err += dy
            x0 += sx
        if e2 <= dx:
            err += dx
            y0 += sy
        points.append((x0, y0))
    return points


def mask_region(mask, x=0, y=0):
    """The True pixels of a bool mask as a QRegion; pixel (0, 0) of the mask lies at (x, y)."""
    if not mask.any():
        return QtGui.QRegion()
    h, w = mask.shape
    gray = np.where(mask, 0, 255).astype(np.uint8)  # black = set in a QBitmap
    data = gray.tobytes()
    image = QtGui.QImage(data, w, h, w, QtGui.QImage.Format.Format_Grayscale8)
    return QtGui.QRegion(QtGui.QBitmap.fromImage(image)).translated(x, y)


def region_mask(region, height, width):
    """The pixels of a QRegion inside an image as a bool mask (height, width)."""
    image = QtGui.QImage(width, height, QtGui.QImage.Format.Format_Grayscale8)
    image.fill(0)
    path = QtGui.QPainterPath()
    path.addRegion(region)
    painter = QtGui.QPainter(image)
    painter.fillPath(path, QtGui.QColor("white"))
    painter.end()
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bits, np.uint8).reshape(height, image.bytesPerLine())[:, :width] > 0


class Stroke:
    """A pen stroke in image pixels: starts with a dot under the pen, line_to draws on to the next pixel.
    allowed: optional bool mask (H, W) of the image pixels the pen may paint (draw modes)."""

    def __init__(self, width, start, allowed=None):
        self.width = max(int(width), 1)
        self.allowed = allowed
        self.region = QtGui.QRegion()
        self.last = (int(start[0]), int(start[1]))
        self._stamp(self.last)

    def _stamp(self, point):
        tip = footprint_region(point[0], point[1], self.width)
        if self.allowed is not None:
            h, w = self.allowed.shape
            box = tip.boundingRect().intersected(QtCore.QRect(0, 0, w, h))
            if box.isEmpty():
                return
            part = self.allowed[box.top():box.bottom() + 1, box.left():box.right() + 1]
            tip = tip.intersected(mask_region(part, box.left(), box.top()))
        self.region = self.region.united(tip)

    def line_to(self, point):
        point = (int(point[0]), int(point[1]))
        if point == self.last:
            return False
        for p in line_pixels(self.last, point)[1:]:
            self._stamp(p)
        self.last = point
        return True

    def path(self):
        """The painted pixels as a path, to be filled (no pen)."""
        path = QtGui.QPainterPath()
        path.addRegion(self.region)
        return path

    def pixels(self):
        """Set of the painted pixels (x, y)."""
        box = self.region.boundingRect()  # (PyQt6 gives no access to the region's rectangles)
        return {(x, y) for y in range(box.top(), box.bottom() + 1) for x in range(box.left(), box.right() + 1)
                if self.region.contains(QtCore.QPoint(x, y))}
