"""Images: expand the image space - a transparent margin of whole pixels all around (pixels or mm in the dialog)."""
import numpy as np
import pytest
from PyQt6 import QtWidgets

import ImageControlling
from test_characterization import load_image, PIXEL_PER_MM


@pytest.fixture
def expand(app_components):
    image = np.zeros((40, 60, 3), np.uint8)
    image[...] = (200, 30, 30)
    load_image(app_components, image)
    return app_components


def test_expand_pads_transparent_and_keeps_the_content(expand):
    c = expand
    dh = c.data_handler
    before = dh.image_matrix.copy()
    dh.active_document.set_center(10, 20)
    c.image_controller.expand_image(5)
    after = dh.image_matrix
    assert after.shape == (50, 70, 4)
    assert np.array_equal(after[5:45, 5:65], before)
    ring = np.ones((50, 70), bool)
    ring[5:45, 5:65] = False
    assert np.all(after[ring] == 0)  # transparent
    assert dh.active_document.hatch_center() == [15.0, 25.0]  # the centre stays on the content
    assert c.gui.width_spinbox.value() == pytest.approx(70 / PIXEL_PER_MM, abs=0.01)
    dh.undo_manager.undo()
    assert np.array_equal(dh.image_matrix, before)


def test_the_dialog_links_pixels_and_mm(expand):
    c = expand
    ppm = 4.0
    dialog = ImageControlling.ExpandImageDialog(c.gui, (40, 60), ppm)
    dialog.pixel_spinbox.setValue(7)
    assert dialog.mm_spinbox.value() == pytest.approx(1.75)
    assert "74 × 54 px" in dialog.size_label.text()
    dialog.mm_spinbox.setValue(2.2)  # 8.8 px -> 9 whole pixels, the mm follow
    assert dialog.pixels() == 9 and dialog.mm_spinbox.value() == pytest.approx(2.25)
    dialog.mm_spinbox.setValue(0.0)  # at least one pixel
    assert dialog.pixels() == 1


def test_the_button_opens_the_dialog_and_expands(expand, monkeypatch):
    c = expand
    def fake_exec(dialog):
        dialog.pixel_spinbox.setValue(3)
        return QtWidgets.QDialog.DialogCode.Accepted
    monkeypatch.setattr(ImageControlling.ExpandImageDialog, "exec", fake_exec)
    c.gui.expand_image_button.click()
    assert c.data_handler.image_matrix.shape[:2] == (46, 66)
    monkeypatch.setattr(ImageControlling.ExpandImageDialog, "exec", lambda d: QtWidgets.QDialog.DialogCode.Rejected)
    c.gui.expand_image_button.click()
    assert c.data_handler.image_matrix.shape[:2] == (46, 66)
