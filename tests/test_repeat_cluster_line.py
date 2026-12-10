"""Cylinder hatching: "repeat last cluster line" – each cluster first repeats, per colour, the seam line of the
cluster before it, moved into its own position."""
from types import SimpleNamespace

import numpy as np
import pytest

from core.toolpath import Layer, MOVE_BURN, MOVE_TRAVEL, X, Y, Z
from NCDataGeneration import repeat_last_cluster_lines
from test_characterization import load_image

RED, BLUE = (220, 30, 30), (30, 60, 200)
RADIUS = 20.0


def _line(x, y0=0.0, y1=5.0):
    return np.array([[x, y0, 0.0, MOVE_TRAVEL], [x, y1, 0.0, MOVE_BURN]])


def _cluster(angle, layers):
    return SimpleNamespace(ref_position=[0, 0, 0, angle], data=layers)


def test_the_seam_line_per_colour_is_moved_into_the_next_cluster_and_comes_first():
    arc = 30.0 / 360 * 2 * np.pi * RADIUS  # 30 degrees between the cluster middles, in mm along the arc
    first = _cluster(0.0, [Layer(RED, [_line(1.0), _line(4.0), _line(2.5)]),   # 4.0 reaches furthest
                           Layer(BLUE, [_line(-3.0), _line(-1.0)])])
    second = _cluster(30.0, [Layer(RED, [_line(-2.0)])])                       # no blue here
    repeat_last_cluster_lines([first, second], RADIUS)
    red = next(layer for layer in second.data if layer.color == RED)
    assert red.polylines[0][0, X] == pytest.approx(4.0 - arc)                  # same place, next cluster's frame
    assert red.polylines[1][0, X] == -2.0                                       # its own lines follow
    blue = [layer for layer in second.data if layer.color == BLUE]
    assert len(blue) == 1 and blue[0].polylines[0][0, X] == pytest.approx(-1.0 - arc)
    assert second.data.index(blue[0]) == 0                                     # a new colour layer at the start
    assert len(first.data[0].polylines) == 3                                   # the cluster before is unchanged


def test_two_layers_of_one_colour_are_matched_in_order_and_repeats_do_not_chain():
    a = _cluster(0.0, [Layer(RED, [_line(5.0)]), Layer(RED, [_line(6.0)])])     # e.g. CrossedMeander: 2 passes
    b = _cluster(10.0, [Layer(RED, [_line(0.0)]), Layer(RED, [_line(0.5)])])
    c = _cluster(20.0, [Layer(RED, [_line(1.0)])])
    repeat_last_cluster_lines([a, b, c], RADIUS)
    arc = 10.0 / 360 * 2 * np.pi * RADIUS
    assert b.data[0].polylines[0][0, X] == pytest.approx(5.0 - arc)
    assert b.data[1].polylines[0][0, X] == pytest.approx(6.0 - arc)
    # c repeats b's own seam lines (0.0 and 0.5), not the lines b repeated from a (5.0 / 6.0 moved): the first
    # red layer goes into c's red layer, the second (c has only one) becomes a layer of its own at the start
    assert len(c.data) == 2
    assert [line[0, X] for line in c.data[1].polylines] == pytest.approx([0.0 - arc, 1.0])
    assert [line[0, X] for line in c.data[0].polylines] == pytest.approx([0.5 - arc])


def _hatch(c, repeat):
    gui = c.gui
    gui.hatch_pattern_combobox.setCurrentText("FixedMeander")
    gui.hatch_angle_spinbox.setValue(90)
    gui.hatch_dist_mode_combobox.setCurrentText("Fixed")
    gui.hatch_dist_min_spinbox.setValue(500)
    gui.hatch_mode_combobox.setCurrentText("CylEquidistRad")
    gui.cyl_rad_spinbox.setValue(RADIUS)
    gui.cyl_cluster_width_spinbox.setValue(10)
    gui.repeat_cluster_line_checkbox.setChecked(repeat)
    hatcher = c.image_hatcher
    hatcher.worker = SimpleNamespace(progress=SimpleNamespace(emit=lambda *_: None))
    hatcher.hatching_cancelled, hatcher._last_progress = False, 0
    return hatcher.create_hatching_worker(**hatcher.collect_hatch_settings("manual"))


def _global(cluster, line):
    """Angle (degrees, on the cylinder) and y of every point of a wrapped polyline."""
    local = np.degrees(np.arctan2(line[:, X], line[:, Z] + RADIUS))
    return local + cluster.ref_position[3], line[:, Y]


def test_on_a_real_cylinder_hatching_the_repeated_line_lies_on_the_original(app_components):
    c = app_components
    image = np.full((40, 400, 3), 255, np.uint8)
    image[5:35, 20:380] = RED                          # one colour across all clusters
    load_image(c, image)
    plain = _hatch(c, repeat=False)
    repeated = _hatch(c, repeat=True)
    assert len(repeated.hatch_clusters) >= 3
    assert repeated.settings["repeat last cluster line"] == "on"
    for i in range(1, len(repeated.hatch_clusters)):
        before, cluster = repeated.hatch_clusters[i - 1], repeated.hatch_clusters[i]
        plain_layer = plain.hatch_clusters[i].data[0]
        layer = cluster.data[0]
        assert len(layer.polylines) == len(plain_layer.polylines) + 1   # exactly one line more, first
        angle, y = _global(cluster, layer.polylines[0])
        originals = [_global(before, line) for line in plain.hatch_clusters[i - 1].data[0].polylines]
        seam = max(originals, key=lambda g: g[0].max())                 # the line reaching furthest
        assert np.allclose(angle, seam[0], atol=1e-6) and np.allclose(y, seam[1])


def test_the_tick_boxes_exist_in_both_sections_and_only_for_cylinder_modes(app_components):
    gui = app_components.gui
    for box, mode in ((gui.repeat_cluster_line_checkbox, gui.hatch_mode_combobox),
                      (gui.automatic_repeat_cluster_line_checkbox, gui.automatic_hatch_mode_comboBox)):
        mode.setCurrentText("Flat")
        assert not box.isEnabled()
        mode.setCurrentText("CylEquidistX")
        assert box.isEnabled()
    import Settings
    assert "repeat_cluster_line" in Settings.HATCHING_SETTINGS
    assert "automatic_repeat_cluster_line" in Settings.HATCHING_SETTINGS
