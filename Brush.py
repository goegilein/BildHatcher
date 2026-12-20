"""The round pen of the colour tools: which image pixels a stroke paints, exactly.

Qt's own round pen caps are no good without antialiasing (width 1 and 2 paint nothing / a dash, even widths come
out lopsided), and the pen draws on image pixels. So the pen tip is a pixel disc of the pen width, and a stroke is
the union of that disc stamped on every pixel along the mouse path (Bresenham lines between the mouse positions).
All colour overlays are kept as pixels in small tiles (PixelOverlay) - on the canvas and when imprinted, so what you
see is what gets painted. (Vector paths of whole pixels have thousands of corners: the canvas got slower with
every stroke.)
"""
from functools import lru_cache

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets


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


def segment_mask(points, width):
    """(x, y, mask): the pixels the pen tip covers along `points`; mask[0, 0] is image pixel (x, y)."""
    tip = disc(width)
    w, o = len(tip), offset(width)
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    x0, y0 = min(xs), min(ys)
    mask = np.zeros((max(ys) - y0 + w, max(xs) - x0 + w), bool)
    for x, y in points:
        mask[y - y0:y - y0 + w, x - x0:x - x0 + w] |= tip
    return x0 - o, y0 - o, mask


TILE = 128  # (measured with 150 strokes: 256 paints slower and takes more memory)


class _Tile(QtWidgets.QGraphicsRectItem):
    """TILE x TILE pixels of a PixelOverlay; pixels: array on the memory of the image, 0 = empty.
    (A rectangle item, because Qt asks for the size very often and then does not have to call Python for it.)"""

    def __init__(self, overlay, tx, ty):
        super().__init__(0, 0, TILE, TILE, overlay)
        self.setPen(QtGui.QPen(QtCore.Qt.PenStyle.NoPen))  # (a pen would enlarge the bounding rectangle)
        self.setPos(tx * TILE, ty * TILE)
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        # (one byte per pixel with a colour table would save memory, but Qt paints it several times slower)
        self.image = QtGui.QImage(TILE, TILE, QtGui.QImage.Format.Format_ARGB32_Premultiplied)
        self.image.fill(0)
        bits = self.image.bits()
        bits.setsize(self.image.sizeInBytes())
        self.used = QtCore.QRect()  # only this part is painted: empty pixels cost as much time as others
        self.pixels = np.frombuffer(bits, np.uint32).reshape(TILE, TILE)

    def paint(self, painter, option, widget=None):
        painter.drawImage(self.used, self.image, self.used)


class PixelOverlay(QtWidgets.QGraphicsItem):
    """A colour overlay (brush stroke, fill, ...) in image pixels, each opaque or empty. It consists of tiles, only
    where it has pixels, that are changed in place: drawing costs the same on every image size and with any number
    of overlays, and empty areas are never painted.

    The pixel values are 0xAARRGGBB, 0 = empty.
    erases: the overlay makes the image transparent when imprinted (its own colours are a checkerboard)."""

    def __init__(self, parent, erases=False):
        super().__init__(parent)
        self.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemHasNoContents)  # only its tiles are painted
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        self.setZValue(10)  # above the image
        self.erases = erases
        self.tiles = {}

    def boundingRect(self):
        return QtCore.QRectF()

    def paint(self, painter, option, widget=None):
        pass

    @staticmethod
    def _parts(x, y, w, h):
        """The tiles of a rectangle: (tile key, slices in the tile, slices in the rectangle)."""
        for ty in range(y // TILE, (y + h - 1) // TILE + 1):
            for tx in range(x // TILE, (x + w - 1) // TILE + 1):
                left, top = max(x, tx * TILE), max(y, ty * TILE)
                right, bottom = min(x + w, (tx + 1) * TILE), min(y + h, (ty + 1) * TILE)
                yield ((tx, ty), np.s_[top - ty * TILE:bottom - ty * TILE, left - tx * TILE:right - tx * TILE],
                       np.s_[top - y:bottom - y, left - x:right - x])

    def paint_pixels(self, x, y, mask, values):
        """Set the pixels of a bool mask (its first pixel at image pixel (x, y)) to values (number or array)."""
        for key, part, source in self._parts(x, y, mask.shape[1], mask.shape[0]):
            if not mask[source].any():
                continue
            tile = self.tiles.get(key)
            if tile is None:
                tile = self.tiles[key] = _Tile(self, *key)
            np.copyto(tile.pixels[part], values[source] if np.ndim(values) else values, where=mask[source])
            rows, cols = np.flatnonzero(mask[source].any(axis=1)), np.flatnonzero(mask[source].any(axis=0))
            tile.used |= QtCore.QRect(part[1].start + int(cols[0]), part[0].start + int(rows[0]),
                                      int(cols[-1] - cols[0]) + 1, int(rows[-1] - rows[0]) + 1)
            self._update(tile, part)

    @staticmethod
    def _update(tile, part):
        rows, cols = part
        tile.update(QtCore.QRectF(cols.start, rows.start, cols.stop - cols.start, rows.stop - rows.start))

    def clear_pixels(self, x, y, mask):
        """Remove the pixels of a bool mask. Returns them for put_back: [(tile key, flat indices, values)]."""
        removed = []
        for key, part, source in self._parts(x, y, mask.shape[1], mask.shape[0]):
            tile = self.tiles.get(key)
            if tile is None:
                continue
            rows, cols = np.nonzero(mask[source] & (tile.pixels[part] != 0))
            if len(rows):
                index = ((rows + part[0].start) * TILE + cols + part[1].start).astype(np.uint16)  # (TILE ** 2 <= 2 ** 16)
                flat = tile.pixels.reshape(-1)
                removed.append((key, index, flat[index]))
                flat[index] = 0
                self._update(tile, part)
        return removed

    def put_back(self, removed):
        """Undo clear_pixels."""
        for key, index, values in removed:
            self._set(key, index, values)

    def remove_again(self, removed):
        for key, index, _ in removed:
            self._set(key, index, 0)

    def _set(self, key, index, values):
        tile = self.tiles[key]
        tile.pixels.reshape(-1)[index] = values
        rows, cols = index // TILE, index % TILE  # repaint only what changed
        self._update(tile, np.s_[int(rows.min()):int(rows.max()) + 1, int(cols.min()):int(cols.max()) + 1])

    def is_empty(self):
        return not any(tile.pixels.any() for tile in self.tiles.values())

    def read(self, x, y, colors, present):
        """Lay the overlay over colors (uint32 0xAARRGGBB (h, w), its first pixel at image pixel (x, y)) and mark its
        pixels in present. Where it makes the image transparent the colour becomes 0."""
        for key, part, target in self._parts(x, y, colors.shape[1], colors.shape[0]):
            tile = self.tiles.get(key)
            if tile is not None:
                pixels = tile.pixels[part]
                painted = pixels != 0
                np.copyto(colors[target], 0 if self.erases else pixels, where=painted)
                present[target] |= painted

    def paint_to_painter(self, painter):
        for tile in self.tiles.values():
            painter.drawImage(tile.pos(), tile.image)
