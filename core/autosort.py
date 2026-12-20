"""Autosort: move the colour clusters of an image together so they need as little room as possible. Pure numpy / cv2.

A cluster is a connected area of one colour (8-connected, as in Smart Hatching). The clusters are packed into a strip
of limited height, as short as possible: one after the other each goes to the free place and into the direction that
keep the strip shortest - also between and inside the others (real outlines, not boxes). First the clusters are placed
in a few sorted orders with all directions, then the best result is improved by small changes.

Turning by 90 degree steps keeps every pixel; any other angle draws the outline anew on the pixel grid (it may differ
by about half a pixel). Every cluster stays one area of its colour.

The search runs on a coarse grid (a cell counts as covered when one of its pixels is, so the distance is always kept);
the best result is repeated on a fine grid, at last the clusters are pushed together pixel by pixel.
"""
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import cv2
import numpy as np

from core import image_doc

WARN_COLORS, MAX_COLORS = 5, 10          # more colours: ask / refuse
WARN_PIXELS, MIN_PIXELS = 20, 10         # smaller clusters: ask / refuse
GRID_CELLS = 60_000                      # size of the search grid (cells the boxes of all clusters cover) ...
CELLS_PER_CLUSTER = 150                  # ... at least, with many clusters
FINE_CELLS = 1_000_000                   # the same for the last pass
ANGLE_STEP = 15                          # directions tried (degrees), in addition to those of the straight edges
FREE_TURN_PIXELS = 200                   # smaller clusters are only turned by 90 degrees (their shape would suffer)
EFFORT = 1_500_000_000                   # cells looked at before the search ends (a few seconds)
PLACE_EFFORT = 100_000                   # what one try to place a cluster costs in addition, in cells
BATCH = 8                                # changes of the best result tried at the same time
BORDER = 1                               # transparent pixels around the result (contours need them)


class TooHigh(ValueError):
    """A cluster does not fit into the height in any direction. needed: the height in pixels that is enough."""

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
    x: int               # where its box lies in the image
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


def turned(mask, angle, keep_area=True):
    """The mask turned clockwise by `angle` degrees (its box). None if it would fall apart - or, with keep_area,
    change its size noticeably (thin lines)."""
    if angle % 90 == 0:
        return np.rot90(mask, -int(angle // 90) % 4)
    h, w = mask.shape
    a = np.deg2rad(angle)
    ca, sa = np.cos(a), np.sin(a)
    out_w, out_h = (int(np.ceil(abs(p * ca) + abs(q * sa))) + 4 for p, q in ((w, h), (h, w)))
    # pixel centres are whole numbers: the middle of the mask goes to the middle of the result
    cx, cy, ox, oy = (w - 1) / 2, (h - 1) / 2, (out_w - 1) / 2, (out_h - 1) / 2
    matrix = np.array([[ca, -sa, ox - ca * cx + sa * cy], [sa, ca, oy - sa * cx - ca * cy]])
    cover = cv2.warpAffine(np.ascontiguousarray(mask, np.uint8) * 255, matrix, (out_w, out_h), flags=cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    for level in (127,) if keep_area else (127, 90, 50, 20):
        result = cover > level
        if cv2.connectedComponents(result.astype(np.uint8), connectivity=8)[0] != 2:
            continue
        if keep_area and abs(np.count_nonzero(result) / np.count_nonzero(mask) - 1) > 0.03:
            return None
        x0, y0, x1, y1 = image_doc.content_box(result)
        return result[y0:y1, x0:x1]
    return None


def _edge_angles(mask):
    """(angle that makes the mask as flat as possible, angle that lays its longest straight edge flat)."""
    h, w = mask.shape
    first, last = mask.argmax(axis=1), w - 1 - mask[:, ::-1].argmax(axis=1)
    rows = np.flatnonzero(mask.any(axis=1))
    points = np.concatenate([np.stack([x[rows] + dx, rows + dy], axis=1)
                             for x, dx in ((first, 0), (last, 1)) for dy in (0, 1)]).astype(np.int32)
    hull = cv2.convexHull(points)[:, 0].astype(float)
    edges = np.roll(hull, -1, axis=0) - hull
    lengths = np.hypot(*edges.T)
    normals = np.stack([-edges[:, 1], edges[:, 0]], axis=1) / lengths[:, None]
    across = hull @ normals.T
    angles = -np.rad2deg(np.arctan2(edges[:, 1], edges[:, 0]))
    return float(angles[np.argmin(np.ptp(across, axis=0))] % 360), float(angles[np.argmax(lengths)] % 360)


def _lowest(cluster):
    """(angle, height) of the cluster lying as flat as possible."""
    flat = _edge_angles(cluster.mask)[0]
    found = [(m.shape[0], a) for a in (0, 90, flat) if (m := turned(cluster.mask, a, keep_area=False)) is not None]
    height, angle = min(found)
    return angle, height


def check_height(clusters, height):
    """Raises TooHigh if a cluster does not fit into `height` pixels in any direction."""
    needed = [_lowest(c)[1] for c in clusters if min(c.mask.shape) > height]  # (also turned by 90 degrees too high)
    needed = [h for h in needed if h > height]
    if needed:
        raise TooHigh(max(needed))


def _angles(cluster, count):
    """Up to `count` directions to try, the most promising ones first."""
    if count < 4 or cluster.size < FREE_TURN_PIXELS:
        return [0, 90, 180, 270][:count]
    flat, edge = _edge_angles(cluster.mask)
    angles = [0, 90, 180, 270] + [(a + turn) % 360 for turn in (0, 90, 180, 270) for a in (flat, edge)]
    angles += sorted(range(0, 360, ANGLE_STEP), key=lambda a: (a % 45 > 0, a))
    kept = []
    for angle in angles:  # no two nearly alike
        if all(min((angle - k) % 360, (k - angle) % 360) > 1 for k in kept):
            kept.append(angle)
    return kept[:count]


@dataclass
class _Part:
    """A cluster in one direction on the search grid."""
    angle: float
    height: int          # pixels
    cells: np.ndarray    # uint8
    grown: np.ndarray    # uint8, with the distance to the others


class _Packer:
    def __init__(self, clusters, height, spacing, cell, angles, pool):
        """angles: the directions to try for every cluster."""
        self.height, self.cell, self.pool = height, cell, pool
        self.rows = -(-height // cell)
        self.sizes = np.array([c.size for c in clusters], float)
        kernel = spacing_kernel(spacing / cell)
        self.reach = kernel.shape[0] // 2

        def part(cluster, angle, keep_area=True):
            mask = turned(cluster.mask, angle, keep_area)
            if mask is None or mask.shape[0] > height:
                return None
            cells = np.ascontiguousarray(_coarse(mask, cell))
            return _Part(angle, mask.shape[0], cells, _grown(cells, kernel))

        def parts(cluster, angles):
            found = [p for a in angles if (p := part(cluster, a)) is not None]
            return found or [part(cluster, _lowest(cluster)[0], keep_area=False)]  # fits only lying flat
        self.parts = list(pool.map(parts, clusters, angles))

    def _place(self, blocked, used, part, limit):
        """The leftmost (then topmost) free place of the part: (right end, x, y). None: the strip gets too long."""
        h, w = part.cells.shape
        area = blocked[:, :min(used + self.reach + w, limit)]  # right of everything there is always room
        if area.shape[1] < w:
            return None
        hits = cv2.matchTemplate(area, part.cells, cv2.TM_CCORR)
        free = hits[:(self.height - part.height) // self.cell + 1] < 0.5
        for x in np.flatnonzero(free.any(axis=0)):
            for y in np.flatnonzero(free[:, x]):
                # (the sums of matchTemplate are not exact)
                if not (blocked[y:y + h, x:x + w] & part.cells).any():
                    return int(x) + w, int(x), int(y)
        return None

    def pack(self, order, choices, limit=None, step=None, parallel=False):
        """Place the clusters in this order, each in the best of its directions choices[i] (indices into parts[i]).
        Returns ((width in cells, how far right the pixels lie), {index: (direction, x, y)}), the first one None if the
        strip gets longer than `limit` or `step(effort)` (called before every cluster) returns False; and the effort
        (cells looked at)."""
        widest = [max(self.parts[i][k].cells.shape[1] for k in choices[i]) for i in order]
        length = sum(widest) + self.reach * (len(widest) + 2)
        limit = length if limit is None else min(limit, length)
        blocked = np.zeros((self.rows, length), np.uint8)
        used, places, weight, effort = 0, {}, 0.0, 0
        run = self.pool.map if parallel else map
        for i in order:
            if step is not None and not step(effort):
                return None, effort
            options = [self.parts[i][k] for k in choices[i]]
            effort += self.rows * (used + self.reach + self.rows // 2) * len(options) + PLACE_EFFORT * len(options)
            found = [(place, n) for n, place in enumerate(run(lambda p: self._place(blocked, used, p, limit), options))
                     if place is not None]
            if not found:
                return None, effort
            (right, x, y), n = min(found)
            used = max(used, right)
            places[i] = (choices[i][n], x, y)
            weight += self.sizes[i] * (x + right)
            _paste(blocked, options[n].grown, x - self.reach, y - self.reach)
        return ((used, weight), places), effort


def _push_together(masks, places, spacing, cell):
    """Move every mask left and up as far as it goes, pixel by pixel (the grid leaves gaps)."""
    kernel = spacing_kernel(spacing)
    reach = kernel.shape[0] // 2
    grown = [_grown(m, kernel).astype(bool) for m in masks]
    height = max(y + m.shape[0] for m, (x, y) in zip(masks, places)) + 2 * reach
    width = max(x + m.shape[1] for m, (x, y) in zip(masks, places)) + 2 * reach
    taken = np.zeros((height, width), bool)  # shifted by `reach`, so grown masks always lie inside

    def put(i, value):
        x, y = places[i]
        h, w = masks[i].shape
        taken[y + reach:y + reach + h, x + reach:x + reach + w][masks[i]] = value

    for i in range(len(masks)):
        put(i, True)
    for _ in range(3):
        moved = False
        for i in sorted(range(len(masks)), key=lambda i: places[i]):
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
    """The clusters [Cluster] turned and moved into a strip of at most `height` pixels (with a transparent border if
    they fit that way), every two of them at least `spacing` pixels apart. progress(done, total) -> False cancels
    (returns None). Raises TooHigh."""
    check_height(clusters, height)
    try:
        check_height(clusters, height - 2 * BORDER)
        height -= 2 * BORDER
    except TooHigh:
        pass  # every pixel of the height is needed
    boxes = sum((c.mask.shape[0] + spacing) * (c.mask.shape[1] + spacing) for c in clusters)
    cell_for = lambda cells: max(1, int(np.ceil(np.sqrt(boxes / cells))))
    cells = min(max(GRID_CELLS, CELLS_PER_CLUSTER * len(clusters)), FINE_CELLS)
    cell, fine = cell_for(cells), cell_for(FINE_CELLS)
    # with very many clusters fewer directions, so that one round does not take too long
    directions = int(np.clip(EFFORT / 4 / (len(clusters) * cells / 2), 1, 32))

    with ThreadPoolExecutor(min(8, os.cpu_count() or 1)) as pool:
        packer = _Packer(clusters, height, spacing, cell, [_angles(c, directions) for c in clusters], pool)
        found = _search(packer, clusters, progress)
        if found is None:
            return None
        best, order = found
        angles = [packer.parts[i][best[i][0]].angle for i in range(len(clusters))]
        masks = list(pool.map(_final_mask, clusters, angles))
        results = [[(best[i][1] * cell, best[i][2] * cell) for i in range(len(clusters))]]
        while cell > fine:
            cell = max(fine, cell // 2)
            finer = _Packer(clusters, height, spacing, cell, [[a] for a in angles], pool)
            result, _ = finer.pack(order, [[0]] * len(clusters), step=lambda _: progress is None
                                   or progress(EFFORT, EFFORT) is not False)
            if result is None:
                return None
            results.append([(x * cell, y * cell) for _, x, y in (result[1][i] for i in range(len(clusters)))])
        width = lambda places: max(x + m.shape[1] for m, (x, y) in zip(masks, places))
        pushed = pool.map(lambda places: _push_together(masks, places, spacing, 4), results)
        places = min(pushed, key=width)
    return [Cluster(c.color, m, x, y, int(np.count_nonzero(m))) for c, m, (x, y) in zip(clusters, masks, places)]


def _final_mask(cluster, angle):
    mask = turned(cluster.mask, angle)
    return mask if mask is not None else turned(cluster.mask, angle, keep_area=False)


def _search(packer, clusters, progress):
    """({index: (direction, x, y)}, order) of the shortest strip found, None if cancelled."""
    count, spent = len(clusters), 0
    every = [list(range(len(parts))) for parts in packer.parts]

    def go_on(effort=0):
        return progress is None or progress(min(spent + effort, EFFORT), EFFORT) is not False

    best = None  # ((width, weight), places, order)
    keys = (lambda c: c.mask.size, lambda c: max(c.mask.shape), lambda c: c.size)
    for key, directions in [(key, n) for n in (32, 4, 1) for key in keys]:  # all directions, the straight ones, one
        order = sorted(range(count), key=lambda i: -key(clusters[i]))
        result, effort = packer.pack(order, [e[:directions] for e in every], best[0][0] if best else None, go_on,
                                     parallel=True)
        if not go_on():
            return None
        if result is not None and (best is None or result[0] < best[0]):
            best = (*result, order)
        spent += effort
        if spent + effort > EFFORT / 2:
            break

    rng = np.random.default_rng(1)  # the same image is always sorted alike
    in_vain = 0  # changes since the last better result
    while spent < EFFORT and count > 1 and in_vain < 100 + 10 * count:
        # a few clusters of the best result go elsewhere in the order and may turn, the others keep their direction
        changed = []
        for _ in range(BATCH):
            order, choices = list(best[2]), [[best[1][i][0]] for i in range(count)]
            for _ in range(int(rng.integers(1, 4))):
                i = order.pop(int(rng.integers(count)))
                order.insert(int(rng.integers(count)), i)
                choices[i] = sorted(rng.permutation(every[i])[:6].tolist())
            changed.append((order, choices))
        limit, score = best[0][0], best[0]
        for (order, _), (result, effort) in zip(changed, packer.pool.map(lambda c: packer.pack(*c, limit), changed)):
            spent += effort
            if result is not None and result[0] <= best[0]:
                best = (*result, order)
        in_vain = 0 if best[0] < score else in_vain + BATCH
        if not go_on():
            return None
    return best[1], best[2]


def compose(clusters, height, min_shape):
    """Normalized RGBA image with the clusters at their places: never higher than `height`, at least as high as
    min_shape (H, W) as far as `height` allows, at least as wide."""
    used_h = max(c.y + c.mask.shape[0] for c in clusters)
    used_w = max(c.x + c.mask.shape[1] for c in clusters)
    top = min(BORDER, (height - used_h) // 2)
    image = np.zeros((max(used_h + 2 * top, min(min_shape[0], height)), max(used_w + 2 * BORDER, min_shape[1]), 4), np.uint8)
    pixels = image_doc.packed(image)
    for c in clusters:
        h, w = c.mask.shape
        pixels[c.y + top:c.y + top + h, c.x + BORDER:c.x + BORDER + w][c.mask] = c.color
    return image
