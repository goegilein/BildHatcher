"""Undo / redo: every user action is exactly one step.

Imprint: undo restores the image and puts the overlays back as they were (pending, at their place and size).
Bug: the overlays were put back into the scene without their parent (the image item, scaled by the pixel size):
they showed up hugely enlarged, and only a second undo removed them.
Colour masks: adding, pasting, editing and deleting are undo steps; deleting a lifted mask drops
it with its floating pixels (no imprint) in one step."""
import numpy as np
import pytest
from PyQt6 import QtCore

from test_characterization import load_image
from test_masks import _draw_rect_mask, masked  # noqa: F401  (fixture)

RED = (200, 30, 30, 255)
BLUE = [0, 0, 255, 255]


def _undo(c):
    return c.data_handler.undo_manager


def _scaled_image(c):
    load_image(c, np.full((30, 40, 4), RED, np.uint8), ppm=2)  # display scale far from 1
    assert abs(c.gui.image_item.scale() - 1) > 0.3


@pytest.mark.parametrize("make", ["fill", "replace", "several"])
def test_undoing_an_imprint_is_one_step_and_restores_the_overlays_as_they_were(app_components, make):
    c = app_components
    _scaled_image(c)
    colorer = c.image_colorer
    colorer.set_active_color(BLUE)
    if make == "fill":
        colorer.flood_fill_at(5, 5)
    elif make == "replace":
        mask = np.zeros((30, 40), bool)
        mask[:] = True
        item = colorer._create_overlay_from_mask(mask)
        c.data_handler.active_color_overlays.append(item)
    else:  # several overlays imprinted at once
        for x0 in (0, 10, 20):
            mask = np.zeros((30, 40), bool)
            mask[2:8, x0:x0 + 5] = True
            c.data_handler.active_color_overlays.append(colorer._create_overlay_from_mask(mask))
    items = list(c.data_handler.active_color_overlays)
    geometry = [(item.parentItem(), item.sceneBoundingRect()) for item in items]
    before = c.data_handler.image_matrix.copy()
    colorer.imprint_color_overlays()
    imprinted = c.data_handler.image_matrix.copy()
    assert not c.data_handler.active_color_overlays and not np.array_equal(imprinted, before)
    steps = len(_undo(c).undo_stack)
    _undo(c).undo()  # ONE undo: the image as before, the overlays pending again, exactly where they were
    assert len(_undo(c).undo_stack) == steps - 1
    assert np.array_equal(c.data_handler.image_matrix, before)
    assert c.data_handler.active_color_overlays == items
    assert [(item.parentItem(), item.sceneBoundingRect()) for item in items] == geometry
    _undo(c).redo()
    assert np.array_equal(c.data_handler.image_matrix, imprinted) and not c.data_handler.active_color_overlays
    _undo(c).undo()  # redo / undo again keeps the parent
    assert [(item.parentItem(), item.sceneBoundingRect()) for item in items] == geometry


def test_undo_of_fill_after_undoing_the_imprint_removes_the_fill(app_components):
    c = app_components
    _scaled_image(c)
    colorer = c.image_colorer
    colorer.set_active_color(BLUE)
    colorer.flood_fill_at(5, 5)
    colorer.imprint_color_overlays()
    _undo(c).undo()  # imprint
    _undo(c).undo()  # fill
    assert not c.data_handler.active_color_overlays
    assert all(item.scene() is None for item in c.gui.image_scene.items()
               if getattr(item, "erases", None) is not None and item is not c.gui.image_item)


# --- colour masks ---
def _states(c):
    return [(info['type'], info['coords']) for info in c.data_handler.mask_info]


def test_adding_and_deleting_masks_are_undo_steps(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    _draw_rect_mask(c, 30, 5, 40, 15)
    assert _states(c) == [('rectangle', (10, 10, 19, 19)), ('rectangle', (30, 5, 40, 15))]
    _undo(c).undo()
    assert _states(c) == [('rectangle', (10, 10, 19, 19))]
    assert len(c.data_handler.mask_overlays) == 1 and gui.masks_list_widget.count() == 1
    assert len([i for i in gui.image_scene.items() if i in c.data_handler.mask_overlays]) == 1
    _undo(c).redo()
    assert len(_states(c)) == 2 and c.data_handler.mask_overlays[1].scene() is gui.image_scene
    assert np.count_nonzero(c.data_handler.masks_list[1]) == 11 * 11
    gui.masks_list_widget.setCurrentRow(0)
    c.image_colorer.delete_selected_mask()
    assert _states(c) == [('rectangle', (30, 5, 40, 15))]
    _undo(c).undo()
    assert _states(c) == [('rectangle', (10, 10, 19, 19)), ('rectangle', (30, 5, 40, 15))]
    assert np.count_nonzero(c.data_handler.masks_list[0]) == 100


def test_deleting_a_lifted_mask_drops_it_without_imprint(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    gui.move_masked_area_button.click()  # lifted: the block is cut out of the image
    lifted_image = c.data_handler.image_matrix.copy()
    pixels = c.data_handler.mask_info[0]['lift']['pixels']
    steps = len(_undo(c).undo_stack)
    c.image_colorer.delete_selected_mask()  # not imprinted: the floating pixels are gone
    assert len(_undo(c).undo_stack) == steps + 1  # one step
    assert not c.data_handler.mask_info and pixels.scene() is None
    assert np.array_equal(c.data_handler.image_matrix, lifted_image)  # the hole stays
    _undo(c).undo()
    assert c.image_colorer.is_lifted(0) and np.array_equal(c.data_handler.image_matrix, lifted_image)
    _undo(c).undo()  # the lift
    assert not c.image_colorer.is_lifted(0) and c.data_handler.image_matrix[14, 14, 3] == 255


def test_deleting_all_masks_drops_lifted_ones_without_imprint(masked, monkeypatch):
    from PyQt6 import QtWidgets
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    gui.move_masked_area_button.click()
    lifted_image = c.data_handler.image_matrix.copy()
    monkeypatch.setattr(QtWidgets.QMessageBox, "question",
                        staticmethod(lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes))
    c.image_colorer.delete_all_masks()
    assert not c.data_handler.mask_info
    assert np.array_equal(c.data_handler.image_matrix, lifted_image)
    _undo(c).undo()
    assert c.image_colorer.is_lifted(0)


def test_editing_a_mask_with_its_handles_is_an_undo_step(masked):
    c = masked
    colorer = c.image_colorer
    _draw_rect_mask(c, 10, 10, 19, 19)
    colorer.mask_edit_mode = True
    colorer.show_edit_handles_for_selected()
    overlay = c.data_handler.mask_overlays[0]
    rect = overlay.rect()
    rect.setRight(rect.right() + 5 * (rect.width() / 10))  # 5 pixels wider
    overlay.setRect(rect)
    colorer.dragging_handle = next(h for h in colorer.edit_handles if getattr(h, "handle_type", None) == "rm")
    from test_masks import _mouse
    colorer.finish_drag_edit_handle(_mouse(c, QtCore.QEvent.Type.MouseButtonRelease, 24, 14))
    edited = _states(c)
    assert edited != [('rectangle', (10, 10, 19, 19))]
    _undo(c).undo()
    assert _states(c) == [('rectangle', (10, 10, 19, 19))] and np.count_nonzero(c.data_handler.masks_list[0]) == 100
    _undo(c).redo()
    assert _states(c) == edited


def test_undo_group_makes_one_step(app_components):
    from UndoRedo import Action
    manager = app_components.data_handler.undo_manager
    log = []

    class Step(Action):
        def __init__(self, name):
            super().__init__(name)
            self.name = name

        def undo(self):
            log.append(f"undo {self.name}")

        def redo(self):
            log.append(f"redo {self.name}")
    steps = len(manager.undo_stack)
    with manager.group("Both"):
        manager.push_action(Step("a"))
        with manager.group("Inner"):
            manager.push_action(Step("b"))
    assert len(manager.undo_stack) == steps + 1 and manager.undo_stack[-1].description == "Both"
    manager.undo()
    manager.redo()
    assert log == ["undo b", "undo a", "redo a", "redo b"]


# --- moving a mask that is not lifted: only the mask moves ---
def test_dragging_a_mask_moves_only_the_mask(masked):
    from test_masks import _drag
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    image = c.data_handler.image_matrix.copy()
    _drag(c, (14, 14), (24, 17))  # no tool on: drag the mask 10 px right, 3 px down
    assert _states(c) == [('rectangle', (20, 13, 29, 22))]
    mask = c.data_handler.masks_list[0]
    ys, xs = np.nonzero(mask == 1)
    assert (xs.min(), ys.min(), xs.max(), ys.max()) == (20, 13, 29, 22) and len(xs) == 100
    assert np.array_equal(c.data_handler.image_matrix, image)  # the image is unchanged
    assert c.data_handler.mask_overlays[0].pos() == QtCore.QPointF(0, 0)  # the frame: drawn at the new coords
    assert not c.image_colorer.is_lifted(0) and gui.masks_list_widget.currentRow() == 0
    _undo(c).undo()
    assert _states(c) == [('rectangle', (10, 10, 19, 19))]
    _undo(c).redo()
    assert _states(c) == [('rectangle', (20, 13, 29, 22))]


def test_a_click_without_drag_only_selects(masked):
    from test_masks import _drag
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    _draw_rect_mask(c, 30, 5, 40, 15)
    steps = len(_undo(c).undo_stack)
    _drag(c, (14, 14), (14, 14))
    assert gui.masks_list_widget.currentRow() == 0 and len(_undo(c).undo_stack) == steps
    assert _states(c)[0] == ('rectangle', (10, 10, 19, 19))


def test_edit_button_is_off_for_a_lifted_mask(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    _draw_rect_mask(c, 30, 5, 40, 15)
    gui.edit_mask_button.click()  # edit mode on
    assert c.image_colorer.mask_edit_mode and gui.edit_mask_button.isEnabled()
    gui.masks_list_widget.setCurrentRow(0)
    gui.move_masked_area_button.click()  # lift the selected mask
    assert not gui.edit_mask_button.isEnabled()
    assert not c.image_colorer.mask_edit_mode and not gui.edit_mask_button.isChecked()  # edit mode ended
    assert not c.image_colorer.edit_handles
    gui.masks_list_widget.setCurrentRow(1)  # a mask that is not lifted: editable again
    assert gui.edit_mask_button.isEnabled()
    gui.masks_list_widget.setCurrentRow(0)
    gui.move_masked_area_button.click()  # imprinted: editable again
    assert gui.edit_mask_button.isEnabled()
