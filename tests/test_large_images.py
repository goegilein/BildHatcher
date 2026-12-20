"""The fast paths for large images give exactly what the plain formulas (written out here) give."""
import numpy as np
import pytest

from core import hatch_masks, image_doc
from test_draw_modes import c, stroke  # noqa: F401  (c: fixture)

RNG = np.random.default_rng(7)


def _random_rgba(h=61, w=47):
    image = RNG.integers(0, 256, (h, w, 4), np.uint8)
    image[:20, :, 3] = RNG.choice([0, 127, 128, 255], (20, w))
    image[30:, :, :] = image[30, 0]  # large areas of one colour
    return image


def _normalized(image):
    opaque = image[..., 3] >= 128
    return np.where(opaque[..., None], np.dstack([image[..., :3], np.full(opaque.shape, 255, np.uint8)]), 0)


def test_normalize_and_from_rgba():
    image = _random_rgba()
    keep = image.copy()
    for view in (image, image[::-1], image[:, 3:40], np.asfortranarray(image)):  # not contiguous as well
        result = image_doc.normalize(view)
        assert result.dtype == np.uint8 and np.array_equal(result, _normalized(view))
        assert result.flags.writeable and not np.shares_memory(result, view)
        a = view[..., 3:4].astype(np.float32) / 255
        over_white = np.round(view[..., :3].astype(np.float32) * a + 255 * (1 - a)).astype(np.uint8)
        assert np.array_equal(image_doc.from_rgba(view), _normalized(np.dstack([over_white, view[..., 3]])))
    assert np.array_equal(image, keep)


def test_from_rgb_with_white_background():
    rgb = RNG.choice([0, 254, 255], (30, 40, 3)).astype(np.uint8)
    white = (rgb == 255).all(axis=2)
    result = image_doc.from_rgb(rgb)
    assert white.any() and not result[white].any()
    assert np.array_equal(result[~white][:, :3], rgb[~white]) and (result[~white][:, 3] == 255).all()
    assert (image_doc.from_rgb(rgb, white_is_background=False)[..., 3] == 255).all()


@pytest.mark.parametrize("kind", ["photo", "drawing", "one colour", "transparent"])
def test_colours_and_their_order(kind):
    image = image_doc.normalize(_random_rgba())
    if kind == "drawing":
        image = np.kron(image_doc.normalize(RNG.choice([0, 200, 255], (6, 5, 4)).astype(np.uint8)),
                        np.ones((20, 20, 1), np.uint8))
    elif kind == "one colour":
        image[:] = (1, 2, 3, 255)
    elif kind == "transparent":
        image[:] = 0
    counts = {}
    for pixel in map(tuple, image.reshape(-1, 4).tolist()):
        if pixel[3]:
            counts[pixel[:3]] = counts.get(pixel[:3], 0) + 1
    assert hatch_masks.image_colors(image) == sorted(counts, key=lambda color: (-counts[color], color))
    assert len(image_doc.color_counts(image)[0]) == len(counts)
    for color in list(counts)[:3]:
        assert np.array_equal(hatch_masks.color_pixels(image, color),
                              (image[..., 3] > 0) & (image[..., :3] == color).all(axis=2))


def test_imprint_undo_redo_change_image_and_canvas_alike(c):
    colorer, data = c.image_colorer, c.data_handler
    original = data.image_matrix

    def shown():
        image = c.gui.image_item.pixmap().toImage().convertToFormat(c.gui.image_item.pixmap().toImage().Format.Format_RGBA8888)
        bits = image.constBits()
        bits.setsize(image.sizeInBytes())
        return np.frombuffer(bits, np.uint8).reshape(data.image_matrix.shape).copy()
    keep = original.copy()
    colorer.set_active_color([200, 10, 10])
    stroke(c, (5, 5), (70, 30))  # beyond the image edge
    colorer.set_active_color([0, 0, 0, 0])
    stroke(c, (20, 2), (20, 39))
    layer, present = colorer._overlay_layer()
    expected = np.where(present[..., None], layer, original)
    items = list(data.active_color_overlays)
    colorer.imprint_color_overlays()
    assert np.array_equal(data.image_matrix, expected) and np.array_equal(shown(), expected)
    assert np.array_equal(original, keep)  # the old array is not changed
    assert c.gui.number_of_colors_label.text() == f"#Colors: {len(hatch_masks.image_colors(expected))}"
    data.undo_manager.undo()
    assert np.array_equal(data.image_matrix, keep) and np.array_equal(shown(), keep)
    assert data.active_color_overlays == items
    data.undo_manager.redo()
    assert np.array_equal(data.image_matrix, expected) and np.array_equal(shown(), expected)
    assert not data.active_color_overlays


def test_undo_of_an_imprint_only_keeps_the_painted_part(app_components):
    from test_characterization import load_image
    c = app_components
    load_image(c, np.full((1500, 1500, 4), 255, np.uint8))
    c.image_colorer._pixel_under = lambda event: event.pixel
    stroke(c, (200, 200), (220, 210))
    c.image_colorer.imprint_color_overlays()
    assert 0 < c.data_handler.undo_manager.undo_stack[-1].extra_bytes < c.data_handler.image_matrix.nbytes / 20
