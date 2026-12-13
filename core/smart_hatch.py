"""Smart Hatching: hatch the separate clusters of a colour one after the other. Pure numpy / cv2, no Qt.

Plain hatching runs every hatch line over the whole image: two small spots of one colour at opposite corners are
hatched together, line by line, with a long travel move between them on every line. Smart Hatching keeps the hatch
lines exactly as they are and only changes their order: every line piece belongs to one cluster (a connected area of
the colour, 8-connected), the clusters are hatched one after the other, the next one is the cluster nearest to where
the laser is (entered from its start or, reversed, from its end).

Hatch masks (Clustering section) cut a colour into sections in addition: the pixels of a colour inside mask k form
section k (the first mask wins where masks overlap), the rest section 0. The hatcher gives every section its own
label (`split_sections`), so the hatch lines are cut exactly at the mask edges; the clusters are the connected areas
of every section.

Coordinates: `labels` / masks are in the hatcher's orientation (row 0 = bottom row, see core.hatching); polylines are
(N, 4) arrays x, y, z, move in mm relative to `center` (pixels).
"""
import cv2
import numpy as np

from core.toolpath import MOVE_BURN, MOVE_TRAVEL, MOVE, X, Y

SECTION_LABEL_BASE = 1 << 20  # labels of the mask sections of a colour: base + colour index * 1024 + section


def section_label(color_index, section):
    return SECTION_LABEL_BASE + color_index * 1024 + section


def split_sections(labels, color_index, masks):
    """Give the pixels of colour `color_index` inside each mask their own label.
    masks: list of bool (H, W) arrays. Returns (labels copy, [targets]): the colour's remaining pixels keep
    color_index (first target), the pixels in mask k get section_label(color_index, k + 1). Empty sections are
    left out."""
    if not masks:
        return labels, [color_index]
    labels = labels.copy()
    color = labels == color_index
    targets = []
    taken = np.zeros(labels.shape, dtype=bool)
    for k, mask in enumerate(masks, start=1):
        pixels = color & mask & ~taken
        if pixels.any():
            labels[pixels] = section_label(color_index, k)
            targets.append(section_label(color_index, k))
            taken |= pixels
    if (color & ~taken).any():
        targets.insert(0, color_index)
    return labels, targets


def cluster_map(labels, targets):
    """Cluster id per pixel (-1: not a target): the connected areas (8-connected) of every target label."""
    ids = np.full(labels.shape, -1, dtype=np.int32)
    next_id = 0
    for target in targets:
        count, comp = cv2.connectedComponents((labels == target).astype(np.uint8), connectivity=8)
        inside = comp > 0
        ids[inside] = comp[inside] - 1 + next_id
        next_id += count - 1
    return ids


def _pixels(points, center, ppm, shape):
    """Label pixel (row, col) of polyline points (mm) - clipped to the image."""
    x = np.floor(points[:, X] * ppm + center[0] + 0.5).astype(np.int64)
    y = np.floor(points[:, Y] * ppm + center[1] + 0.5).astype(np.int64)
    return np.clip(y, 0, shape[0] - 1), np.clip(x, 0, shape[1] - 1)


def cluster_of(polyline, ids, center, ppm):
    """The cluster a polyline lies in (-1: none found): looked up at the middle of its pieces (the ends lie on
    pixel edges), then at its points."""
    p = np.asarray(polyline)[:, :2]
    candidates = np.vstack([(p[:-1] + p[1:]) / 2, p]) if len(p) > 1 else p
    rows, cols = _pixels(candidates, center, ppm, ids.shape)
    found = ids[rows, cols]
    found = found[found >= 0]
    if len(found) == 0:
        return -1
    values, counts = np.unique(found, return_counts=True)
    return int(values[np.argmax(counts)])


def reverse_sequence(polylines):
    """The same lines walked backwards: last line first, every line from its end (travel to its new start)."""
    out = []
    for line in reversed(polylines):
        line = np.asarray(line)[::-1].copy()
        line[:, MOVE] = MOVE_BURN
        line[0, MOVE] = MOVE_TRAVEL
        out.append(line)
    return out


def group_by_cluster(passes, ids, center, ppm):
    """{cluster id: polylines in hatch order}. passes: lists of polylines (one per pattern pass, e.g. the two
    directions of CrossedMeander); a cluster gets the lines of every pass, pass after pass. Lines without a cluster
    stay with the cluster of the line before them."""
    groups = {}
    for polylines in passes:
        last = None
        for line in polylines:
            cid = cluster_of(line, ids, center, ppm)
            if cid < 0:
                cid = last if last is not None else -1
            groups.setdefault(cid, []).append(line)
            last = cid
    return groups


def order_clusters(groups, start=None):
    """Hatch order of the clusters: nearest neighbour from `start` (mm, None: the first cluster as hatched), each
    cluster entered at its start or - reversed - at its end, whichever is nearer. Returns (polylines, end point)."""
    ordered, position = order_cluster_sequences(groups, start)
    return [line for sequence in ordered for line in sequence], position


def order_cluster_sequences(groups, start=None):
    """order_clusters, the clusters kept apart: ([polylines of one cluster, as hatched], end point)."""
    sequences = [lines for lines in groups.values() if lines]
    if not sequences:
        return [], start
    starts = np.array([s[0][0, :2] for s in sequences])
    ends = np.array([s[-1][-1, :2] for s in sequences])
    left = np.ones(len(sequences), dtype=bool)
    out = []
    position = None if start is None else np.asarray(start, dtype=float)[:2]
    for _ in range(len(sequences)):
        if position is None:
            i, reverse = 0, False
        else:
            d_start = np.where(left, np.hypot(*(starts - position).T), np.inf)
            d_end = np.where(left, np.hypot(*(ends - position).T), np.inf)
            i_s, i_e = int(np.argmin(d_start)), int(np.argmin(d_end))
            i, reverse = (i_e, True) if d_end[i_e] < d_start[i_s] else (i_s, False)
        left[i] = False
        sequence = reverse_sequence(sequences[i]) if reverse else sequences[i]
        out.append(sequence)
        position = sequence[-1][-1, :2]
    return out, position


def smart_order(passes, labels, targets, center, ppm, start=None):
    """The polylines of all passes, cluster after cluster (see module doc). Returns (polylines, end point).
    The nearest-neighbour order is a heuristic: the order with the shortest travel (from `start` on) of the cluster
    orders from `start` and from the natural first cluster and the plain hatch order is taken, so Smart Hatching
    never travels more than plain hatching for a colour."""
    sequences, end = smart_order_sequences(passes, labels, targets, center, ppm, start)
    return [line for sequence in sequences for line in sequence], end


def smart_order_sequences(passes, labels, targets, center, ppm, start=None, chunks=None):
    """smart_order, the parts hatched in one go kept apart: ([polylines], end point) - the clusters, or for the
    plain hatch order `chunks` (the passes per hatch mask section, in pass order; default: the passes)."""
    ids = cluster_map(labels, targets)
    groups = group_by_cluster(passes, ids, center, ppm)
    plain = [list(chunk) for chunk in (chunks if chunks is not None else passes) if len(chunk)]
    candidates = [order_cluster_sequences(groups, start)[0], order_cluster_sequences(groups, None)[0], plain]

    def cost(sequences):
        lines = [line for sequence in sequences for line in sequence]
        if not lines:
            return 0.0
        entry = 0.0 if start is None else float(np.hypot(*(np.asarray(lines[0])[0, :2] - np.asarray(start)[:2])))
        return entry + travel_length(lines)
    best = min(candidates, key=cost)
    return best, (np.asarray(best[-1][-1])[-1, :2] if best else start)


def travel_length(polylines):
    """Total length (mm) of the travel moves between the lines (the time Smart Hatching saves)."""
    total, position = 0.0, None
    for line in polylines:
        line = np.asarray(line)
        if position is not None:
            total += float(np.hypot(*(line[0, :2] - position)))
        position = line[-1, :2]
    return total
