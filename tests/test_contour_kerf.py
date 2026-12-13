"""Contour offset by half the kerf: outlines grow, holes shrink, the cut edge lies on the shape edge."""
import dataclasses

import cv2
import numpy as np
import pytest

from core import contours as contour_tools, machine
from core.toolpath import MOVE_BURN, MOVE_TRAVEL
from test_characterization import load_image


def _square_with_hole():
    mask = np.zeros((60, 60), bool)
    mask[10:50, 10:50] = True   # shape pixels 10..49: edges at 9.5 / 49.5
    mask[25:35, 25:35] = False  # hole pixels 25..34: edges at 24.5 / 34.5
    return mask


def test_outline_grows_and_hole_shrinks():
    contours = contour_tools.shape_contours(_square_with_hole())
    out = contour_tools.offset_contours(contours, 2.5)
    assert len(out) == 2
    outer, hole = sorted(out, key=lambda c: -np.ptp(c[:, 0]))
    assert outer.min(axis=0) == pytest.approx([7.5, 7.5]) and outer.max(axis=0) == pytest.approx([51.5, 51.5])
    assert hole.min(axis=0) == pytest.approx([26.5, 26.5]) and hole.max(axis=0) == pytest.approx([32.5, 32.5])
    # round corners: the outer corner lies 2.5 px from the original corner point (10, 10)
    distances = np.hypot(*(outer - [10, 10]).T)
    assert distances.min() == pytest.approx(2.5, abs=0.06)


def test_zero_offset_keeps_the_contours_and_small_holes_vanish():
    contours = contour_tools.shape_contours(_square_with_hole())
    same = contour_tools.offset_contours(contours, 0)
    assert [c.tolist() for c in same] == [np.asarray(c).reshape(-1, 2).tolist() for c in contours]
    mask = _square_with_hole()
    mask[25:35, 25:35] = True
    mask[29:31, 29:31] = False  # a 2 x 2 px hole: smaller than the pen, nothing to cut
    assert len(contour_tools.offset_contours(contour_tools.shape_contours(mask), 2)) == 1


def test_a_traced_line_becomes_a_band_around_it():
    edges = np.zeros((40, 40), np.uint8)
    cv2.line(edges, (5, 5), (30, 5), 1)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    (band,) = contour_tools.offset_contours(contours, 1)
    assert band[:, 1].min() == pytest.approx(4) and band[:, 1].max() == pytest.approx(6)
    assert band[:, 0].min() == pytest.approx(4, abs=0.05) and band[:, 0].max() == pytest.approx(31, abs=0.05)


def _contour_toolpath(c, kerf_mm):
    image = np.zeros((60, 60, 4), np.uint8)
    image[_square_with_hole()] = (0, 0, 0, 255)
    load_image(c, image)
    c.data_handler.contours_list = [contour.squeeze().tolist()
                                    for contour in contour_tools.shape_contours(_square_with_hole())]
    c.gui.contour_kerf_spinbox.setValue(kerf_mm)
    c.image_hatcher.contour_from_image()
    return c.data_handler.hatch_data


def test_contour_toolpath_with_kerf(app_components):
    c = app_components
    plain = _contour_toolpath(c, 0.0)
    ppm = c.data_handler.pixel_per_mm
    kerf = 0.4
    cut = _contour_toolpath(c, kerf)
    assert cut.settings == {"kerf (mm)": kerf}
    (plain_layer,), (cut_layer,) = plain.blocks[0].data, cut.blocks[0].data
    assert len(cut_layer.polylines) == 2
    for line in cut_layer.polylines:
        assert line[0, 3] == MOVE_TRAVEL and (line[1:, 3] == MOVE_BURN).all()
        assert np.allclose(line[0, :3], line[-1, :3])  # closed
    width = lambda layer: max(np.ptp(line[:, 0]) for line in layer.polylines)
    # outer outline: pixel centres 10..49 -> pixel edges 9.5..49.5 -> plus half the kerf on both sides
    assert width(plain_layer) == pytest.approx(39 / ppm)
    assert width(cut_layer) == pytest.approx(40 / ppm + kerf, abs=1e-3)


def test_kerf_default_comes_from_the_machine_profile(app_components):
    c = app_components
    profiles = c.parser.profiles
    name = c.data_handler.machine_profile.name
    original = profiles[name]
    profiles[name] = dataclasses.replace(original, kerf_width=0.12, path=None)  # in memory only: not re-read
    try:
        c.parser.set_machine_profile(name)
        assert c.gui.contour_kerf_spinbox.value() == pytest.approx(0.12)
    finally:
        profiles[name] = original
        c.parser.set_machine_profile(name)
    assert c.gui.contour_kerf_spinbox.value() == original.kerf_width
    assert machine.MachineProfile(name="x").kerf_width == 0.0
