"""Puzzler: puzzle cut lines over the whole image (core/puzzle.py) and the section (Puzzler.py)."""
import cv2
import ezdxf
import numpy as np
import pytest

from core import puzzle
from test_characterization import load_image


def _pieces(lines, w, h, scale=2):
    """Number of areas the lines cut the image into (rasterised, 4-connected)."""
    canvas = np.zeros((h * scale + 1, w * scale + 1), np.uint8)
    for line in lines:
        cv2.polylines(canvas, [np.round(line * scale).astype(np.int32)], False, 255, 1)
    count, _ = cv2.connectedComponents((canvas == 0).astype(np.uint8), connectivity=4)
    return count - 1


@pytest.mark.parametrize("mode", puzzle.MODES)
@pytest.mark.parametrize("pieces", [2, 12, 30])
def test_the_lines_cut_the_image_into_the_pieces(mode, pieces):
    w, h = 600, 400
    lines = puzzle.generate(mode, pieces, w, h, seed=5)
    assert _pieces(lines, w, h) == puzzle.piece_count(mode, pieces, w, h)
    every = np.vstack(lines)
    assert every.min() >= -1e-6 and every[:, 0].max() <= w + 1e-6 and every[:, 1].max() <= h + 1e-6
    border = lines[-1]  # the border last (the pieces stay in place until the end), closed
    assert np.array_equal(border, [(0, 0), (w, 0), (w, h), (0, h), (0, 0)])


def test_regular_rounds_to_a_grid_of_nearly_square_pieces():
    assert puzzle.grid_size(24, 600, 400) == (4, 6)
    assert puzzle.grid_size(100, 1000, 1000) == (10, 10)
    assert puzzle.grid_size(50, 300, 1000) == (12, 4)  # upright image: more rows
    assert puzzle.piece_count("Regular", 50, 300, 1000) == 48
    assert puzzle.piece_count("Polygon", 50, 300, 1000) == 50


def test_regular_lines_are_one_curve_per_grid_line():
    lines = puzzle.generate("Regular", 24, 600, 400, seed=1)
    assert len(lines) == (4 - 1) + (6 - 1) + 1


def test_random_but_repeatable():
    a = puzzle.generate("Polygon", 20, 300, 200, seed=1)
    b = puzzle.generate("Polygon", 20, 300, 200, seed=1)
    c = puzzle.generate("Polygon", 20, 300, 200, seed=2)
    assert all(np.array_equal(x, y) for x, y in zip(a, b)) and len(a) == len(b)
    assert len(a) != len(c) or any(not np.array_equal(x, y) for x, y in zip(a, c))


def test_polygon_edges_are_cut_once():
    lines = puzzle.generate("Polygon", 40, 500, 300, seed=3)
    segments = set()
    for line in lines[:-1]:
        for p, q in zip(line[:-1], line[1:]):
            key = tuple(sorted((tuple(np.round(p, 3)), tuple(np.round(q, 3)))))
            assert key not in segments
            segments.add(key)


# --- the section ---
@pytest.fixture
def puzzler(app_components):
    load_image(app_components, np.full((80, 120, 3), (40, 120, 200), np.uint8))
    return app_components


def test_new_puzzle_overlay_undo_and_delete(puzzler):
    c, gui = puzzler, puzzler.gui
    m = c.puzzler
    assert not gui.puzzle_use_as_hatch_button.isEnabled()
    gui.puzzle_pieces_spinbox.setValue(12)
    gui.puzzle_new_button.click()
    doc = c.data_handler.active_document
    assert doc.puzzle["mode"] == "Regular" and doc.puzzle["pieces"] == 12
    assert m._item is not None and m._item.parentItem() is gui.image_item
    assert gui.puzzle_use_as_hatch_button.isEnabled() and "12 pieces (4 × 3)" in gui.puzzle_count_label.text()
    first = dict(doc.puzzle)
    gui.puzzle_new_button.click()                       # every time new at random
    assert doc.puzzle["seed"] != first["seed"]
    gui.puzzle_mode_combobox.setCurrentText("Polygon")  # a change of the settings makes a new one
    assert doc.puzzle["mode"] == "Polygon"
    c.data_handler.undo_manager.undo()
    assert doc.puzzle["mode"] == "Regular" and gui.puzzle_mode_combobox.currentText() == "Regular"
    gui.puzzle_delete_button.click()
    assert doc.puzzle is None and m._item is None and not gui.puzzle_export_button.isEnabled()
    c.data_handler.undo_manager.undo()
    assert doc.puzzle is not None and m._item is not None


def test_the_puzzle_belongs_to_its_image_and_spans_it(puzzler):
    c, gui = puzzler, puzzler.gui
    m = c.puzzler
    gui.puzzle_new_button.click()
    rect = m._item.path().boundingRect()
    assert (rect.width(), rect.height()) == (120, 80)
    load_image(c, np.full((50, 200, 3), 10, np.uint8), name="other.png")
    assert c.data_handler.active_document.puzzle is None and m._item is None
    gui.puzzle_new_button.click()
    rect = m._item.path().boundingRect()
    assert (rect.width(), rect.height()) == (200, 50)  # always the whole image
    gui.images_ListWidget.setCurrentRow(0)
    rect = m._item.path().boundingRect()
    assert (rect.width(), rect.height()) == (120, 80)


def test_use_as_hatch_and_export_dxf(puzzler, tmp_path):
    c, gui = puzzler, puzzler.gui
    m = c.puzzler
    gui.puzzle_pieces_spinbox.setValue(6)
    gui.puzzle_new_button.click()
    lines = m.lines()
    hatch = m.use_as_hatch()
    polylines = hatch.hatch_clusters[0].data[0].polylines
    assert len(polylines) == len(lines) and "Puzzle" in hatch.type
    ppm = c.data_handler.pixel_per_mm
    width_mm = np.ptp(np.concatenate([p[:, 0] for p in polylines]))
    assert width_mm == pytest.approx(120 / ppm)
    path = m.export_dxf(str(tmp_path / "puzzle.dxf"))
    entities = list(ezdxf.readfile(path).modelspace())
    assert len(entities) == len(lines) and all(e.dxftype() == "LWPOLYLINE" for e in entities)
    assert entities[-1].closed  # the border
