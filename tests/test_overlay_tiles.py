"""Colour overlays are kept in tiles (Brush.PixelOverlay): what the canvas shows and what gets imprinted."""
import numpy as np
from PyQt6 import QtCore, QtGui

from core import image_doc
from test_characterization import load_image
from test_draw_modes import c, event, stroke  # noqa: F401  (c: fixture)

BLACK, RED, GREEN = [0, 0, 0, 255], [255, 0, 0, 255], [0, 255, 0, 255]


def on_screen(c, width=60, height=40, scale=1.0):
    """The image area of the scene as painted on the canvas, RGBA."""
    item = c.gui.image_item
    image = QtGui.QImage(round(width * scale), round(height * scale), QtGui.QImage.Format.Format_RGBA8888)
    image.fill(0)
    painter = QtGui.QPainter(image)
    c.gui.image_scene.render(painter, QtCore.QRectF(image.rect()),
                             item.mapRectToScene(QtCore.QRectF(0, 0, width, height)),
                             QtCore.Qt.AspectRatioMode.IgnoreAspectRatio)
    painter.end()
    bits = image.constBits()
    bits.setsize(image.sizeInBytes())
    return np.frombuffer(bits, np.uint8).reshape(image.height(), image.width(), 4).copy()


def test_overlays_lie_above_each_other_in_the_order_they_were_made(c):
    colorer = c.image_colorer
    colorer.set_active_color(GREEN)
    colorer.flood_fill_at(25, 20)
    colorer.set_active_color(RED)
    stroke(c, (22, 20), (27, 20))  # after the fill: above it, as in the imprint
    shown = on_screen(c)
    assert shown[20, 25].tolist() == RED and shown[12, 25].tolist() == GREEN
    colorer.imprint_color_overlays()
    assert np.array_equal(c.data_handler.image_matrix, shown)


def test_a_stroke_is_shown_while_drawing_and_is_one_undo_step(c):
    colorer, overlays = c.image_colorer, c.data_handler.active_color_overlays
    colorer.set_active_color(RED)
    colorer.start_color_drawing(event(5, 5))
    colorer.drag_color_drawing(event(15, 5))
    live = on_screen(c)
    assert live[5, 10].tolist() == RED
    colorer.set_single_toggle_state('')  # tool switched off while drawing: the stroke is finished
    assert len(overlays) == 1 and np.array_equal(on_screen(c), live)
    c.data_handler.undo_manager.undo()
    assert not overlays and on_screen(c)[5, 10].tolist() != RED
    c.data_handler.undo_manager.redo()
    assert len(overlays) == 1 and np.array_equal(on_screen(c), live)


def test_transparent_strokes_and_fills_show_the_same_checkerboard(c):
    colorer = c.image_colorer
    colorer.set_active_color(list(image_doc.TRANSPARENT))
    colorer.flood_fill_at(25, 20)
    filled = on_screen(c)[12:28, 22:28]
    assert {tuple(p) for p in filled.reshape(-1, 4)} == {(255, 255, 255, 255), (204, 204, 204, 255)}
    c.data_handler.undo_manager.undo()
    c.gui.pen_width_spinbox.setValue(30)
    stroke(c, (25, 20))
    assert np.array_equal(on_screen(c)[12:28, 22:28], filled)


def test_tiles_join_without_gaps_at_any_zoom(app_components):
    c = app_components
    load_image(c, np.full((600, 900, 4), 255, np.uint8))
    c.image_colorer.set_active_color(RED)
    c.image_colorer.flood_fill_at(5, 5)
    [overlay] = c.data_handler.active_color_overlays
    assert len(overlay.tiles) == 40  # 8 x 5
    for scale in (0.37, 0.6859, 1.0, 1.4455, 2.5):
        assert (on_screen(c, 900, 600, scale)[2:-2, 2:-2] == RED).all(), scale
    c.image_colorer.imprint_color_overlays()
    assert (c.data_handler.image_matrix == RED).all()


def test_only_touched_tiles_use_memory(app_components):
    c = app_components
    load_image(c, np.full((2000, 2000, 4), 255, np.uint8))
    c.image_colorer._pixel_under = lambda e: e.pixel
    stroke(c, (100, 100), (1900, 1900))
    [overlay] = c.data_handler.active_color_overlays
    assert len(overlay.tiles) <= 48  # of 256
