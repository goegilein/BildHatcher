"""The eraser: draw / fill / replace remove pending colour overlays, never the image."""
import numpy as np
from PyQt6 import QtCore

from core import image_doc
from test_draw_modes import c, event, stroke  # noqa: F401  (c: fixture)
from test_overlay_tiles import on_screen
from test_round_pen import stroke_pixels

BLACK, RED, GREEN, BLUE = [0, 0, 0, 255], [255, 0, 0, 255], [0, 255, 0, 255], [0, 0, 255, 255]
NONE = [1, 2, 3, 4]  # in layer(): no overlay on this pixel


def present(c):
    return c.image_colorer._overlay_layer()[1]


def layer(c):
    colors, there = c.image_colorer._overlay_layer()
    colors[~there] = NONE
    return colors


def overlays_of_three_kinds(c):
    """A red stroke at the top, the green filled block, a transparent stroke at the bottom."""
    colorer = c.image_colorer
    c.gui.pen_width_spinbox.setValue(4)
    colorer.set_active_color(RED)
    stroke(c, (5, 5), (50, 5))
    colorer.set_active_color(GREEN)
    colorer.flood_fill_at(25, 20)
    colorer.set_active_color([0, 0, 0, 0])
    stroke(c, (5, 35), (50, 35))


def test_layer_is_what_gets_imprinted(c):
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
    items = list(c.data_handler.active_color_overlays)
    before, shown, image = layer(c), on_screen(c), c.data_handler.image_matrix.copy()
    expected = before.copy()
    for x, y in stroke_pixels(4, (25, 2), (25, 38)):
        if y < 40:
            expected[y, x] = NONE
    c.image_colorer.start_color_drawing(event(25, 2))
    c.image_colorer.drag_color_drawing(event(25, 38))
    live = on_screen(c)
    assert live[20, 25].tolist() == BLACK  # the image shows again while erasing
    c.image_colorer.stop_color_drawing(None)
    assert np.array_equal(layer(c), expected) and np.array_equal(on_screen(c), live)
    assert np.array_equal(c.data_handler.image_matrix, image)
    undo = c.data_handler.undo_manager
    undo.undo()
    assert c.data_handler.active_color_overlays == items
    assert np.array_equal(layer(c), before) and np.array_equal(on_screen(c), shown)
    undo.redo()
    assert np.array_equal(layer(c), expected) and np.array_equal(on_screen(c), live)
    undo.undo()
    undo.undo()  # the step before still works
    assert c.data_handler.active_color_overlays == items[:-1]


def test_erasing_nothing_is_no_step(c):
    overlays_of_three_kinds(c)
    items, steps = list(c.data_handler.active_color_overlays), len(c.data_handler.undo_manager.undo_stack)
    c.image_colorer.set_eraser()
    stroke(c, (55, 20))
    stroke(c, (-50, -50))
    c.image_colorer.flood_fill_at(55, 20)
    c.image_colorer.replace_color(event(55, 20))
    assert c.data_handler.active_color_overlays == items
    assert len(c.data_handler.undo_manager.undo_stack) == steps


def test_erased_overlays_are_gone_and_come_back_to_their_place(c):
    overlays_of_three_kinds(c)
    colorer = c.image_colorer
    colorer.set_active_color(BLUE)
    stroke(c, (22, 20), (27, 20))  # over the green block
    items, before = list(c.data_handler.active_color_overlays), on_screen(c)
    colorer.set_eraser()
    colorer.erase_overlays(np.all(layer(c) == GREEN, axis=2) | np.all(layer(c) == BLUE, axis=2), "some")
    colorer.flood_fill_at(10, 5)
    c.data_handler.undo_manager.undo()
    c.data_handler.undo_manager.undo()
    assert c.data_handler.active_color_overlays == items and np.array_equal(on_screen(c), before)
    colorer.erase_overlays(np.ones((40, 60), bool), "all")
    assert c.data_handler.active_color_overlays == [] and not c.gui.imprint_color_overlays_button.isEnabled()
    c.data_handler.undo_manager.undo()
    assert c.data_handler.active_color_overlays == items and np.array_equal(on_screen(c), before)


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


def test_fill_and_replace_stay_inside_the_clicked_mask(c):
    colorer = c.image_colorer
    mask = np.zeros((40, 60), np.uint8)
    mask[:20] = 1
    c.data_handler.masks_list.append(mask)
    colorer.set_active_color(RED)
    colorer.replace_color(event(25, 15))
    assert present(c)[10:20, 20:30].all() and present(c).sum() == 100
    colorer.replace_color(event(25, 25))
    assert present(c).sum() == 200
    colorer.set_eraser()
    colorer.replace_color(event(25, 15))
    assert not present(c)[10:20].any() and present(c)[20:30, 20:30].all()


def test_draw_modes_look_at_the_overlays(c):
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


def test_erasing_shown_contours_makes_them_ordinary_overlays(c):
    colorer = c.image_colorer
    c.gui.draw_contour_button.click()
    assert colorer.contours_visible and present(c).any()
    count = present(c).sum()
    colorer.set_eraser()
    c.gui.pen_width_spinbox.setValue(6)
    stroke(c, (20, 12), (20, 25))
    assert 0 < present(c).sum() < count
    assert not colorer.contours_visible and not c.gui.draw_contour_button.isChecked()


def test_eraser_is_chosen_like_a_colour(c):
    colorer = c.image_colorer
    colorer.set_active_color(RED)
    c.tools.trigger("eraser_color_button", from_key=False)
    assert colorer.eraser_on and c.gui.active_color_dislplay_edit.text() == "Erase"
    assert "eraser" in c.tools.indicator.toolTip()
    c.gui.toggle_draw_button.click()
    assert c.gui.image_canvas.viewport().cursor().hotSpot() == QtCore.QPoint(1, 24)
    colorer.set_active_color(BLUE)
    assert not colorer.eraser_on
