"""Backlash: every meander line is approached from the same side. Pure numpy, no Qt.

A meander sweep works its parallel lines one after the other in one direction (the sweep normal n): the axis across
the lines only ever moves in +n, its backlash is taken up in that direction. The first line of a sweep is reached by a
travel move from anywhere - often from the +n side (the start of the next cylinder block, the next colour, a Smart
Hatching cluster behind the one before). Approached from there, it lies off by the backlash of the axes.

Hatching marks the first line of every sweep with its normal (sweep_normals, Layer.approach); the Over Drive
post-processing then goes `approach_overshoot` (machine profile) back against n before that line, so the line is
approached in +n like all lines after it.

A sweep is a run of parallel lines in a sequence hatched in one go: one meander pass, or one Smart Hatching cluster
(always entered at its start - Smart Hatching never reverses the hatch direction; a cluster of CrossedMeander holds
two runs, one per direction).
"""
import numpy as np

PARALLEL_COS = np.cos(np.radians(1.0))  # lines within 1° count as parallel
EPS = 1e-9


def _direction(line):
    """Unit direction (x, y) from the first to the last point of a polyline, None if it has no length."""
    line = np.asarray(line)
    d = line[-1, :2] - line[0, :2]
    length = float(np.hypot(*d))
    return None if length < EPS else d / length


def _canonical_normal(d):
    """The normal of a line direction, always the same of its two signs for parallel lines (angle in [0°, 180°))."""
    n = np.array([-d[1], d[0]])
    if n[1] < -EPS or (abs(n[1]) <= EPS and n[0] < 0):
        n = -n
    return n


def _runs(sequence):
    """[(first index, last index, canonical normal)] of the runs of parallel lines of one sequence. Lines without a
    length stay in the run they are in."""
    runs = []
    reference = None
    for i, line in enumerate(sequence):
        d = _direction(line)
        if d is None:
            if runs:
                runs[-1][1] = i
            continue
        if reference is None or abs(float(d @ reference)) < PARALLEL_COS:
            reference = d
            runs.append([i, i, _canonical_normal(d)])
        else:
            runs[-1][1] = i
    return runs


def sweep_normals(sequences):
    """Normals for the lines of the sequences, flattened in order: (nx, ny, 0) at the first line of every run of
    parallel lines, pointing in the direction the run is worked through; None for all other lines.
    A run of one line (or with all lines on the same offset) gets the direction of the other runs of its orientation,
    +n if there is none."""
    found = []      # (flat index, canonical normal, sign or 0)
    offset = 0
    for sequence in sequences:
        for first, last, n in _runs(sequence):
            s_first = float(np.asarray(sequence[first])[0, :2] @ n)
            s_last = float(np.asarray(sequence[last])[0, :2] @ n)
            sign = 0 if abs(s_last - s_first) < EPS else (1 if s_last > s_first else -1)
            found.append((offset + first, n, sign))
        offset += len(sequence)

    def usual_sign(n):  # the direction most runs of this orientation take
        votes = sum(sign for _, m, sign in found if sign and abs(float(m @ n)) >= PARALLEL_COS)
        return -1 if votes < 0 else 1

    normals = [None] * offset
    for index, n, sign in found:
        sign = sign or usual_sign(n)
        normals[index] = (float(sign * n[0]), float(sign * n[1]), 0.0)
    return normals


def wrap_normal(normal, x, radius):
    """The normal of a flat line starting at arc position x (mm) after wrapping around a cylinder of `radius`
    (x -> R sin(x / R), z -> R cos(x / R) - R)."""
    if normal is None:
        return None
    angle = x / radius
    nx, ny, _ = normal
    return (float(nx * np.cos(angle)), float(ny), float(-nx * np.sin(angle)))
