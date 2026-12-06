"""Cylinder hatching in several clusters: one line grid over all clusters (distance kept across the cluster
borders), every cluster worked in +x direction (the direction of rotation)."""
import dataclasses

import numpy as np
import pytest

from core.toolpath import MOVE_BURN
from test_characterization import load_image, make_test_image, run_hatching

R = 20.0      # cylinder radius (mm)
D = 0.3       # line distance (mm)


@pytest.fixture
def cyl(app_components):
    c = app_components
    dh = c.data_handler
    dh.machine_profile = dataclasses.replace(dh.machine_profile, cylinder_laser_distance=17)
    load_image(c, np.full((80, 600, 3), (200, 40, 40), np.uint8))  # opaque: every grid line is there
    c.gui.cyl_cluster_width_spinbox.setValue(10)  # 60 mm image -> 6 clusters
    return c


def _hatch(c, mode, angle=90.0, pattern="FixedMeander"):
    result = run_hatching(c, pattern=pattern, angle=angle, dist_mode="Fixed", dist_min=int(D * 1000),
                          hatch_mode=mode, cyl_rad=R)
    assert len(result.hatch_clusters) == 6
    return result


def _lines(cluster):
    """[(angle on the cylinder (rad, cluster frame), projected x, polyline)] of the burnt lines, hatch order."""
    out = []
    for layer in cluster.data:
        for line in layer.polylines:
            x, z = line[0, 0], line[0, 2]
            out.append((np.arctan2(x, z + R), x, line))
    return out


def test_equidist_rad_one_grid_on_the_surface(cyl):
    result = _hatch(cyl, "CylEquidistRad")
    arcs = []
    for cluster in result.hatch_clusters:
        turn = np.radians(cluster.ref_position[3])
        arcs += [R * (a + turn) for a, _, _ in _lines(cluster)]  # arc length from the hatch centre
    k = np.array(arcs) / D
    assert np.allclose(k, np.round(k), atol=1e-3)  # every line on the grid through the hatch centre
    positions = np.unique(np.round(k))
    assert np.all(np.diff(positions) == 1)  # no gap, no double line - also at the cluster borders


def test_equidist_x_distance_in_projection_across_the_borders(cyl):
    result = _hatch(cyl, "CylEquidistX")
    ppm = cyl.data_handler.pixel_per_mm
    previous_rest = None
    for cluster in result.hatch_clusters:
        xs = np.unique(np.round([x for _, x, _ in _lines(cluster)], 6))
        if not len(xs):  # nothing to hatch in this cluster
            previous_rest = None
            continue
        steps = np.diff(xs) / D
        assert np.allclose(steps, np.round(steps), atol=1e-3)  # equidistant in this cluster's projection
        half = cluster.input_matrix.shape[1] / 2 / ppm  # arc from the cluster middle to its border
        left, right = R * np.sin(-half / R), R * np.sin(half / R)  # the borders in projection
        if previous_rest is not None:
            gap = previous_rest + (xs[0] - left)
            assert gap == pytest.approx(D, abs=1e-3)  # rest before the border + rest after it = the line distance
        previous_rest = right - xs[-1]


@pytest.mark.parametrize("colourful", [False, True])
@pytest.mark.parametrize("mode", ["CylEquidistRad", "CylEquidistX"])
@pytest.mark.parametrize("angle", [90.0, 45.0, 135.0])
def test_every_cluster_and_colour_is_worked_in_the_direction_of_rotation(cyl, mode, angle, colourful):
    if colourful:  # several colours and transparent areas
        load_image(cyl, make_test_image(width_px=600, height_px=80))
    result = _hatch(cyl, mode, angle)
    t = np.radians(angle)
    for cluster in result.hatch_clusters:
        for layer in cluster.data:
            # the offset of the lines (perpendicular to them) grows: they move on in +x. The lines are straight in
            # the arc length (EquidistRad) or in the projection (EquidistX)
            x = [R * np.arctan2(line[0, 0], line[0, 2] + R) if mode == "CylEquidistRad" else line[0, 0]
                 for line in layer.polylines]
            offsets = [xi * np.sin(t) - line[0, 1] * np.cos(t) for xi, line in zip(x, layer.polylines)]
            assert np.all(np.diff(offsets) >= -1e-6)


def test_circles_around_the_hatch_centre_in_every_cluster(cyl):
    result = _hatch(cyl, "CylEquidistRad", pattern="Circular")
    for cluster in result.hatch_clusters:
        turn = np.radians(cluster.ref_position[3])
        radii = []
        for layer in cluster.data:
            for line in layer.polylines:
                arc = R * (np.arctan2(line[:, 0], line[:, 2] + R) + turn)
                radii.append(np.hypot(arc, line[:, 1]).mean())
        radii = np.array(radii)
        rings = (radii - D / 10) / D
        assert np.allclose(rings, np.round(rings), atol=0.05)  # the rings of the whole image, around its centre
        mid = cluster.ref_position[3]
        if mid < -10:   # left of the centre: from outside in (+x), right of it: from inside out (+x)
            assert radii[0] >= radii[-1]
        elif mid > 10:
            assert radii[0] <= radii[-1]


@pytest.mark.parametrize("smart", [False, True])
@pytest.mark.parametrize("mode", ["CylEquidistRad", "CylEquidistX"])
@pytest.mark.parametrize("pattern", ["Spiral", "Radial", "Circular", "CrossedMeander", "RandomMeander"])
def test_all_patterns_hatch_every_cluster(cyl, pattern, mode, smart):
    load_image(cyl, make_test_image(width_px=600, height_px=80))
    cyl.gui.smart_hatching_checkbox.setChecked(smart)
    result = _hatch(cyl, mode, 30.0, pattern=pattern)
    assert sum(len(layer.polylines) for cluster in result.hatch_clusters for layer in cluster.data) > 0


def test_random_meander_has_one_angle_in_all_clusters(cyl):
    result = run_hatching(cyl, pattern="RandomMeander", dist_mode="Fixed", dist_min=300, hatch_mode="CylEquidistRad",
                          cyl_rad=R, seed=7)
    angles = set()
    for cluster in result.hatch_clusters:
        turn = np.radians(cluster.ref_position[3])
        for line in cluster.data[0].polylines:
            arc = R * (np.arctan2(line[:, 0], line[:, 2] + R) + turn)
            if np.ptp(arc) > 0.5:
                angles.add(round(float(np.degrees(np.arctan2(line[-1, 1] - line[0, 1], arc[-1] - arc[0]))) % 180, 0))
    assert len(angles) == 1
