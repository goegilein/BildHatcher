"""Autosort (Image Editing > Sort): packing of the colour clusters and the rules for badly prepared images."""
import cv2
import numpy as np
import pytest
from PyQt6 import QtWidgets

from core import autosort, image_doc
from test_characterization import load_image

COLORS = [(255, 0, 0, 255), (0, 200, 0, 255), (0, 0, 255, 255)]


def _shapes(seed=3, count=25, size=400):
    """Discs, rings and bars of three colours spread over the image."""
    rng, image = np.random.default_rng(seed), np.zeros((size, size, 4), np.uint8)
    for i in range(count):
        x, y = (int(v) for v in rng.integers(40, size - 40, 2))
        if i % 3 == 2:
            cv2.rectangle(image, (x, y), (x + 30, y + 8), COLORS[i % 3], -1)
        else:
            cv2.circle(image, (x, y), int(rng.integers(6, 30)), COLORS[i % 3], -1 if i % 3 else 5)
    return image


def _clean(image):
    for cluster in _all_clusters(image):
        if cluster[1].sum() < autosort.WARN_PIXELS:
            image[cluster[1]] = 0
    return image


def _all_clusters(image):
    """[(colour, bool mask of the whole image)], written out."""
    found = []
    for color in np.unique(image[image[..., 3] > 0], axis=0):
        count, labels = cv2.connectedComponents(np.all(image == color, axis=2).astype(np.uint8), connectivity=8)
        found += [(tuple(color.tolist()), labels == i) for i in range(1, count)]
    return found


def _shape_list(image):
    """The clusters without their places: what sorting must not change."""
    out = []
    for color, mask in _all_clusters(image):
        x0, y0, x1, y1 = image_doc.content_box(mask)
        out.append((color, mask[y0:y1, x0:x1].shape, mask[y0:y1, x0:x1].tobytes()))
    return sorted(out)


def _smallest_gap(image):
    """Smallest distance between the pixel edges of two clusters."""
    best = np.inf
    clusters = [np.argwhere(mask) for _, mask in _all_clusters(image)]
    for i, a in enumerate(clusters):
        for b in clusters[:i]:
            d = np.maximum(np.abs(a[:, None] - b[None]) - 1, 0)
            best = min(best, np.sqrt((d ** 2).sum(axis=2).min()))
    return best


@pytest.mark.parametrize("grid", [autosort.GRID_CELLS, 5000])  # 5000: search on a coarse grid
@pytest.mark.parametrize("spacing", [0, 1, 3.5])
def test_clusters_keep_shape_distance_and_height(monkeypatch, grid, spacing):
    monkeypatch.setattr(autosort, "GRID_CELLS", grid)
    image = _clean(_shapes())
    clusters = autosort.find_clusters(image)
    places = autosort.arrange(clusters, 120, spacing)
    result = autosort.compose(clusters, places, (1, 1))
    assert _shape_list(result) == _shape_list(image)  # nothing lost, merged or changed
    x0, y0, x1, y1 = image_doc.content_box(result[..., 3] > 0)
    assert y1 - y0 <= 120
    assert _smallest_gap(result) >= max(spacing, 1)
    before = image_doc.content_box(image[..., 3] > 0)
    assert (x1 - x0) * (y1 - y0) < 0.6 * (before[2] - before[0]) * (before[3] - before[1])


def test_small_clusters_go_into_the_holes_of_large_ones():
    image = np.zeros((100, 220, 4), np.uint8)
    cv2.circle(image, (50, 50), 45, COLORS[0], 4)
    cv2.circle(image, (150, 50), 20, COLORS[1], -1)
    clusters = autosort.find_clusters(image)
    places = autosort.arrange(clusters, 100, 2)
    assert autosort.compose(clusters, places, (1, 1)).shape[1] < 100


def test_touching_colours_are_separated_and_the_result_is_repeatable():
    image = np.zeros((40, 40, 4), np.uint8)
    image[:, :20], image[:, 20:] = COLORS[0], COLORS[1]
    results = []
    for _ in range(2):
        clusters = autosort.find_clusters(image)
        results.append(autosort.compose(clusters, autosort.arrange(clusters, 40, 2), image.shape[:2]))
    assert _smallest_gap(results[0]) == 2 and np.array_equal(*results)


def test_too_high_and_cancel():
    clusters = autosort.find_clusters(_clean(_shapes()))
    with pytest.raises(autosort.TooHigh) as e:
        autosort.arrange(clusters, 20, 1)
    assert e.value.needed == max(c.mask.shape[0] for c in clusters)
    assert autosort.arrange(clusters, 120, 1, progress=lambda done, total: done < 5) is None


# --- section ---

@pytest.fixture
def asked(monkeypatch):
    """Messages and questions; asked.answer: the answer to questions."""
    class Asked(list):
        answer = QtWidgets.QMessageBox.StandardButton.No
    calls = Asked()
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: calls.append(("warning", a[2])))

    def question(*a, **k):
        calls.append(("question", a[2]))
        return calls.answer
    monkeypatch.setattr(QtWidgets.QMessageBox, "question", question)
    return calls


def _squares(sizes, colors=1):
    """Squares in a row, `colors` different colours."""
    image = np.zeros((40, 30 * len(sizes), 4), np.uint8)
    for i, pixels in enumerate(sizes):
        block = np.zeros(100, bool)
        block[:pixels] = True
        image[5:15, 30 * i + 5:30 * i + 15][block.reshape(10, 10)] = (20 * (i % colors), 0, 0, 255)
    return image


def test_defaults_and_result_is_a_new_image(app_components, asked):
    c, image = app_components, _clean(_shapes())
    gui, dh = c.gui, c.data_handler
    assert (gui.sort_spacing_spinbox.value(), gui.sort_max_height_spinbox.value()) == (0.5, 10)
    load_image(c, image, ppm=4.0)
    gui.sort_max_height_spinbox.setValue(30)
    gui.autosort_button.click()
    assert not asked and gui.images_ListWidget.count() == 2
    assert gui.images_ListWidget.currentItem().text().endswith("_sorted")
    result = dh.image_matrix
    assert dh.pixel_per_mm == 4.0 and result.shape == image.shape  # enough room: same size
    y0, y1 = image_doc.content_box(result[..., 3] > 0)[1::2]
    assert y1 - y0 <= 120 and _smallest_gap(result) >= 2 and _shape_list(result) == _shape_list(image)


def test_the_image_only_gets_wider(app_components, asked):
    image = np.zeros((60, 60, 4), np.uint8)
    image[:30, :30], image[30:, :30], image[:30, 30:], image[30:, 30:] = *COLORS, (9, 9, 9, 255)
    load_image(app_components, image, ppm=4.0)
    app_components.gui.sort_max_height_spinbox.setValue(500)
    app_components.gui.autosort_button.click()
    h, w = app_components.data_handler.image_matrix.shape[:2]
    assert h == 60 and w > 120


def test_too_high_cluster_names_the_height_needed(app_components, asked):
    image = np.zeros((100, 50, 4), np.uint8)
    image[10:91, 10:20] = COLORS[0]  # 81 px = 20.25 mm
    load_image(app_components, image, ppm=4.0)
    app_components.gui.autosort_button.click()
    assert asked[0][0] == "warning" and "Set at least 20.25 mm" in asked[0][1]
    app_components.gui.sort_max_height_spinbox.setValue(20.25)
    app_components.gui.autosort_button.click()
    assert len(asked) == 1 and app_components.gui.images_ListWidget.count() == 2


@pytest.mark.parametrize("sizes, colors, kind", [
    ([50] * 5, 5, None), ([50] * 6, 6, "question"), ([50] * 10, 10, "question"), ([50] * 11, 11, "warning"),
    ([50, 20], 1, None), ([50, 19], 1, "question"), ([50, 10], 1, "question"), ([50, 9], 1, "warning")])
def test_limits(app_components, asked, sizes, colors, kind):
    load_image(app_components, _squares(sizes, colors))
    count = app_components.gui.images_ListWidget.count
    app_components.gui.autosort_button.click()
    assert [call[0] for call in asked] == ([kind] if kind else [])
    assert count() == (1 if kind else 2)  # No: nothing happens
    if kind:
        asked.answer = QtWidgets.QMessageBox.StandardButton.Yes
        app_components.gui.autosort_button.click()
        assert count() == (2 if kind == "question" else 1)  # a refusal cannot be overridden


def test_without_content(app_components, asked):
    app_components.gui.autosort_button.click()
    load_image(app_components, np.zeros((20, 20, 4), np.uint8))
    app_components.gui.autosort_button.click()
    assert [call[0] for call in asked] == ["warning"] * 2
