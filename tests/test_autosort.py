"""Autosort (Image Editing > Sort): packing of the colour clusters and the rules for badly prepared images."""
import cv2
import numpy as np
import pytest
from PyQt6 import QtWidgets

from core import autosort, image_doc
from test_characterization import load_image

COLORS = [(255, 0, 0, 255), (0, 200, 0, 255), (0, 0, 255, 255)]


@pytest.fixture(autouse=True)
def short_search(monkeypatch):
    monkeypatch.setattr(autosort, "EFFORT", autosort.EFFORT // 10)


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


def _assert_same_clusters(result, image):
    """Every cluster is still there with its colour and size (turned outlines may differ a little)."""
    sizes = lambda img: sorted((color, int(mask.sum())) for color, mask in _all_clusters(img))
    after, before = sizes(result), sizes(image)
    assert [color for color, _ in after] == [color for color, _ in before]
    assert all(abs(a - b) <= 0.05 * b for (_, a), (_, b) in zip(after, before))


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
    result = autosort.compose(autosort.arrange(clusters, 120, spacing), 120, (1, 1))
    _assert_same_clusters(result, image)  # nothing lost or merged
    x0, y0, x1, y1 = image_doc.content_box(result[..., 3] > 0)
    assert result.shape[0] <= 120 and x0 == 1 and y0 >= 1 and y1 < result.shape[0] and x1 < result.shape[1]
    assert _smallest_gap(result) >= max(spacing, 1)
    before = image_doc.content_box(image[..., 3] > 0)
    assert (x1 - x0) * (y1 - y0) < 0.6 * (before[2] - before[0]) * (before[3] - before[1])


def test_small_clusters_go_into_the_holes_of_large_ones():
    image = np.zeros((100, 220, 4), np.uint8)
    cv2.circle(image, (50, 50), 45, COLORS[0], 4)
    cv2.circle(image, (150, 50), 20, COLORS[1], -1)
    clusters = autosort.find_clusters(image)
    assert autosort.compose(autosort.arrange(clusters, 100, 2), 100, (1, 1)).shape[1] < 100


def test_touching_colours_are_separated_and_the_result_is_repeatable():
    image = np.zeros((40, 40, 4), np.uint8)
    image[:, :20], image[:, 20:] = COLORS[0], COLORS[1]
    results = []
    for _ in range(2):
        clusters = autosort.find_clusters(image)
        results.append(autosort.compose(autosort.arrange(clusters, 42, 2), 42, (1, 1)))
    assert _smallest_gap(results[0]) >= 2 and np.array_equal(*results)


def test_turned_keeps_shape_and_size():
    mask = np.zeros((40, 90), bool)
    mask[:20], mask[:, :25] = True, True
    for angle, expected in ((0, mask), (90, np.rot90(mask, -1)), (180, mask[::-1, ::-1]), (270, np.rot90(mask))):
        assert np.array_equal(autosort.turned(mask, angle), expected)
    for angle in (15, 33.3, 200):
        result = autosort.turned(mask, angle)
        assert abs(result.sum() / mask.sum() - 1) < 0.01
        back = autosort.turned(result, 360 - angle)
        assert abs(back.shape[0] - 40) <= 2 and abs(back.shape[1] - 90) <= 2
    line = np.eye(60, dtype=bool)  # one pixel wide: only whole when it need not keep its size
    flat = autosort.turned(line, 315, keep_area=False)
    assert flat.shape[0] <= 3 and cv2.connectedComponents(flat.astype(np.uint8))[0] == 2


def test_a_long_bar_is_turned_until_it_fits():
    image = np.zeros((200, 200, 4), np.uint8)
    cv2.line(image, (20, 20), (180, 150), COLORS[0], 8)  # 206 long, about 8 wide
    clusters = autosort.find_clusters(image)
    for height in (100, 12):
        result = autosort.compose(autosort.arrange(clusters, height, 1), height, image.shape[:2])
        assert result.shape[0] <= height
        _assert_same_clusters(result, image)
    with pytest.raises(autosort.TooHigh) as e:
        autosort.arrange(clusters, 6, 1)
    needed = e.value.needed  # this height is enough, the whole of it
    assert 6 < needed < 14
    assert autosort.compose(autosort.arrange(clusters, needed, 1), needed, (1, 1)).shape[0] == needed


def test_cancel():
    clusters = autosort.find_clusters(_clean(_shapes()))
    calls = []
    assert autosort.arrange(clusters, 120, 1, progress=lambda *a: calls.append(a) or len(calls) < 5) is None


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
    assert (gui.sort_spacing_spinbox.value(), gui.sort_max_height_spinbox.value()) == (1, 100)
    load_image(c, image, ppm=4.0)
    gui.sort_max_height_spinbox.setValue(30)  # the image is 100 mm high
    gui.autosort_button.click()
    assert not asked and gui.images_ListWidget.count() == 2
    assert gui.images_ListWidget.currentItem().text().endswith("_sorted")
    result = dh.image_matrix
    assert dh.pixel_per_mm == 4.0 and result.shape == (120, *image.shape[1:])  # cut to the height
    assert _smallest_gap(result) >= 2
    _assert_same_clusters(result, image)


def test_the_image_gets_as_wide_as_needed(app_components, asked):
    image = np.zeros((60, 60, 4), np.uint8)
    image[:30, :30], image[30:, :30], image[:30, 30:], image[30:, 30:] = *COLORS, (9, 9, 9, 255)
    load_image(app_components, image, ppm=4.0)  # squares of 7.5 mm
    app_components.gui.sort_max_height_spinbox.setValue(10)
    app_components.gui.autosort_button.click()
    h, w = app_components.data_handler.image_matrix.shape[:2]
    assert h == 40 and 120 < w <= 140


def test_a_low_image_may_use_the_whole_height(app_components, asked):
    load_image(app_components, np.kron(np.array([[COLORS[0], (0, 0, 0, 0)] * 6], np.uint8), np.ones((20, 20, 1), np.uint8)),
               ppm=4.0)
    app_components.gui.sort_max_height_spinbox.setValue(40)
    app_components.gui.autosort_button.click()
    result = app_components.data_handler.image_matrix
    x1, y1 = image_doc.content_box(result[..., 3] > 0)[2:]
    assert 20 < y1 < result.shape[0] <= 160 and x1 < 30


def test_error_only_if_no_direction_fits(app_components, asked):
    gui, image = app_components.gui, np.zeros((100, 70, 4), np.uint8)
    image[10:91, 10:60] = COLORS[0]  # 81 x 50 px = 20.25 x 12.5 mm
    load_image(app_components, image, ppm=4.0)
    gui.sort_max_height_spinbox.setValue(10)
    gui.autosort_button.click()
    assert asked[0][0] == "warning" and "Set at least 12.5 mm" in asked[0][1]
    gui.sort_max_height_spinbox.setValue(12.5)
    gui.autosort_button.click()
    assert len(asked) == 1 and gui.images_ListWidget.count() == 2
    assert app_components.data_handler.image_matrix.shape[0] == 50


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
