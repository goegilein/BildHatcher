"""Backlash: the first line of every meander sweep is approached from behind (core.approach, Over Drive).

Hatching marks the first line of every run of parallel lines hatched in one go (a meander pass, a Smart Hatching
cluster) with its sweep normal (the markers work for either sweep direction); Over Drive adds a rapid move `approach_overshoot` mm back
against that normal before the lead-in of the line."""
import dataclasses

import cv2
import numpy as np
import pytest

from core import approach
from core.postprocess import PostProcessor
from core.toolpath import Layer, MOVE_BURN, MOVE_RAPID, MOVE_TRAVEL
from test_characterization import load_image, make_test_image, run_hatching


def _line(x0, y0, x1, y1):
    return np.array([[x0, y0, 0, MOVE_TRAVEL], [x1, y1, 0, MOVE_BURN]], dtype=float)


def _meander(ys, x0=0.0, x1=10.0):
    """Horizontal meander lines at the heights ys (alternating direction)."""
    return [_line(x0, y, x1, y) if k % 2 == 0 else _line(x1, y, x0, y) for k, y in enumerate(ys)]


# --- marking ---
def test_the_first_line_of_a_sweep_gets_its_direction():
    assert approach.sweep_normals([_meander([0, 0.1, 0.2])]) == [(0.0, 1.0, 0.0), None, None]
    assert approach.sweep_normals([_meander([0.2, 0.1, 0])]) == [(0.0, -1.0, 0.0), None, None]


def test_every_cluster_and_every_direction_starts_a_sweep():
    up, down = _meander([0, 0.1, 0.2]), _meander([5.2, 5.1, 5.0])  # a cluster entered reversed works downwards
    crossed = up + [_line(x, 0, x, 1) for x in (0, 0.1)]       # CrossedMeander: the second direction in the cluster
    normals = approach.sweep_normals([crossed, down])
    marked = {i: n for i, n in enumerate(normals) if n is not None}
    assert marked == {0: (0.0, 1.0, 0.0), 3: (1.0, 0.0, 0.0), 5: (0.0, -1.0, 0.0)}


def test_a_single_line_takes_the_usual_direction_of_its_orientation():
    normals = approach.sweep_normals([_meander([3, 2, 1]), _meander([9]), _meander([7, 6])])
    assert normals[3] == (0.0, -1.0, 0.0)


def test_the_normal_is_wrapped_with_the_line():
    radius = 20.0
    n = approach.wrap_normal((1.0, 0.0, 0.0), radius * np.pi / 6, radius)
    assert n == pytest.approx((np.cos(np.pi / 6), 0.0, -np.sin(np.pi / 6)))
    assert approach.wrap_normal(None, 1.0, radius) is None


# --- Over Drive ---
def _drive(layer, mode="Over Drive", overshoot=0.2):
    return PostProcessor().set_drive_mode([layer], mode, approach_overshoot=overshoot)[0].polylines


def test_over_drive_approaches_the_first_line_from_behind():
    lines = _meander([0, 0.1, 0.2])
    layer = Layer((0, 0, 0), lines, speed=20.0, approach=approach.sweep_normals([lines]))
    plain = _drive(dataclasses.replace(layer, approach=None))
    out = _drive(layer)
    first, lead_in = out[0][0], out[0][1]
    assert first[3] == MOVE_RAPID and lead_in[3] == MOVE_RAPID
    assert np.allclose(lead_in[:3], plain[0][0, :3])                  # then the lead-in as before
    assert np.allclose(lead_in[:3] - first[:3], [0, 0.2, 0])          # coming from 0.2 mm below: +y like the sweep
    assert all(np.array_equal(a, b) for a, b in zip(out[1:], plain[1:]))  # only the first line of the sweep


@pytest.mark.parametrize("mode,overshoot", [("Constant Drive", 0.2), ("Over Drive", 0.0)])
def test_no_overshoot_without_over_drive(mode, overshoot):
    lines = _meander([0, 0.1])
    layer = Layer((0, 0, 0), lines, speed=20.0, approach=approach.sweep_normals([lines]))
    assert all(np.array_equal(a, b) for a, b in
               zip(_drive(layer, mode, overshoot), _drive(dataclasses.replace(layer, approach=None), mode, overshoot)))


def test_machine_profiles_default_to_0_2_mm():
    from core import machine
    assert machine.MachineProfile(name="x").approach_overshoot == 0.2
    for profile in machine.load_profiles().values():
        assert profile.approach_overshoot == 0.2


# --- hatching ---
def _marked(layer):
    return [(i, n) for i, n in enumerate(layer.approach or []) if n is not None]


def _assert_markers_point_along_their_sweep(layer):
    lines = layer.polylines
    for i, n in _marked(layer):
        n = np.asarray(n)
        assert np.linalg.norm(n) == pytest.approx(1.0)
        for line in lines[i + 1:]:  # the next line on another offset of the same run lies ahead
            d = line[-1, :3] - line[0, :3]
            step = float((line[0, :3] - lines[i][0, :3]) @ n)
            if abs(step) > 1e-9 and abs(float(d @ n)) < 1e-6 * max(np.linalg.norm(d), 1):
                assert step > 0
                break


@pytest.mark.parametrize("pattern,angle", [("FixedMeander", 0.0), ("FixedMeander", 30.0),
                                           ("RandomMeander", 0.0), ("CrossedMeander", 20.0)])
def test_flat_meanders_mark_one_sweep_per_pass(app_components, pattern, angle):
    load_image(app_components, make_test_image())
    result = run_hatching(app_components, pattern=pattern, angle=angle)
    for layer in result.blocks[0].data:
        if layer.polylines:
            assert [i for i, _ in _marked(layer)] == [0]
            _assert_markers_point_along_their_sweep(layer)


@pytest.mark.parametrize("pattern", ["Circular", "Spiral", "Radial"])
def test_patterns_without_a_sweep_direction_are_not_marked(app_components, pattern):
    load_image(app_components, make_test_image())
    result = run_hatching(app_components, pattern=pattern)
    assert all(layer.approach is None for layer in result.blocks[0].data)


def test_smart_hatching_works_every_cluster_in_the_same_direction(app_components):
    # two areas above each other, vertical lines: both are swept in the same direction (no cluster is reversed,
    # whatever is nearer - a reversed sweep would make the axes' backlash show and void the overshoot)
    img = np.full((100, 80, 3), 255, np.uint8)
    cv2.rectangle(img, (10, 5), (69, 39), (220, 30, 30), thickness=-1)
    cv2.rectangle(img, (10, 60), (69, 94), (220, 30, 30), thickness=-1)
    load_image(app_components, img)
    app_components.gui.smart_hatching_checkbox.setChecked(True)
    try:
        result = run_hatching(app_components, pattern="FixedMeander", angle=90.0, dist_mode="Fixed")
    finally:
        app_components.gui.smart_hatching_checkbox.setChecked(False)
    (layer,) = [layer for layer in result.blocks[0].data if layer.polylines]
    marked = _marked(layer)
    assert len(marked) == 2                                  # one sweep per rectangle
    (_, first), (_, second) = marked
    assert abs(first[0]) == pytest.approx(1.0) and second == pytest.approx(first)  # the same direction
    _assert_markers_point_along_their_sweep(layer)


def test_cylinder_blocks_keep_their_markers_through_wrapping_and_over_drive(app_components):
    c = app_components
    dh = c.data_handler
    dh.machine_profile = dataclasses.replace(dh.machine_profile, cylinder_laser_distance=17)
    load_image(c, make_test_image(width_px=600, height_px=80))
    result = run_hatching(c, pattern="FixedMeander", angle=90.0, hatch_mode="CylEquidistRad", cyl_rad=20.0)
    assert len(result.blocks) > 1
    for block in result.blocks:
        for layer in block.data:
            if layer.polylines:
                assert len(layer.approach) == len(layer.polylines)
                assert [i for i, _ in _marked(layer)] == [0]
                _assert_markers_point_along_their_sweep(layer)

    from test_characterization import run_parser
    run_parser(c, post_processing="Over Drive")
    for block in c.parser.all_process_blocks():
        for layer in block.data:
            first = layer.polylines[0]
            assert first[0, 3] == MOVE_RAPID and first[1, 3] == MOVE_RAPID
            assert np.linalg.norm(first[1, :3] - first[0, :3]) == pytest.approx(0.2)
