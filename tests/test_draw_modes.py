"""Draw modes "Only on" / "All but" one colour of the image, and the settings shown for Draw or Fill."""
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt6 import QtCore

import Brush
from test_characterization import load_image

WHITE, BLACK, RED, BLUE = [255, 255, 255, 255], [0, 0, 0, 255], [255, 0, 0, 255], [0, 0, 255, 255]


@pytest.fixture
def c(app_components):
    """White 40 x 60 image with a black block (x 20-29, y 10-29); clicks are given in image pixels."""
    image = np.full((40, 60, 4), WHITE, np.uint8)
    image[10:30, 20:30] = BLACK
    load_image(app_components, image)
    app_components.image_colorer._pixel_under = lambda event: event.pixel
    app_components.data_handler.canvas_to_image_coords = lambda x, y: (int(x), int(y))
    app_components.data_handler.undo_manager.clear()
    return app_components


def event(x, y):
    return SimpleNamespace(pixel=(x, y), position=lambda: QtCore.QPointF(x, y))


def stroke(c, *points):
    colorer = c.image_colorer
    colorer.start_color_drawing(event(*points[0]))
    for p in points[1:]:
        colorer.drag_color_drawing(event(*p))
    colorer.stop_color_drawing(event(*points[-1]))


@pytest.mark.parametrize("mode", ["Only on", "All but"])
def test_draw_modes_look_at_the_image(c, mode):
    colorer, image = c.image_colorer, c.data_handler.image_matrix.copy()
    c.gui.pen_width_spinbox.setValue(5)
    colorer.set_active_color(BLACK)
    stroke(c, (2, 20), (10, 20))  # an overlay in the limit colour: does not count
    c.gui.draw_mode_combobox.setCurrentText(mode)
    colorer.draw_limit_picker.set_color(BLACK)
    colorer.set_active_color(RED)
    stroke(c, (-3, 20), (25, 12), (62, 38))  # begins and ends outside the image
    plain = Brush.Stroke(5, (-3, 20))
    plain.line_to((25, 12))
    plain.line_to((62, 38))
    covered = np.zeros((40, 60), bool)
    for x, y in plain.pixels():
        if 0 <= x < 60 and 0 <= y < 40:
            covered[y, x] = True
    black = np.all(image == BLACK, axis=2)
    colorer.imprint_color_overlays()
    painted = np.all(c.data_handler.image_matrix == RED, axis=2)
    assert painted.any() and np.array_equal(painted, covered & (black if mode == "Only on" else ~black))


def test_without_a_pixel_to_paint_there_is_no_overlay(c):
    c.gui.draw_mode_combobox.setCurrentText("Only on")
    c.image_colorer.draw_limit_picker.set_color(BLUE)
    stroke(c, (5, 5), (30, 20))
    assert c.data_handler.active_color_overlays == [] and not c.data_handler.undo_manager.undo_stack


def test_only_the_image_under_the_pen_is_compared(c):
    """Comparing the whole image at every stroke made drawing hang on large images."""
    sizes = []
    c.gui.draw_mode_combobox.setCurrentText("All but")
    allowed = c.image_colorer._draw_filter()
    pen = Brush.Stroke(3, (10, 10), lambda x, y, w, h: sizes.append((w, h)) or allowed(x, y, w, h))
    pen.line_to((14, 10))
    assert sizes == [(3, 3), (6, 3)]


def test_limit_colour_is_picked_from_the_image(c):
    colorer = c.image_colorer
    colorer.draw_limit_picker.choose("Image")
    assert colorer.limit_color_choose_on
    colorer.draw_limit_picker.set_color(RED)
    colorer.choose_limit_color(event(5, 5))
    assert not colorer.limit_color_choose_on and colorer.draw_limit_picker.color == WHITE


def test_settings_follow_the_tool_and_stay(c):
    gui, colorer = c.gui, c.image_colorer
    stack = gui.tool_options_stack
    gui.flood_fill_button.click()
    assert stack.currentWidget() is gui.fill_options_page
    gui.flood_fill_button.click()  # tool off
    gui.replace_color_button.click()
    assert stack.currentWidget() is gui.fill_options_page
    gui.toggle_draw_button.click()
    assert stack.currentWidget() is gui.draw_options_page
    gui.draw_mode_combobox.setCurrentText("All but")
    colorer.draw_limit_picker.set_color(RED)
    colorer.fill_limit_picker.set_color(BLUE)
    assert colorer.draw_limit_picker.color == RED  # one each
    assert not colorer.draw_limit_picker.isHidden()
    gui.draw_mode_combobox.setCurrentText("Regular")
    assert colorer.draw_limit_picker.isHidden()
