"""The fast paths for large images give exactly what the plain formulas (written out here) give."""
import cv2
import numpy as np
import pytest
from PyQt6 import QtGui

import UndoRedo
from test_characterization import load_image
from core import fill, hatch_masks, image_doc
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


def _drawing(h=90, w=70):
    """A normalized image with few colours in areas, and some single pixels."""
    image = np.kron(RNG.choice([0, 200, 255], (h // 10, w // 10, 4)).astype(np.uint8), np.ones((10, 10, 1), np.uint8))
    image[RNG.integers(0, h, 40), RNG.integers(0, w, 40)] = (200, 0, 0, 255)
    return image_doc.normalize(image)


def test_color_operations():
    image = image_doc.normalize(_random_rgba())
    rgb, opaque = image[..., :3], image[..., 3] > 0
    assert np.array_equal(image_doc.rgb_filled(image, 77), np.where(opaque[..., None], rgb, 77))
    other = RNG.integers(0, 256, rgb.shape, np.uint8)
    assert np.array_equal(image_doc.with_rgb(image, other), _normalized(np.dstack([other, image[..., 3]])))
    assert np.array_equal(image_doc.inverted(image), _normalized(np.dstack([255 - rgb, image[..., 3]])))
    for threshold in (0, 100, 127, 230, 255):
        assert np.array_equal(image_doc.brighter_than(image, threshold), rgb.mean(axis=2) > threshold)
    for color in (image[40, 3], [0, 0, 0, 0], (1, 2, 3, 255)):
        assert np.array_equal(image_doc.equal_pixels(image, color), np.all(image == np.asarray(color), axis=2))
    assert not image_doc.equal_pixels(image, None).any()


@pytest.mark.parametrize("mode", ["Regular", "Include Diagonals", "Similar Color", "Diagonals + Similar", "To Color"])
def test_fill_region_is_the_connected_area(mode):
    image, limit = _drawing(), (200, 0, 0, 255)
    for x, y in ((5, 5), (33, 47), (69, 89)):
        target = image[y, x].astype(int)
        if "Similar" in mode:
            allowed = ((image.astype(int) - target) ** 2).sum(axis=2) <= 60 ** 2
        elif mode == "To Color":
            allowed = ~np.all(image == limit, axis=2)
        else:
            allowed = np.all(image == target, axis=2)
        allowed[y, x] = True
        labels = cv2.connectedComponents(allowed.astype(np.uint8), connectivity=8 if "Diagonals" in mode else 4)[1]
        assert np.array_equal(fill.fill_region(image, (x, y), mode, tolerance=60, limit_color=limit), labels == labels[y, x])


def test_cluster_ids_without_and_with_a_mask_beside_the_colour():
    image = _drawing()
    color = hatch_masks.image_colors(image)[0]
    ids = hatch_masks.cluster_ids(image, color, [])
    pixels = np.all(image == (*color, 255), axis=2)
    assert ids.dtype == np.int32 and np.array_equal(ids >= 0, pixels)
    far = hatch_masks.make(color, "rectangle", [(500, 500), (510, 510)])  # takes the way with masks
    assert np.array_equal(ids, hatch_masks.cluster_ids(image, color, [far]))


def test_runs_are_lossless():
    for image in (_drawing(), image_doc.normalize(_random_rgba()), np.zeros((5, 4, 4), np.uint8)):
        restored = image_doc.Runs(image).image()
        assert restored.dtype == np.uint8 and np.array_equal(restored, image)


def test_rotate_mirror_expand_and_back(app_components):
    c, image = app_components, _drawing()
    load_image(c, image)
    ic, dh = c.image_controller, c.data_handler
    for operation, expected in ((ic.rot_image_180, image[::-1, ::-1]), (ic.rot_image_90_clockwise, np.rot90(image, k=-1)),
                                (ic.mirror_image_horizontal, image[:, ::-1]), (ic.mirror_image_vertical, image[::-1]),
                                (lambda: ic.expand_image(7), np.pad(image, ((7, 7), (7, 7), (0, 0))))):
        operation()
        assert np.array_equal(dh.image_matrix, expected)
        dh.undo_manager.undo()
        assert np.array_equal(dh.image_matrix, image)
        dh.undo_manager.redo()
        assert np.array_equal(dh.image_matrix, expected)
        dh.undo_manager.undo()


def test_older_undo_steps_of_a_drawing_are_stored_small(app_components):
    c, image = app_components, np.zeros((600, 500, 4), np.uint8)
    image[100:200, 50:80] = (10, 20, 30, 255)
    load_image(c, image)
    manager = c.data_handler.undo_manager
    manager.max_stack_bytes = 2 * image.nbytes  # room for a single step
    states = [c.data_handler.image_matrix]
    for _ in range(6):
        c.image_controller.rot_image_90_clockwise()
        c.image_adjuster.invert_colors()
        states += [manager.undo_stack[-1].before_matrix, c.data_handler.image_matrix]
    states = [s.image() if isinstance(s, image_doc.Runs) else s for s in states]
    assert len(manager.undo_stack) == 12  # none was dropped
    assert UndoRedo._stack_bytes(manager.undo_stack) <= manager.max_stack_bytes
    for state in states[-2::-1]:
        manager.undo()
        assert np.array_equal(c.data_handler.image_matrix, state)
    for state in states[1:]:
        manager.redo()
        assert np.array_equal(c.data_handler.image_matrix, state)


def test_steps_that_only_change_the_pixel_size_hold_no_second_image(app_components):
    c = app_components
    load_image(c, _drawing())
    manager = c.data_handler.undo_manager
    with manager.record_image_matrix("Size"):
        c.data_handler.pixel_per_mm = 3.0
    action = manager.undo_stack[-1]
    assert action.before_matrix is action.after_matrix and UndoRedo._stack_bytes([action]) == action.before_matrix.nbytes


def test_text_imprint_only_keeps_the_painted_part(app_components):
    c, image = app_components, _drawing(400, 300)
    load_image(c, image)
    item = c.overlay_store.add_text_field(text="Ab", font_size=20)
    item.setPos(60, 80)
    item.setSelected(True)
    c.overlay_manager.imprint_selected_overlays()
    dh, manager = c.data_handler, c.data_handler.undo_manager
    after = dh.image_matrix
    changed = np.any(after != image, axis=2)
    assert changed.any() and UndoRedo._stack_bytes(manager.undo_stack[-1:]) < image.nbytes / 2
    pixmap = c.gui.image_item.pixmap().toImage().convertToFormat(QtGui.QImage.Format.Format_RGBA8888)
    assert np.array_equal(np.frombuffer(pixmap.constBits().asarray(after.nbytes), np.uint8).reshape(after.shape), after)
    manager.undo()
    assert np.array_equal(dh.image_matrix, image) and item.scene() is not None
    manager.redo()
    assert np.array_equal(dh.image_matrix, after) and item.scene() is None


def test_colours_are_counted_again_after_every_change(app_components):
    c = app_components
    load_image(c, _drawing())
    c.image_adjuster.invert_colors()
    expected = hatch_masks.image_colors(c.data_handler.image_matrix)
    assert c.clustering.image_colors() == expected
    assert c.gui.number_of_colors_label.text() == f"#Colors: {len(expected)}"
