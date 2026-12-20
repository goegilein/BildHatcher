"""Autosort: move the colour clusters of an image together so they need as little room as possible. Pure numpy / cv2.

A cluster is a connected area of one colour (8-connected, as in Smart Hatching). The clusters are packed into a strip
of limited height, as short as possible: one after the other each goes to the free place that keeps the strip
shortest - also between and inside the others (real outlines, not boxes). Several orders are tried, the shortest strip
wins. Clusters are only moved: no turning, no resampling, every pixel keeps its colour.

The search runs on a coarser grid on large images (a cell counts as covered when one of its pixels is, so the distance
is always kept); afterwards the clusters are pushed together pixel by pixel.
"""
from dataclasses import dataclass

import cv2
import numpy as np

from core import image_doc

WARN_COLORS, MAX_COLORS = 5, 10          # more colours: ask / refuse
WARN_PIXELS, MIN_PIXELS = 20, 10         # smaller clusters: ask / refuse
GRID_CELLS = 250_000                     # size of the search grid (cells the boxes of all clusters cover)
RANDOM_ORDERS = 60                       # orders tried in addition to the sorted ones
MAX_PLACEMENTS = 3000                    # placements after which no further order is begun (many clusters)
BORDER = 1                               # transparent pixels around the result (contours need them)


class TooHigh(ValueError):
    """A cluster is higher than the allowed height. needed: the height of the highest cluster in pixels."""

    def __init__(self, needed):
        super().__init__(f"a cluster is {needed} px high")
        self.needed = needed


class TooSmall(ValueError):
    """The image has clusters below MIN_PIXELS: how many, size and place of the smallest one."""

    def __init__(self, count, size, x, y):
        super().__init__(f"{count} clusters are too small")
        self.count, self.size, self.x, self.y = count, size, x, y


@dataclass
class Cluster:
    color: int           # packed pixel (image_doc.packed)
    mask: np.ndarray     # bool, its box
    x: int               # where it lies in the image
    y: int
    size: int            # pixels


def find_clusters(image):
    """All clusters of a normalized RGBA image. Raises TooSmall."""
    clusters, small = [], []
    for color in image_doc.color_counts(image)[0]:
        pixels = (image_doc.packed(image) == color).astype(np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(pixels, connectivity=8)
        sizes = stats[1:, cv2.CC_STAT_AREA]
        if sizes.min() < MIN_PIXELS:
            smallest = int(sizes.argmin())
            small.append((int(sizes[smallest]), int((sizes < MIN_PIXELS).sum()), *map(int, stats[smallest + 1, :2])))
        if small:  # (badly prepared images have too many to collect them)
            continue
        for label in range(1, count):
            x, y, w, h, size = (int(v) for v in stats[label])
            clusters.append(Cluster(int(color), labels[y:y + h, x:x + w] == label, x, y, size))
    if small:
        size, _, x, y = min(small)
        raise TooSmall(sum(s[1] for s in small), size, x, y)
    return clusters


def spacing_kernel(spacing):
    """uint8 disc: the offsets of two pixels whose edges are closer than `spacing` pixels. Clusters never touch, also
    with spacing 0 (two of one colour would become one)."""
    spacing = max(float(spacing), 1e-3)
    reach = int(np.ceil(spacing))
    gap = np.maximum(np.abs(np.arange(-reach, reach + 1)) - 1, 0)
    return (np.hypot(gap[:, None], gap[None, :]) < spacing - 1e-9).astype(np.uint8)


def _grown(mask, kernel):
    """uint8 mask with all pixels the kernel forbids around it (larger by the kernel's reach on every side)."""
    reach = kernel.shape[0] // 2
    padded = np.pad(mask.astype(np.uint8), reach)
    return cv2.dilate(padded, kernel, borderType=cv2.BORDER_CONSTANT, borderValue=0)


def _coarse(mask, cell):
    """uint8: the cells of cell x cell pixels with at least one pixel of the mask."""
    if cell == 1:
        return mask.astype(np.uint8)
    h, w = mask.shape
    padded = np.pad(mask, ((0, -h % cell), (0, -w % cell)))
    return padded.reshape(padded.shape[0] // cell, cell, -1, cell).any(axis=(1, 3)).astype(np.uint8)


def _paste(target, part, x, y):
    """target |= part at (x, y), cut at the edges of target."""
    h, w = part.shape
    y0, x0 = max(y, 0), max(x, 0)
    y1, x1 = min(y + h, target.shape[0]), min(x + w, target.shape[1])
    target[y0:y1, x0:x1] |= part[y0 - y:y1 - y, x0 - x:x1 - x]


class _Packer:
    def __init__(self, clusters, height, spacing, cell):
        self.cell = cell
        self.heights = [c.mask.shape[0] for c in clusters]
        self.height = height
        self.rows = -(-height // cell)
        self.parts = [_coarse(c.mask, cell) for c in clusters]
        kernel = spacing_kernel(spacing / cell)
        self.reach = kernel.shape[0] // 2
        self.grown = [_grown(p, kernel) for p in self.parts]

    def _place(self, blocked, used, i):
        """The free place (x, y) that keeps the strip shortest, then the leftmost and the topmost one."""
        part = self.parts[i]
        h, w = part.shape
        area = blocked[:, :used + self.reach + w]  # right of everything there is always room
        hits = cv2.matchTemplate(area, part, cv2.TM_CCORR) if part.any() else None
        free = hits[:(self.height - self.heights[i]) // self.cell + 1] < 0.5
        while True:
            first = np.flatnonzero(free.any(axis=0))  # leftmost: also the shortest strip
            x = int(first[0])
            for y in np.flatnonzero(free[:, x]):
                # (the sums of matchTemplate are not exact)
                if not (blocked[y:y + h, x:x + w] & part).any():
                    return x, int(y)
            free[:, x] = False

    def pack(self, order, limit=None, step=None):
        """Place the clusters in this order. Returns (width in cells, {index: (x, y)}), None if the strip gets longer
        than `limit` or `step` (called before every cluster) returns False."""
        width = sum(p.shape[1] + self.reach for p in self.parts) + self.reach
        blocked = np.zeros((self.rows, width + max(p.shape[1] for p in self.parts)), np.uint8)
        used, places = 0, {}
        for i in order:
            if step is not None and not step():
                return None
            x, y = self._place(blocked, used, i)
            used = max(used, x + self.parts[i].shape[1])
            if limit is not None and used >= limit:
                return None
            places[i] = (x, y)
            _paste(blocked, self.grown[i], x - self.reach, y - self.reach)
        return used, places


def _push_together(clusters, places, spacing, cell):
    """Move every cluster left and up as far as it goes, pixel by pixel (the grid leaves gaps)."""
    kernel = spacing_kernel(spacing)
    reach = kernel.shape[0] // 2
    grown = [_grown(c.mask, kernel).astype(bool) for c in clusters]
    height = max(y + c.mask.shape[0] for c, (x, y) in zip(clusters, places)) + 2 * reach
    width = max(x + c.mask.shape[1] for c, (x, y) in zip(clusters, places)) + 2 * reach
    taken = np.zeros((height, width), bool)  # shifted by `reach`, so grown masks always lie inside

    def put(i, value):
        x, y = places[i]
        h, w = clusters[i].mask.shape
        taken[y + reach:y + reach + h, x + reach:x + reach + w][clusters[i].mask] = value

    for i in range(len(clusters)):
        put(i, True)
    for _ in range(3):
        moved = False
        for i in sorted(range(len(clusters)), key=lambda i: places[i]):
            put(i, False)
            gh, gw = grown[i].shape
            for dx, dy in ((1, 0), (0, 1)):
                step = 2 * cell
                while step:
                    x, y = places[i][0] - dx * step, places[i][1] - dy * step
                    if x >= 0 and y >= 0 and not (taken[y:y + gh, x:x + gw] & grown[i]).any():
                        places[i] = (x, y)
                        moved = True
                    else:
                        step //= 2
            put(i, True)
        if not moved:
            break
    return places


def arrange(clusters, height, spacing, progress=None):
    """Places [(x, y)] of the clusters in a strip of at most `height` pixels, every two clusters at least `spacing`
    pixels apart. progress(done, total) -> False cancels (returns None). Raises TooHigh."""
    highest = max(c.mask.shape[0] for c in clusters)
    if highest > height:
        raise TooHigh(highest)
    boxes = sum((c.mask.shape[0] + spacing) * (c.mask.shape[1] + spacing) for c in clusters)
    cell = max(1, int(np.ceil(np.sqrt(boxes / GRID_CELLS))))
    packer = _Packer(clusters, height, spacing, cell)

    count = len(clusters)
    sorted_by = [lambda c: c.mask.size, lambda c: c.mask.shape[0], lambda c: c.mask.shape[1], lambda c: c.size]
    orders = [sorted(range(count), key=lambda i: -key(clusters[i])) for key in sorted_by]
    rng = np.random.default_rng(1)  # the same image is always sorted alike
    orders = orders[:max(1, min(len(orders), MAX_PLACEMENTS // count))]
    tries = min(len(orders) + RANDOM_ORDERS, max(len(orders), MAX_PLACEMENTS // count))
    done, cancelled = 0, False

    def step():
        nonlocal done, cancelled
        done += 1
        cancelled = progress is not None and progress(min(done, tries * count), tries * count) is False
        return not cancelled

    best = None
    for n in range(tries):
        if n < len(orders):
            order = orders[n]
        else:  # the best order so far with some clusters exchanged
            order = list(best[2])
            for a, b in rng.integers(0, count, (max(1, count // 8), 2)):
                order[a], order[b] = order[b], order[a]
        result = packer.pack(order, limit=best[0] if best else None, step=step)
        if cancelled:
            return None
        done = (n + 1) * count  # (an order that got too long ends early)
        if result is not None:
            best = (*result, order)
    places = [(best[1][i][0] * cell, best[1][i][1] * cell) for i in range(count)]
    return _push_together(clusters, places, spacing, cell)


def compose(clusters, places, min_shape):
    """Normalized RGBA image with the clusters at their places, at least min_shape (H, W) large."""
    height = max(y + c.mask.shape[0] for c, (x, y) in zip(clusters, places)) + 2 * BORDER
    width = max(x + c.mask.shape[1] for c, (x, y) in zip(clusters, places)) + 2 * BORDER
    image = np.zeros((max(height, min_shape[0]), max(width, min_shape[1]), 4), np.uint8)
    pixels = image_doc.packed(image)
    for cluster, (x, y) in zip(clusters, places):
        h, w = cluster.mask.shape
        pixels[y + BORDER:y + BORDER + h, x + BORDER:x + BORDER + w][cluster.mask] = cluster.color
    return image
