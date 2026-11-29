"""Puzzler: the cut lines of a puzzle over the whole image. Pure numpy / cv2, no Qt.

A puzzle is given by its mode, the wanted number of pieces (roughly) and a random seed; its lines always span the
whole image (width w, height h in image pixels, pixel edges: the image covers [0, w] x [0, h], y pointing down), so
it is computed again for every image size.

    Regular  the classic jigsaw: a grid of nearly square pieces, every inner edge with a knob (to one side or the
             other, at random) - each inner grid line is one continuous curve of cubic Bezier pieces
    Polygon  random polygons: a Voronoi pattern of random points (one relaxation step, so the pieces are of similar
             size), straight edges

Every edge two pieces share is cut once. The lines come ordered for the laser: the inner lines one after the other
(nearest next, connected edges as one polyline), the outer border last (the pieces stay in place until the end).
"""
import math

import cv2
import numpy as np

MODES = ("Regular", "Polygon")
TAB = 0.1          # Regular: knob size relative to the piece
JITTER = 0.04      # Regular: random variation of the knobs relative to the piece
BEZIER_SAMPLES = 16  # points per cubic Bezier piece
LLOYD_STEPS = 1    # Polygon: relaxation steps (0: raw Voronoi of uniform random points)


def grid_size(pieces, w, h):
    """Regular: (rows, columns) of nearly square pieces, about `pieces` in total."""
    pieces = max(1, int(pieces))
    cols = max(1, int(round(math.sqrt(pieces * w / h))))
    rows = max(1, int(round(pieces / cols)))
    return rows, cols


def piece_count(mode, pieces, w, h):
    """The number of pieces the puzzle really has (Regular rounds to a grid)."""
    if mode == "Regular":
        rows, cols = grid_size(pieces, w, h)
        return rows * cols
    return max(1, int(pieces))


def generate(mode, pieces, w, h, seed):
    """The cut lines: list of (N, 2) float arrays in image pixels, ordered for the laser, the border last."""
    if w <= 0 or h <= 0:
        return []
    rng = np.random.default_rng(seed)
    if mode == "Regular":
        inner = _regular_lines(rng, *grid_size(pieces, w, h), w, h)
    elif mode == "Polygon":
        inner = _chains(_polygon_edges(rng, max(1, int(pieces)), w, h))
    else:
        raise ValueError(f"unknown puzzle mode {mode!r}")
    border = np.array([(0, 0), (w, 0), (w, h), (0, h), (0, 0)], dtype=float)
    return order_lines(inner) + [border]


# --- Regular ---
def _bezier(p0, p1, p2, p3, n=BEZIER_SAMPLES):
    t = np.linspace(0.0, 1.0, n)[:, None]
    return (1 - t) ** 3 * p0 + 3 * (1 - t) ** 2 * t * p1 + 3 * (1 - t) * t ** 2 * p2 + t ** 3 * p3


def _tab_line(rng, segments, seg_len, cross_size, cross_pos):
    """One inner grid line as (N, 2) points (along, across): `segments` edges of length seg_len, each with a knob
    (height relative to cross_size, to a random side). Neighbouring edges join smoothly."""
    t, j = TAB, JITTER
    points = []
    flip, e = False, rng.uniform(-j, j)
    for k in range(segments):
        old = flip
        flip = bool(rng.random() < 0.5)
        a = -e if flip != old else e  # the start continues the end of the edge before (smooth)
        b, c, d, e = rng.uniform(-j, j, 4)
        sign = -1.0 if flip else 1.0

        def p(v_along, v_across):
            return np.array([(k + v_along) * seg_len, cross_pos + cross_size * v_across * sign])
        ctrl = [p(0, 0), p(0.2, a), p(0.5 + b + d, -t + c), p(0.5 - t + b, t + c),
                p(0.5 - 2 * t + b - d, 3 * t + c), p(0.5 + 2 * t + b - d, 3 * t + c), p(0.5 + t + b, t + c),
                p(0.5 + b + d, -t + c), p(0.8, e), p(1, 0)]
        for i in (0, 3, 6):
            curve = _bezier(*ctrl[i:i + 4])
            points.append(curve if not points else curve[1:])
    return np.vstack(points)


def _regular_lines(rng, rows, cols, w, h):
    piece_w, piece_h = w / cols, h / rows
    lines = []
    for r in range(1, rows):  # horizontal lines: along x
        lines.append(_tab_line(rng, cols, piece_w, piece_h, r * piece_h))
    for c in range(1, cols):  # vertical lines: along y (across = x)
        line = _tab_line(rng, rows, piece_h, piece_w, c * piece_w)
        lines.append(line[:, ::-1].copy())
    return lines


# --- Polygon ---
def _clip(polygon, w, h):
    """Sutherland-Hodgman: the polygon cut to the image rectangle."""
    def cut(points, inside, cross):
        out = []
        for i in range(len(points)):
            cur, prev = points[i], points[i - 1]
            if inside(cur):
                if not inside(prev):
                    out.append(cross(prev, cur))
                out.append(cur)
            elif inside(prev):
                out.append(cross(prev, cur))
        return out

    def at_x(x):
        return lambda p, q: np.array([x, p[1] + (q[1] - p[1]) * (x - p[0]) / (q[0] - p[0])])

    def at_y(y):
        return lambda p, q: np.array([p[0] + (q[0] - p[0]) * (y - p[1]) / (q[1] - p[1]), y])
    points = [np.asarray(p, float) for p in polygon]
    for inside, cross in ((lambda p: p[0] >= 0, at_x(0)), (lambda p: p[0] <= w, at_x(w)),
                          (lambda p: p[1] >= 0, at_y(0)), (lambda p: p[1] <= h, at_y(h))):
        points = cut(points, inside, cross)
        if not points:
            return np.zeros((0, 2))
    return np.array(points)


def _voronoi_cells(seeds, w, h):
    subdiv = cv2.Subdiv2D((int(-2 * w) - 1, int(-2 * h) - 1, int(5 * w) + 2, int(5 * h) + 2))
    for x, y in seeds:
        subdiv.insert((float(x), float(y)))
    facets, _ = subdiv.getVoronoiFacetList([])
    return [_clip(f, w, h) for f in facets]


def _centroid(polygon):
    x, y = polygon[:, 0], polygon[:, 1]
    xn, yn = np.roll(x, -1), np.roll(y, -1)
    cross = x * yn - xn * y
    area = cross.sum() / 2
    if abs(area) < 1e-12:
        return polygon.mean(axis=0)
    return np.array([((x + xn) * cross).sum(), ((y + yn) * cross).sum()]) / (6 * area)


def _polygon_edges(rng, pieces, w, h):
    """The inner edges of a Voronoi pattern of `pieces` cells: [(p, q)], every shared edge once."""
    if pieces < 2:
        return []
    seeds = np.column_stack([rng.uniform(0, w, pieces), rng.uniform(0, h, pieces)])
    for _ in range(LLOYD_STEPS):
        seeds = np.array([_centroid(c) if len(c) >= 3 else s for c, s in zip(_voronoi_cells(seeds, w, h), seeds)])
        seeds = np.clip(seeds, [1e-6, 1e-6], [w - 1e-6, h - 1e-6])
        seeds += rng.uniform(-1e-6, 1e-6, seeds.shape) * max(w, h)  # never two seeds on one point
    eps = 1e-6 * max(w, h)
    edges = {}
    for cell in _voronoi_cells(seeds, w, h):
        for i in range(len(cell)):
            p, q = cell[i - 1], cell[i]
            if np.hypot(*(q - p)) < eps:
                continue
            on_border = any((abs(p[k] - v) < eps and abs(q[k] - v) < eps) for k, v in ((0, 0), (0, w), (1, 0), (1, h)))
            if on_border:  # (the border is cut as one rectangle)
                continue
            key = tuple(sorted((_key(p, eps), _key(q, eps))))
            edges.setdefault(key, (p, q))
    return list(edges.values())


def _key(point, eps):
    return int(round(point[0] / eps / 100)), int(round(point[1] / eps / 100))


def _chains(edges):
    """Edges joined to polylines where they meet (each edge once)."""
    if not edges:
        return []
    eps = 1e-6
    keys, points, adjacency = [], {}, {}
    for i, (p, q) in enumerate(edges):
        kp, kq = _key(p, eps), _key(q, eps)
        points.setdefault(kp, p)
        points.setdefault(kq, q)
        keys.append((kp, kq))
        adjacency.setdefault(kp, []).append(i)
        adjacency.setdefault(kq, []).append(i)
    used = [False] * len(edges)
    lines = []
    for start in sorted(adjacency, key=lambda k: len(adjacency[k]) % 2 == 0):  # line ends (odd degree) first
        while True:
            line, current = [points[start]], start
            while True:
                edge = next((e for e in adjacency[current] if not used[e]), None)
                if edge is None:
                    break
                used[edge] = True
                kp, kq = keys[edge]
                current = kq if kp == current else kp
                line.append(points[current])
            if len(line) < 2:
                break
            lines.append(np.array(line))
    return lines


# --- order ---
def order_lines(lines, start=(0.0, 0.0)):
    """Nearest next line (entered at its nearer end, reversed if needed) from `start`."""
    left = [np.asarray(line, float) for line in lines if len(line) >= 2]
    out, position = [], np.asarray(start, float)
    while left:
        d_start = [np.hypot(*(line[0] - position)) for line in left]
        d_end = [np.hypot(*(line[-1] - position)) for line in left]
        i_s, i_e = int(np.argmin(d_start)), int(np.argmin(d_end))
        if d_end[i_e] < d_start[i_s]:
            line = left.pop(i_e)[::-1].copy()
        else:
            line = left.pop(i_s)
        out.append(line)
        position = line[-1]
    return out
