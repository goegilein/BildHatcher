"""Lift as copy (Masking) and Ctrl+C / Ctrl+V for every selectable overlay: text / geometry, cutting overlays,
colour masks (also lifted ones) and hatch masks (Clustering)."""
import numpy as np
from PyQt6 import QtCore, QtWidgets
from PyQt6.QtTest import QTest

from test_characterization import load_image
from test_masks import RED, _draw_rect_mask, _drag, _mask_box, masked  # noqa: F401  (fixture)
from test_smart_hatching import spots  # noqa: F401  (fixture)


def _keys(c, key, widget=None):
    gui = c.gui
    gui.activateWindow()
    target = widget or gui.image_canvas.viewport()
    target.setFocus()
    QtWidgets.QApplication.processEvents()
    QTest.keyClick(target, key, QtCore.Qt.KeyboardModifier.ControlModifier)
    QtWidgets.QApplication.processEvents()


def _copy(c, widget=None):
    _keys(c, QtCore.Qt.Key.Key_C, widget)


def _paste(c, widget=None):
    _keys(c, QtCore.Qt.Key.Key_V, widget)


# --- lift as copy ---
def test_lift_as_copy_keeps_the_image_and_imprints_the_copy(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)  # the red block
    before = c.data_handler.image_matrix.copy()
    assert gui.lift_mask_copy_button.isEnabled()
    gui.lift_mask_copy_button.click()
    colorer = c.image_colorer
    assert colorer.is_lifted(0) and gui.move_masked_area_button.isChecked()
    assert np.array_equal(c.data_handler.image_matrix, before)  # nothing cut out
    assert not gui.lift_mask_copy_button.isEnabled()  # a lifted mask is a layer already
    _drag(c, (14, 14), (24, 14))  # the copy 10 px to the right
    gui.imprint_mask_button.click()
    image = c.data_handler.image_matrix
    assert tuple(image[14, 12, :3]) == RED and tuple(image[14, 25, :3]) == RED  # original and copy
    assert _mask_box(c.data_handler.masks_list[0]) == (20, 10, 29, 19)  # the mask moved with the copy
    undo = c.data_handler.undo_manager
    undo.undo()  # imprint
    undo.undo()  # move
    undo.undo()  # lift as copy
    assert not colorer.is_lifted(0) and np.array_equal(c.data_handler.image_matrix, before)


def test_regular_lift_still_cuts_out(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    gui.move_masked_area_button.click()
    assert c.data_handler.image_matrix[14, 14, 3] == 0


# --- colour masks ---
def test_copy_and_paste_a_colour_mask(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    c.data_handler.mask_info[0]['name'] = "block"
    _copy(c)
    step = c.copy_paste.step()
    _paste(c)
    _paste(c)  # a second copy, a step further
    info = c.data_handler.mask_info
    assert len(info) == 3 and len(c.data_handler.mask_overlays) == 3 and gui.masks_list_widget.count() == 3
    assert gui.masks_list_widget.currentRow() == 2  # the new copy is selected
    assert info[1]['coords'] == (10 + step, 10 + step, 19 + step, 19 + step)
    assert info[2]['coords'] == (10 + 2 * step, 10 + 2 * step, 19 + 2 * step, 19 + 2 * step)
    assert _mask_box(c.data_handler.masks_list[1]) == info[1]['coords']
    assert info[1]['name'] == "block copy" and info[0]['coords'] == (10, 10, 19, 19)
    assert c.data_handler.mask_overlays[1].scene() is gui.image_scene


def test_copy_of_a_lifted_mask_is_lifted_with_its_pixels(masked):
    c, gui = masked, masked.gui
    _draw_rect_mask(c, 10, 10, 19, 19)
    gui.move_masked_area_button.click()  # lifted: the block is cut out
    _copy(c)
    _paste(c)
    colorer = c.image_colorer
    step = c.copy_paste.step()
    assert colorer.is_lifted(1) and gui.masks_list_widget.currentRow() == 1
    assert colorer._lift_offset(c.data_handler.mask_info[1]['lift']) == (step, step)
    c.image_colorer.imprint_all_masks()
    image = c.data_handler.image_matrix
    assert tuple(image[12, 12, :3]) == RED and tuple(image[19 + step, 19 + step, :3]) == RED  # both imprinted


# --- text / geometry and cutting overlays ---
def test_copy_and_paste_text_geometry_and_cut_overlays(masked):
    c, gui = masked, masked.gui
    text = c.overlay_store.add_text_field(text="Hello", font_size=13)
    text.setPos(5, 6)
    text.setRotation(30)
    text.list_name = "greeting"
    geometry = c.overlay_store.add_geometry_item("ellipse", fill_color=(10, 20, 30, 255))
    c.overlay_manager._sync_data_handler_lists()
    c.overlay_manager._update_overlay_list()
    cut = c.cutting.add_overlay("rectangle", (0, 0), 4, 2)
    cut.set_fixed(True)
    gui.image_scene.clearSelection()
    for item in (text, geometry, cut):
        item.setSelected(True)
    _copy(c)
    text.set_text("changed later")  # the clipboard keeps the copy as it was
    _paste(c)
    step = c.copy_paste.step()
    texts, geometries = c.overlay_store.text_items, c.overlay_store.geometry_items
    assert len(texts) == 2 and len(geometries) == 2 and len(c.cutting.store.items) == 2
    new_text, new_geometry, new_cut = texts[1], geometries[1], c.cutting.store.items[1]
    assert new_text.text == "Hello" and new_text.font.pointSize() == 13 and new_text.rotation() == 30
    assert new_text.pos() == QtCore.QPointF(5 + step, 6 + step) and new_text.list_name == "greeting copy"
    assert new_geometry.shape_type == "ellipse" and new_geometry.fill_color == geometry.fill_color
    assert new_cut.size() == cut.size() and new_cut.pos() == cut.pos() + QtCore.QPointF(step, step)
    assert not new_cut.fixed  # a copy is meant to be moved
    assert set(gui.image_scene.selectedItems()) == {new_text, new_geometry, new_cut}  # only the copies
    assert gui.tg_overlay_list_widget.count() == 4 and gui.cut_list_widget.count() == 2
    # one undo step per list
    c.data_handler.undo_manager.undo()
    c.data_handler.undo_manager.undo()
    assert c.overlay_store.all_items() == [text, geometry] and c.cutting.store.items == [cut]


# --- hatch masks ---
def test_copy_and_paste_hatch_masks(spots):
    c, gui = spots, spots.gui
    gui.resize(1100, 800)
    gui.show()
    c.panel_buttons.select_group("Hatching")
    c.panel_buttons.section_buttons["Clustering"].setChecked(True)
    m = c.clustering
    red = (220, 30, 30)
    assert m.select_color(red)
    m.add_mask("rectangle", [(0, 0), (24, 60)])
    m.add_mask("ellipse", [(5, 5), (20, 30)])
    widget = gui.cluster_mask_list_widget
    widget.clearSelection()
    widget.item(0).setSelected(True)
    widget.item(1).setSelected(True)
    _copy(c, widget)
    _paste(c, widget)
    step = c.copy_paste.step()
    masks = m.masks()
    assert len(masks) == 4 and m.selected_rows() == [2, 3]
    assert masks[2]["points"] == [(step, step), (24 + step, 60 + step)] and masks[3]["shape"] == "ellipse"
    c.data_handler.undo_manager.undo()
    assert len(m.masks()) == 2
    # with the section shown, hatch masks selected in the image (canvas focus) are copied too
    widget.clearSelection()
    widget.item(0).setSelected(True)
    _copy(c)
    assert c.copy_paste.clipboard[0] == "hatch masks"
    gui.hide()


def test_typing_keeps_ctrl_c_and_nothing_selected_copies_nothing(masked):
    c, gui = masked, masked.gui
    assert c.copy_paste.copy() is None and c.copy_paste.paste() is None
    _draw_rect_mask(c, 10, 10, 19, 19)
    _copy(c, gui.cut_x_spinbox)  # a number field has the focus: its own Ctrl+C
    assert c.copy_paste.clipboard is None
