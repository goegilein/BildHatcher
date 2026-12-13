"""Painting / filling with the transparent colour and imprinting erases the pixels, also on a fully opaque image.

Bug: Qt stores the pixmap of an image without any transparent pixel without alpha channel (opaque detection of
QPixmap.fromImage); erasing on such a pixmap gave black instead of transparent. Images that already had transparent
pixels (e.g. after "make white colours transparent") were fine."""
import numpy as np
from PyQt6 import QtCore, QtWidgets

from core import image_doc
from test_characterization import load_image
from test_round_pen import _drag

RED = (200, 30, 30, 255)


def _opaque_image(c):
    load_image(c, np.full((30, 40, 4), RED, np.uint8))  # no transparent pixel at all


def test_drawing_transparent_and_imprinting_erases(app_components):
    c, gui = app_components, app_components.gui
    _opaque_image(c)
    gui.resize(1000, 700)
    gui.show()
    QtWidgets.QApplication.processEvents()
    gui.image_canvas.resetTransform()
    gui.image_canvas.scale(12, 12)
    gui.image_canvas.centerOn(gui.image_item.mapToScene(QtCore.QPointF(20, 15)))
    QtWidgets.QApplication.processEvents()
    c.image_colorer.set_active_color(list(image_doc.TRANSPARENT))
    gui.pen_width_spinbox.setValue(5)
    gui.toggle_draw_button.click()
    _drag(c, [(10, 15), (30, 15)])
    c.image_colorer.imprint_color_overlays()
    image = c.data_handler.image_matrix
    assert image[15, 20, 3] == 0 and tuple(image[15, 20]) == (0, 0, 0, 0)  # transparent, not black
    assert tuple(image[2, 2]) == RED  # the rest unchanged
    assert not ((image[..., 3] == 255) & (image[..., :3] == 0).all(axis=2)).any()  # no opaque black anywhere
    gui.hide()


def test_filled_transparent_overlay_imprints_transparent(app_components):
    c = app_components
    _opaque_image(c)
    colorer = c.image_colorer
    colorer.set_active_color(list(image_doc.TRANSPARENT))
    mask = np.zeros((30, 40), bool)
    mask[5:20, 8:25] = True
    item = colorer._create_overlay_from_mask(mask)
    c.data_handler.active_color_overlays.append(item)
    colorer.imprint_color_overlays()
    image = c.data_handler.image_matrix
    assert (image[mask][:, 3] == 0).all()
    assert (image[~mask] == RED).all()
    # and the canvas shows it transparent too (the new pixmap keeps the alpha)
    shown = c.gui.image_item.pixmap().toImage()
    assert shown.pixelColor(10, 10).alpha() == 0 and shown.pixelColor(2, 2).alpha() == 255
