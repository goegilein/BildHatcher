"""Overlays beside the image (work area around it) and lifted masks carried into images of another size."""
import numpy as np
import pytest
from PyQt6 import QtCore, QtWidgets

from test_characterization import load_image
from test_masks import RED, _draw_rect_mask, _drag, _image, _lift


@pytest.fixture
def canvas(app_components):
    c = app_components
    c.gui.resize(1100, 800)
    c.gui.show()
    load_image(c, _image(), name="a.png")
    _zoom(c)
    yield c
    c.gui.hide()


def _zoom(c):
    """Image pixels several screen pixels large, the image in the middle of the view."""
    view = c.gui.image_canvas
    view.resetTransform()
    view.scale(20, 20)
    view.centerOn(c.gui.image_item)
    QtWidgets.QApplication.processEvents()


def _switch(c, row):
    c.gui.images_ListWidget.setCurrentRow(row)
    QtWidgets.QApplication.processEvents()
    _zoom(c)


def test_overlays_are_not_cut_at_the_image_edge(canvas):
    c = canvas
    flag = QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemClipsChildrenToShape
    assert not c.gui.image_item.flags() & flag
    layer = c.gui.image_clip_layer                     # only the pen strokes are cut at the image edge
    assert layer.flags() & flag and layer.rect() == QtCore.QRectF(0, 0, 60, 40)
    image = c.gui.image_item.sceneBoundingRect()
    scene = c.gui.image_canvas.sceneRect()             # a work area around the image, centred on it
    assert scene.contains(image.adjusted(-image.width(), -image.height(), image.width(), image.height()))
    assert abs(scene.center().x() - image.center().x()) < 1e-6 and abs(scene.center().y() - image.center().y()) < 1e-6


def test_a_lifted_mask_beside_the_image_can_be_grabbed_again(canvas):
    c = canvas
    _draw_rect_mask(c, 10, 10, 19, 19)
    _lift(c, 0)
    _drag(c, (15, 15), (15, -8))                       # completely above the image
    pixels = c.data_handler.mask_info[0]['lift']['pixels']
    assert pixels.pos() == QtCore.QPointF(0, -23) and pixels.isVisible()
    _drag(c, (15, -8), (15, 25))                       # grabbed beside the image and moved back in
    assert pixels.pos() == QtCore.QPointF(0, 10)
    c.gui.move_masked_area_button.click()
    assert tuple(c.data_handler.image_matrix[25, 15][:3]) == RED


def test_a_lifted_mask_is_carried_into_a_larger_image(canvas):
    c = canvas
    _draw_rect_mask(c, 10, 10, 19, 19)
    _lift(c, 0)
    load_image(c, np.full((80, 100, 3), 255, np.uint8), name="b.png")   # another size: the mask comes along
    _zoom(c)
    colorer = c.image_colorer
    assert colorer.is_lifted(0) and c.data_handler.masks_list[0].shape == (80, 100)
    _drag(c, (15, 15), (65, 55))
    c.gui.move_masked_area_button.click()               # imprinted into b
    image = c.data_handler.image_matrix
    assert image.shape[:2] == (80, 100)
    assert tuple(image[55, 65][:3]) == RED and (image[50:60, 60:70, :3] == RED).all()
    assert _mask_box_of(c) == (60, 50, 69, 59)          # the mask moved along
    _switch(c, 0)                                       # a: the place of the mask is free
    assert c.data_handler.image_matrix.shape[:2] == (40, 60) and c.data_handler.image_matrix[15, 15][3] == 0


def test_a_lifted_mask_is_cut_at_the_edge_of_a_smaller_image(canvas):
    c = canvas
    _draw_rect_mask(c, 10, 10, 19, 19)
    _lift(c, 0)
    load_image(c, np.full((15, 15, 3), 255, np.uint8), name="small.png")
    _zoom(c)
    assert c.image_colorer.is_lifted(0)
    c.gui.move_masked_area_button.click()               # partly beside the image: only the pixels on it
    image = c.data_handler.image_matrix
    assert (image[10:15, 10:15, :3] == RED).all() and (image[:10, :, 3] == 0).all()


def test_masks_come_along_to_an_image_of_another_size(canvas):
    c = canvas
    _draw_rect_mask(c, 10, 10, 19, 19)
    load_image(c, np.full((30, 50, 3), 255, np.uint8), name="b.png")
    assert len(c.data_handler.mask_info) == 1 and c.gui.masks_list_widget.count() == 1
    assert c.data_handler.masks_list[0].shape == (30, 50) and _mask_box_of(c) == (10, 10, 19, 19)


def test_undo_after_carrying_a_mask_into_another_image(canvas):
    c = canvas
    _draw_rect_mask(c, 10, 10, 19, 19)
    _lift(c, 0)
    load_image(c, np.full((80, 100, 3), 255, np.uint8), name="b.png")
    _zoom(c)
    c.gui.move_masked_area_button.click()               # imprint into b at the same place
    assert tuple(c.data_handler.image_matrix[15, 15][:3]) == RED
    undo = c.image_colorer.undo_manager
    undo.undo()                                         # imprint undone: floating again, b white
    assert c.image_colorer.is_lifted(0) and c.data_handler.image_matrix[15, 15][3] == 0
    undo.undo()                                         # lift undone: back in a
    assert c.data_handler.image_matrix.shape[:2] == (40, 60)
    assert not c.image_colorer.is_lifted(0) and tuple(c.data_handler.image_matrix[15, 15][:3]) == RED
    assert c.data_handler.masks_list[0].shape == (40, 60)


def _mask_box_of(c):
    ys, xs = np.nonzero(c.data_handler.masks_list[0] == 1)
    return xs.min(), ys.min(), xs.max(), ys.max()


def test_masks_fit_an_image_loaded_after_all_images_were_removed(app_components):
    """Masks are global: with no image left they keep their size, the next image of another size fits them
    (flood fill / replace read the background mask of the masks)."""
    c = app_components
    load_image(c, np.full((80, 120, 3), 100, np.uint8))
    dh = c.data_handler
    mask = np.zeros((80, 120), np.uint8)
    mask[10:20, 10:20] = 1
    dh.masks_list.append(mask)
    dh.mask_info.append({'type': 'rectangle', 'coords': (10, 10, 19, 19)})
    c.gui.images_ListWidget.selectAll()
    c.image_controller.remove_image()
    load_image(c, np.full((50, 200, 3), 100, np.uint8), name="other.png")
    assert all(m.shape == (50, 200) for m in dh.masks_list)
    c.image_colorer.flood_fill_at(5, 5)  # no IndexError
