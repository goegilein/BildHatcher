"""Cylinder hatching: the user's cluster width (mm along x); the laser distance of the machine always splits further."""
import dataclasses

import numpy as np
import pytest

from NCDataGeneration import cluster_ranges
from test_characterization import load_image, make_test_image, run_hatching


def _widths(ranges):
    return [b - a for a, b in ranges]


def test_no_width_is_the_old_split_by_the_laser_distance():
    assert cluster_ranges(600, 10, 20, 360) == [(0, 600)]
    assert _widths(cluster_ranges(600, 10, 20, 100)) == [300, 300]  # 60 mm ≈ 172° > 100°: two equal parts

def test_user_width_cuts_the_image_the_rest_last():
    # 60 mm at 10 px/mm, cylinder large enough: clusters of 25 mm, the rest last
    ranges = cluster_ranges(600, 10, 1000, 90, cluster_width_mm=25)
    assert ranges == [(0, 250), (250, 500), (500, 600)]
    assert cluster_ranges(600, 10, 1000, 90, cluster_width_mm=100) == [(0, 600)]  # wider than the image


def test_the_laser_distance_still_splits_a_user_cluster():
    # radius 20 mm: 30 mm ≈ 86°; allowed 60° -> every 30 mm cluster is split into two of 15 mm
    ranges = cluster_ranges(600, 10, 20, 60, cluster_width_mm=30)
    assert _widths(ranges) == [150] * 4
    assert ranges[0] == (0, 150) and ranges[-1] == (450, 600)
    for (a, b) in ranges:
        assert (b - a) / 10 / (2 * np.pi * 20) * 360 <= 60


def test_hatching_with_a_cluster_width(app_components):
    c = app_components
    gui = c.gui
    dh = c.data_handler
    dh.machine_profile = dataclasses.replace(dh.machine_profile, cylinder_laser_distance=17)
    load_image(c, make_test_image(width_px=600, height_px=80))
    gui.hatch_mode_combobox.setCurrentText("Flat")
    assert not gui.cyl_cluster_width_spinbox.isEnabled()
    gui.hatch_mode_combobox.setCurrentText("CylEquidistX")
    assert gui.cyl_cluster_width_spinbox.isEnabled() and gui.cyl_cluster_width_spinbox.text() == "∞"
    assert len(run_hatching(c, pattern="FixedMeander", angle=0.0, hatch_mode="CylEquidistX", cyl_rad=20.0).hatch_clusters) == 2
    gui.cyl_cluster_width_spinbox.setValue(10)
    result = run_hatching(c, pattern="FixedMeander", angle=0.0, hatch_mode="CylEquidistX", cyl_rad=20.0)
    ppm = dh.pixel_per_mm
    expected = cluster_ranges(600, ppm, 20.0, np.degrees(np.arccos((20 - 17) / 20)) * 2, 10)
    assert len(result.hatch_clusters) == len(expected) > 2


def test_automation_has_the_cluster_width(app_components):
    gui = app_components.gui
    spinbox = gui.automatic_cyl_cluster_width_spinbox
    assert spinbox.value() == 0 and spinbox.text() == "∞"
    gui.automatic_hatch_mode_comboBox.setCurrentText("Flat")
    assert not spinbox.isEnabled()
    gui.automatic_hatch_mode_comboBox.setCurrentText("CylEquidistRad")
    assert spinbox.isEnabled()
    grid = gui.jcode_grid
    row_rad = grid.getItemPosition(grid.indexOf(gui.automatic_cyl_rad_spinBox))[0]
    assert grid.getItemPosition(grid.indexOf(spinbox))[0] == row_rad + 1
