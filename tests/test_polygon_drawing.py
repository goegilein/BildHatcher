"""Polygon drawing for colour masks (Masks) and hatch masks (Clustering), the same way in both: click the corners;
a click on the first corner, a double click or a right click closes it; Backspace takes the last corner back."""
import numpy as np
import pytest
from PyQt6 import QtCore, QtWidgets
from PyQt6.QtTest import QTest

from test_masks import masked  # noqa: F401 (fixture)
from test_smart_hatching import _at, _show, spots  # noqa: F401 (fixture)

LEFT, RIGHT = QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.MouseButton.RightButton
NONE = QtCore.Qt.KeyboardModifier.NoModifier


def _pixel(c, x, y):
    gui = c.gui
    return gui.image_canvas.mapFromScene(gui.image_item.mapToScene(QtCore.QPointF(x + 0.5, y + 0.5)))


def _backspace(c):
    gui = c.gui
    gui.activateWindow()
    gui.image_canvas.viewport().setFocus()
    QtWidgets.QApplication.processEvents()
    QTest.keyClick(gui.image_canvas.viewport(), QtCore.Qt.Key.Key_Backspace)
    QtWidgets.QApplication.processEvents()


def _start_mask_polygon(c):
    c.gui.polygon_mask_button.click()
    assert c.image_colorer.mask_drawing_on and c.image_colorer.mask_shape_mode == "polygon"


def _mask_polygon_done(c, corners):
    colorer = c.image_colorer
    info = c.data_handler.mask_info[-1]
    assert info['type'] == 'polygon' and info['coords'] == corners
    assert not colorer.mask_drawing_on and not c.gui.polygon_mask_button.isChecked()  # the tool ends
    assert colorer.polygon_preview_item is None and colorer.polygon_points == []


CORNERS = [(5, 5), (25, 5), (15, 30)]


@pytest.mark.parametrize("close", ["first corner", "right click", "double click"])
def test_mask_polygon_closes_like_the_hatch_masks(masked, close):  # noqa: F811
    c = masked
    viewport = c.gui.image_canvas.viewport()
    _start_mask_polygon(c)
    for point in CORNERS:
        QTest.mouseClick(viewport, LEFT, NONE, _pixel(c, *point))
    if close == "first corner":
        QTest.mouseClick(viewport, LEFT, NONE, _pixel(c, *CORNERS[0]))
    elif close == "right click":
        QTest.mouseClick(viewport, RIGHT, NONE, _pixel(c, 40, 20))   # anywhere
    else:
        QTest.mouseDClick(viewport, LEFT, NONE, _pixel(c, *CORNERS[-1]))
    _mask_polygon_done(c, CORNERS)
    mask = c.data_handler.masks_list[-1]
    assert mask[15, 15] == 1 and mask[35, 50] == 0


def test_mask_polygon_preview_follows_the_mouse_and_backspace(masked):  # noqa: F811
    c = masked
    colorer = c.image_colorer
    viewport = c.gui.image_canvas.viewport()
    _start_mask_polygon(c)
    for point in CORNERS[:2]:
        QTest.mouseClick(viewport, LEFT, NONE, _pixel(c, *point))
    QTest.mouseMove(viewport, _pixel(c, 40, 30))
    preview = colorer.polygon_preview_item
    assert preview is not None and preview.path().elementCount() == 3     # two corners and the mouse
    end = preview.path().elementAt(2)
    assert c.gui.image_item.mapFromScene(QtCore.QPointF(end.x, end.y)) == QtCore.QPointF(40, 30)
    _backspace(c)
    assert colorer.polygon_points == [CORNERS[0]] and colorer.mask_drawing_on
    for point in CORNERS[1:]:
        QTest.mouseClick(viewport, LEFT, NONE, _pixel(c, *point))
    QTest.mouseClick(viewport, RIGHT, NONE, _pixel(c, 40, 20))
    _mask_polygon_done(c, CORNERS)


def test_mask_polygon_with_two_corners_is_dropped(masked):  # noqa: F811
    c = masked
    viewport = c.gui.image_canvas.viewport()
    _start_mask_polygon(c)
    for point in CORNERS[:2]:
        QTest.mouseClick(viewport, LEFT, NONE, _pixel(c, *point))
    QTest.mouseClick(viewport, RIGHT, NONE, _pixel(c, 40, 20))
    assert not c.data_handler.mask_info and not c.gui.polygon_mask_button.isChecked()


def test_backspace_takes_back_the_last_hatch_mask_corner(spots):  # noqa: F811
    c, gui = spots, spots.gui
    m = c.clustering
    _show(c)
    viewport = gui.image_canvas.viewport()
    gui.cluster_shape_buttons["polygon"].click()
    for point in ((100, 20), (140, 20), (130, 70)):
        QTest.mouseClick(viewport, LEFT, NONE, _at(c, *point))
    _backspace(c)                                         # (130, 70) taken back
    assert m._polygon == [(100, 20), (140, 20)] and m.draw_shape == "polygon"
    QTest.mouseClick(viewport, LEFT, NONE, _at(c, 120, 50))
    QTest.mouseClick(viewport, RIGHT, NONE, _at(c, 10, 10))
    assert m.masks()[-1]["points"] == [(100, 20), (140, 20), (120, 50)] and m.draw_shape is None
    gui.hide()


def test_backspace_without_a_polygon_does_nothing(masked):  # noqa: F811
    c = masked
    assert c.polygon_backspace.remove_last_point() is None
    np.testing.assert_equal(len(c.data_handler.mask_info), 0)
