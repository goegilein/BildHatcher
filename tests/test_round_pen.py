"""The colour pen is round (Brush): its tip, strokes, the canvas preview and the imprint paint the same pixels."""
import numpy as np
import pytest
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtTest import QTest

import Brush
from test_characterization import load_image


def stroke_pixels(width, *points):
    """Reference: the pen tip stamped on every pixel of the line through `points`, as a set of (x, y)."""
    tip = [(int(x) - Brush.offset(width), int(y) - Brush.offset(width)) for y, x in np.argwhere(Brush.disc(width))]
    line = list(points[:1])
    for a, b in zip(points, points[1:]):
        line += Brush.line_pixels(a, b)
    return {(x + dx, y + dy) for x, y in line for dx, dy in tip}


def _rows(mask):
    return ["".join("#" if v else "." for v in row) for row in mask]


def test_pen_tip_is_as_round_as_pixels_allow():
    assert _rows(Brush.disc(1)) == ["#"]
    assert _rows(Brush.disc(2)) == ["##", "##"]
    assert _rows(Brush.disc(3)) == [".#.", "###", ".#."]
    assert _rows(Brush.disc(5)) == [".###.", "#####", "#####", "#####", ".###."]
    assert _rows(Brush.disc(7)) == ["..###..", ".#####.", "#######", "#######", "#######", ".#####.", "..###.."]
    for width in range(1, 30):
        mask = Brush.disc(width)
        assert mask.shape == (width, width)
        assert np.array_equal(mask, mask[::-1]) and np.array_equal(mask, mask[:, ::-1])  # symmetric
        assert np.array_equal(mask, mask.T)
        assert mask[width // 2].all() and mask[:, width // 2].all()  # full width through the middle
        if width >= 3:
            assert not mask[0, 0]  # no square corners


def test_stroke_is_the_disc_along_the_line():
    x, y, mask = Brush.segment_mask(Brush.line_pixels((5, 5), (9, 5)), 3)
    expected = set()
    for px in range(5, 10):
        expected |= {(px + dx, 5 + dy) for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1))}
    assert {(int(i) + x, int(j) + y) for j, i in np.argwhere(mask)} == expected == stroke_pixels(3, (5, 5), (9, 5))
    assert Brush.line_pixels((0, 0), (3, 1)) == [(0, 0), (1, 0), (2, 1), (3, 1)]


def _drag(c, points):
    gui = c.gui
    viewport = gui.image_canvas.viewport()

    def at(p):
        return gui.image_canvas.mapFromScene(gui.image_item.mapToScene(QtCore.QPointF(p[0] + 0.5, p[1] + 0.5)))
    QTest.mousePress(viewport, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier, at(points[0]))
    for p in points[1:]:
        move = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(at(p)),
                                 QtCore.QPointF(viewport.mapToGlobal(at(p))), QtCore.Qt.MouseButton.NoButton,
                                 QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier)
        QtWidgets.QApplication.sendEvent(viewport, move)
    QTest.mouseRelease(viewport, QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier,
                       at(points[-1]))


@pytest.mark.parametrize("width", [1, 4, 7])
def test_drawn_and_imprinted_pixels_are_the_round_stroke(app_components, width):
    c, gui = app_components, app_components.gui
    load_image(c, np.full((40, 60, 4), (255, 255, 255, 255), np.uint8))
    gui.resize(1000, 700)
    gui.show()
    QtWidgets.QApplication.processEvents()
    gui.image_canvas.resetTransform()
    gui.image_canvas.scale(12, 12)
    gui.image_canvas.centerOn(gui.image_item.mapToScene(QtCore.QPointF(30, 20)))
    QtWidgets.QApplication.processEvents()
    c.image_colorer.set_active_color([0, 0, 0, 255])
    gui.pen_width_spinbox.setValue(width)
    gui.toggle_draw_button.click()
    _drag(c, [(20, 20), (24, 21), (30, 24)])
    assert len(c.data_handler.active_color_overlays) == 1
    c.image_colorer.imprint_color_overlays()
    painted = c.gui.image_item.pixmap().toImage()
    before = QtGui.QColor(255, 255, 255)
    changed = {(x, y) for y in range(40) for x in range(60) if painted.pixelColor(x, y) != before}
    assert changed == stroke_pixels(width, (20, 20), (24, 21), (30, 24))
    gui.hide()


def test_a_click_paints_a_dot(app_components):
    c, gui = app_components, app_components.gui
    load_image(c, np.full((30, 30, 4), (255, 255, 255, 255), np.uint8))
    gui.resize(900, 700)
    gui.show()
    QtWidgets.QApplication.processEvents()
    c.image_colorer.set_active_color([0, 0, 0, 255])
    gui.pen_width_spinbox.setValue(5)
    gui.toggle_draw_button.click()
    _drag(c, [(15, 15)])
    assert len(c.data_handler.active_color_overlays) == 1
    c.image_colorer.imprint_color_overlays()
    painted = c.gui.image_item.pixmap().toImage()
    changed = {(x, y) for y in range(30) for x in range(30) if painted.pixelColor(x, y) != QtGui.QColor(255, 255, 255)}
    assert changed == stroke_pixels(5, (15, 15)) and len(changed) == 21
    gui.hide()
