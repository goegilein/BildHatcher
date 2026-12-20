"""Phase 3: transparency is the background (docs/archive/REVISION_PLAN.md section 2)."""
import numpy as np
from PIL import Image

from core import image_doc
from test_characterization import load_image, make_test_image, run_hatching


def test_normalize_binarizes_alpha_and_zeroes_transparent_pixels():
    rgba = np.array([[[10, 20, 30, 0], [10, 20, 30, 127], [10, 20, 30, 128], [10, 20, 30, 255]]], np.uint8)
    out = image_doc.normalize(rgba)
    assert out[0].tolist() == [[0, 0, 0, 0], [0, 0, 0, 0], [10, 20, 30, 255], [10, 20, 30, 255]]
    assert image_doc.normalize(np.zeros((1, 1, 3), np.uint8))[0, 0].tolist() == [0, 0, 0, 255]


def test_load_png_with_alpha_and_rgb_with_white_option(app_components, tmp_path):
    ctrl = app_components.image_controller
    rgba = np.zeros((2, 2, 4), np.uint8)
    rgba[0, 0] = (100, 0, 0, 255)
    rgba[0, 1] = (100, 0, 0, 200)  # soft edge -> opaque, composited over white
    rgba[1, 0] = (255, 255, 255, 255)  # opaque white in an alpha image stays opaque
    Image.fromarray(rgba, "RGBA").save(tmp_path / "a.png")
    img, _ = ctrl.read_image_file(str(tmp_path / "a.png"))
    assert img[0, 0].tolist() == [100, 0, 0, 255]
    assert img[0, 1].tolist() == [133, 55, 55, 255]  # 100*200/255 + 255*55/255
    assert img[1, 0].tolist() == [255, 255, 255, 255]
    assert img[1, 1].tolist() == [0, 0, 0, 0]

    rgb = np.full((1, 2, 3), 255, np.uint8)
    rgb[0, 0] = (1, 2, 3)
    Image.fromarray(rgb, "RGB").save(tmp_path / "b.png")
    assert ctrl.read_image_file(str(tmp_path / "b.png"), True)[0][0].tolist() == [[1, 2, 3, 255], [0, 0, 0, 0]]
    assert ctrl.read_image_file(str(tmp_path / "b.png"), False)[0][0].tolist() == [[1, 2, 3, 255], [255, 255, 255, 255]]


def test_save_keeps_alpha_for_png_and_composites_jpeg(app_components, tmp_path):
    ctrl = app_components.image_controller
    img = np.zeros((2, 2, 4), np.uint8)
    img[0, 0] = (10, 20, 30, 255)
    ctrl.write_image_file(str(tmp_path / "x.png"), img, 10)
    assert np.array_equal(np.array(Image.open(tmp_path / "x.png")), img)
    ctrl.write_image_file(str(tmp_path / "x.bmp"), img, 10)
    assert np.array(Image.open(tmp_path / "x.bmp"))[1, 1].tolist() == [255, 255, 255]


def test_opaque_white_is_hatched_transparent_is_not(app_components):
    c = app_components
    img = image_doc.from_rgb(make_test_image(), white_is_background=False)  # white is a real colour now
    load_image(c, img)
    colors = [layer.color for layer in run_hatching(c, pattern="FixedMeander", angle=0.0).blocks[0].data]
    assert (255, 255, 255) in colors

    load_image(c, image_doc.from_rgb(make_test_image()))
    colors = [layer.color for layer in run_hatching(c, pattern="FixedMeander", angle=0.0).blocks[0].data]
    assert (255, 255, 255) not in colors and len(colors) == 3


def test_transparent_fill_overlay_erases_on_imprint(app_components):
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    colorer = c.image_colorer
    colorer.set_active_color(list(image_doc.TRANSPARENT))
    region = np.zeros((80, 120), bool)
    region[10:20, 10:20] = True  # inside the red rectangle
    c.data_handler.active_color_overlays.append(colorer._create_overlay_from_mask(region))
    colorer.imprint_color_overlays()
    result = c.data_handler.image_matrix
    assert (result[10:20, 10:20] == 0).all()
    assert result[30, 30].tolist() == [220, 30, 30, 255]  # rest of the rectangle untouched


def test_colour_fill_on_transparent_area_becomes_opaque(app_components):
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    colorer = c.image_colorer
    colorer.set_active_color([0, 200, 0])
    region = np.zeros((80, 120), bool)
    region[0:3, 0:3] = True  # background corner
    c.data_handler.active_color_overlays.append(colorer._create_overlay_from_mask(region))
    colorer.imprint_color_overlays()
    assert (c.data_handler.image_matrix[0:3, 0:3] == [0, 200, 0, 255]).all()


def test_quantize_ignores_background_and_invert_keeps_alpha(app_components):
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    before = c.data_handler.image_matrix.copy()
    c.gui.color_count_spinbox.setValue(2)
    c.image_adjuster.quantize_image_color()
    after = c.data_handler.image_matrix
    assert np.array_equal(after[..., 3], before[..., 3])
    assert c.data_handler.get_unique_color_count() == 2  # 3 shapes -> 2 colours, background not counted

    c.image_adjuster.invert_colors()
    c.image_adjuster.invert_colors()  # B29: second invert must restore the current image, not a stale copy
    assert np.array_equal(c.data_handler.image_matrix, after)


def test_bright_colours_to_transparent_with_undo(app_components):
    c = app_components
    img = np.array([[[250, 250, 250], [231, 231, 231], [230, 230, 230], [0, 0, 0]]], np.uint8)
    load_image(c, image_doc.from_rgb(img))
    c.image_controller.make_bright_transparent(230)
    assert c.data_handler.image_matrix[0, :, 3].tolist() == [0, 0, 255, 255]
    c.data_handler.undo_manager.undo()
    assert c.data_handler.image_matrix[0, :, 3].tolist() == [255, 255, 255, 255]


def test_b33_adjustments_start_from_the_current_image(app_components):
    c = app_components
    adj = c.image_adjuster
    load_image(c, image_doc.from_rgb(make_test_image()))

    # brightness, then quantize, then contrast: brightness must not be applied a second time
    c.gui.brightness_slider.setValue(50)
    adj.update_bright_cont_sharp()
    c.gui.color_count_spinbox.setValue(3)
    adj.quantize_image_color()
    quantized = c.data_handler.image_matrix.copy()
    c.gui.contrast_slider.setValue(20)
    adj.update_bright_cont_sharp()
    assert c.gui.brightness_slider.value() == 0  # its effect is part of the new base
    from PIL import Image, ImageEnhance
    expected = ImageEnhance.Contrast(Image.fromarray(image_doc.rgb_filled(quantized))).enhance(1.2)
    assert np.array_equal(c.data_handler.image_matrix, image_doc.with_rgb(quantized, np.array(expected)))

    # quantize, edit, quantize again: the edit is kept
    adj.quantize_image_color()
    edited = c.data_handler.image_matrix.copy()
    edited[0:3, 0:3] = (0, 0, 0, 255)  # paint into the transparent background
    c.data_handler.image_matrix = edited
    c.gui.color_count_spinbox.setValue(4)
    adj.quantize_image_color()
    assert (c.data_handler.image_matrix[0:3, 0:3, 3] == 255).all()


def test_p61_slider_updates_are_debounced(app_components, qapp):
    import time
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    before = c.data_handler.image_matrix
    c.gui.brightness_slider.setValue(30)
    assert c.data_handler.image_matrix is before  # not recomputed on every tick
    deadline = time.time() + 2
    while c.data_handler.image_matrix is before and time.time() < deadline:
        qapp.processEvents()
    assert c.data_handler.image_matrix is not before


def test_p83_clean_up_button_applies_pixel_art_cleanup_with_undo(app_components):
    c = app_components
    img = image_doc.from_rgb(make_test_image())
    noisy = img.copy()
    noisy[30, 30] = (215, 35, 30, 255)  # a near-red speck inside the red rectangle
    load_image(c, noisy)
    c.image_colorer.apply_color_cleanup(n_colors=3, min_region=4)
    assert c.data_handler.get_unique_color_count() == 3
    assert c.data_handler.image_matrix[30, 30].tolist() == c.data_handler.image_matrix[31, 31].tolist()
    c.data_handler.undo_manager.undo()
    assert np.array_equal(c.data_handler.image_matrix, noisy)


def test_p65_overlay_covers_only_the_filled_area(app_components):
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    region = np.zeros((80, 120), bool)
    region[10:20, 30:35] = True
    item = c.image_colorer._create_overlay_from_mask(region)
    assert list(item.tiles) == [(0, 0)]  # memory only for the tiles with pixels
    assert np.array_equal(item.tiles[0, 0].pixels[:80, :120] > 0, region) and (item.tiles[0, 0].pixels > 0).sum() == 50


def test_p67_colour_region_contours(app_components):
    c = app_components
    load_image(c, image_doc.from_rgb(make_test_image()))
    c.gui.contouring_mode_combobox.setCurrentText("color regions")
    c.image_colorer.find_image_contours()
    assert len(c.data_handler.contours_list) >= 3  # one outline per shape
    xs = [p[0] for contour in c.data_handler.contours_list for p in contour]
    assert min(xs) == 10  # left edge of the red rectangle, exactly on its pixels
    c.image_hatcher.contour_from_image()
    assert c.data_handler.hatch_data.blocks[0].data[0].polylines


def test_white_of_a_file_stays_white_unless_the_setting_is_on(app_components, tmp_path):
    from PIL import Image
    path = tmp_path / "white.png"
    Image.new("RGB", (12, 8), (255, 255, 255)).save(path)
    ic = app_components.image_controller
    assert not ic.action_white_is_background.isChecked()
    for on, pixel in ((False, [255, 255, 255, 255]), (True, [0, 0, 0, 0])):
        ic.action_white_is_background.setChecked(on)
        ic.load_image(str(path))
        assert app_components.data_handler.image_matrix[0, 0].tolist() == pixel
