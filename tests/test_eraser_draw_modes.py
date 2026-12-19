"""The eraser (draw / fill / replace remove pending colour overlays, never the image), the draw modes
"Only on" / "All but" and the settings shown for Draw or Fill."""
from types import SimpleNamespace

import numpy as np
import pytest
from PyQt6 import QtCore

import Brush
from core import image_doc
from test_characterization import load_image

WHITE, BLACK, RED, GREEN, BLUE = ([255, 255, 255, 255], [0, 0, 0, 255], [255, 0, 0, 255], [0, 255, 0, 255],
                                  [0, 0, 255, 255])


@pytest.fixture
def c(app_components):
    """White 40 x 60 image with a black block (x 20-29, y 10-29); clicks are given in image pixels."""
    image = np.full((40, 60, 4), WHITE, np.uint8)
    image[10:30, 20:30] = BLACK
    load_image(app_components, image)
    colorer = app_components.image_colorer
    colorer._pixel_under = lambda event: event.pixel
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


def layer(c):
    return c.image_colorer._overlay_layer()


def present(c):
    return layer(c)[..., 3] != c.image_colorer.NO_OVERLAY


def overlays_of_three_kinds(c):
    """Red strokes at the top, a green filled block, a transparent stroke at the bottom."""
    colorer = c.image_colorer
    c.gui.pen_width_spinbox.setValue(4)
    colorer.set_active_color(RED)
    stroke(c, (5, 5), (50, 5))
    colorer.set_active_color(GREEN)
    colorer.flood_fill_at(25, 20)
    colorer.set_active_color([0, 0, 0, 0])
    stroke(c, (5, 35), (50, 35))


def test_layer_shows_the_overlays_as_they_get_imprinted(c):
    overlays_of_three_kinds(c)
    c.image_colorer.set_active_color(BLUE)
    stroke(c, (25, 2), (25, 38))  # across all of them
    seen = layer(c)
    assert seen[5, 10].tolist() == RED and seen[20, 22].tolist() == GREEN and seen[35, 25].tolist() == BLUE
    assert seen[35, 10].tolist() == list(image_doc.TRANSPARENT)
    expected = c.data_handler.image_matrix.copy()
    expected[present(c)] = seen[present(c)]
    c.image_colorer.imprint_color_overlays()
    assert np.array_equal(c.data_handler.image_matrix, expected)


def test_erasing_with_the_pen(c):
    overlays_of_three_kinds(c)
    c.image_colorer.set_eraser()
    items, before, image = list(c.data_handler.active_color_overlays), layer(c), c.data_handler.image_matrix.copy()
    stroke(c, (25, 2), (25, 38))
    gone = Brush.Stroke(4, (25, 2))
    gone.line_to((25, 38))
    expected = before.copy()
    expected[Brush.region_mask(gone.region, 40, 60)] = c.image_colorer.NO_OVERLAY
    assert np.array_equal(layer(c), expected)
    assert np.array_equal(c.data_handler.image_matrix, image)
    undo = c.data_handler.undo_manager
    undo.undo()
    assert c.data_handler.active_color_overlays == items and np.array_equal(layer(c), before)
    assert all(i.scene() is not None and i.parentItem() is not None for i in items)
    undo.redo()
    assert np.array_equal(layer(c), expected)
    undo.undo()
    undo.undo()  # the step before still works
    assert c.data_handler.active_color_overlays == items[:-1]


def test_preview_while_erasing_is_the_result(c):
    c.image_colorer.set_active_color(RED)
    c.image_colorer.flood_fill_at(25, 20)  # fully opaque pixmap: clearing must not turn black
    c.image_colorer.set_eraser()
    c.image_colorer.start_color_drawing(event(22, 12))
    c.image_colorer.drag_color_drawing(event(27, 25))
    preview = layer(c)
    c.image_colorer.set_single_toggle_state('')  # tool switched off while drawing: the stroke is finished
    assert c.image_colorer.stroke is None and not preview[12, 22].tolist() == RED
    assert np.array_equal(layer(c), preview)
    assert len(c.data_handler.active_color_overlays) == 1


def test_erasing_nothing_is_no_step(c):
    overlays_of_three_kinds(c)
    items, steps = list(c.data_handler.active_color_overlays), len(c.data_handler.undo_manager.undo_stack)
    c.image_colorer.set_eraser()
    stroke(c, (55, 20))
    c.image_colorer.flood_fill_at(55, 20)
    c.image_colorer.replace_color(event(55, 20))
    assert c.data_handler.active_color_overlays == items
    assert len(c.data_handler.undo_manager.undo_stack) == steps


def test_everything_erased_leaves_nothing_to_imprint(c):
    c.image_colorer.set_active_color(RED)
    c.image_colorer.flood_fill_at(25, 20)
    c.image_colorer.set_eraser()
    c.image_colorer.flood_fill_at(25, 20)
    assert c.data_handler.active_color_overlays == [] and not c.gui.imprint_color_overlays_button.isEnabled()


def test_erasing_with_fill_and_replace(c):
    c.gui.pen_width_spinbox.setValue(1)
    colorer = c.image_colorer
    colorer.set_active_color(RED)
    stroke(c, (2, 2), (10, 2))
    stroke(c, (2, 8), (10, 8))
    colorer.set_active_color(BLUE)
    stroke(c, (11, 2), (15, 2))
    colorer.set_eraser()
    before = layer(c)
    colorer.flood_fill_at(5, 2)  # the connected red area only
    seen = present(c)
    assert not seen[2, 2:11].any() and seen[2, 11:16].all() and seen[8, 2:11].all()
    c.data_handler.undo_manager.undo()
    colorer.replace_color(event(5, 2))  # everything red
    seen = present(c)
    assert not seen[2, 2:11].any() and seen[2, 11:16].all() and not seen[8].any()
    c.data_handler.undo_manager.undo()
    assert np.array_equal(layer(c), before)
    colorer.fill_limit_picker.set_color(BLUE)  # the limit colour is one of the overlays
    colorer.flood_fill_at(5, 2, "To Color")
    assert present(c)[2, 11:16].all() and not present(c)[2, :11].any()


def test_erasing_stays_inside_the_clicked_mask(c):
    colorer = c.image_colorer
    colorer.set_active_color(RED)
    colorer.flood_fill_at(25, 20)
    mask = np.zeros((40, 60), np.uint8)
    mask[:20] = 1
    c.data_handler.masks_list.append(mask)
    colorer.set_eraser()
    colorer.replace_color(event(25, 15))
    assert not present(c)[10:20].any() and present(c)[20:30, 20:30].all()


@pytest.mark.parametrize("mode", ["Only on", "All but"])
def test_draw_modes_look_at_the_image(c, mode):
    colorer = c.image_colorer
    c.gui.pen_width_spinbox.setValue(5)
    colorer.set_active_color(BLACK)
    stroke(c, (2, 20), (10, 20))  # an overlay in the limit colour: does not count
    c.gui.draw_mode_combobox.setCurrentText(mode)
    colorer.draw_limit_picker.set_color(BLACK)
    colorer.set_active_color(RED)
    stroke(c, (0, 20), (59, 20))
    plain = Brush.Stroke(5, (0, 20))
    plain.line_to((59, 20))
    black = np.all(c.data_handler.image_matrix == BLACK, axis=2)
    expected = Brush.region_mask(plain.region, 40, 60) & (black if mode == "Only on" else ~black)
    assert np.array_equal(np.all(layer(c) == RED, axis=2), expected)


def test_only_on_without_a_hit_leaves_no_overlay(c):
    c.gui.draw_mode_combobox.setCurrentText("Only on")
    c.image_colorer.draw_limit_picker.set_color(BLUE)
    stroke(c, (5, 5), (30, 20))
    assert c.data_handler.active_color_overlays == []
    assert not c.data_handler.undo_manager.undo_stack


def test_eraser_with_draw_mode_looks_at_the_overlays(c):
    overlays_of_three_kinds(c)
    colorer = c.image_colorer
    c.gui.draw_mode_combobox.setCurrentText("Only on")
    colorer.set_eraser()
    colorer.start_limit_color_pick(colorer.draw_limit_picker)
    colorer.choose_limit_color(event(55, 20))
    assert colorer.limit_color_choose_on  # no overlay there: keeps waiting
    colorer.choose_limit_color(event(25, 20))
    assert not colorer.limit_color_choose_on and colorer.draw_limit_picker.color == GREEN
    stroke(c, (25, 2), (25, 38))
    assert present(c)[5, 25] and present(c)[35, 25] and not present(c)[10:30, 25].any()


def test_settings_follow_the_tool_and_stay(c):
    gui, colorer = c.gui, c.image_colorer
    stack = gui.tool_options_stack

    def marked():
        return [b for b in (gui.toggle_draw_button, gui.flood_fill_button) if b.property("optionsShown")]
    gui.flood_fill_button.click()
    assert stack.currentWidget() is gui.fill_options_page and marked() == [gui.flood_fill_button]
    gui.flood_fill_button.click()  # tool off
    gui.replace_color_button.click()
    assert stack.currentWidget() is gui.fill_options_page and marked() == [gui.flood_fill_button]
    gui.toggle_draw_button.click()
    assert stack.currentWidget() is gui.draw_options_page and marked() == [gui.toggle_draw_button]
    gui.draw_mode_combobox.setCurrentText("All but")
    gui.flood_fill_mode_combobox.setCurrentText("To Color")
    colorer.draw_limit_picker.set_color(RED)
    colorer.fill_limit_picker.set_color(GREEN)
    assert colorer.draw_limit_picker.color == RED  # one each
    assert not colorer.draw_limit_picker.isHidden()
    gui.draw_mode_combobox.setCurrentText("Regular")
    assert colorer.draw_limit_picker.isHidden()


def test_eraser_is_chosen_like_a_colour(c):
    colorer = c.image_colorer
    colorer.set_active_color(RED)
    c.tools.trigger("eraser_color_button", from_key=False)
    assert colorer.eraser_on and c.gui.active_color_dislplay_edit.text() == "Erase"
    assert "eraser" in c.tools.indicator.toolTip()
    colorer.set_active_color(BLUE)
    assert not colorer.eraser_on
