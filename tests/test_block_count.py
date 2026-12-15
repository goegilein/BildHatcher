"""The expected number of cylinder blocks beside the block width (Hatching and Automation)."""
import dataclasses

import pytest

import NCDataGeneration
from test_characterization import load_image, make_test_image


@pytest.fixture
def wide_image(app_components):
    load_image(app_components, make_test_image(width_px=600, height_px=80))  # 600 px / PIXEL_PER_MM
    return app_components


@pytest.mark.parametrize("radius, width", [(20.0, 0.0), (20.0, 3.0), (40.0, 7.5), (8.0, 0.0), (100.0, 2.0)])
def test_count_matches_the_hatcher(wide_image, radius, width):
    c = wide_image
    hatcher = c.image_hatcher
    hatcher.get_handler_data()
    blocks = hatcher.calculate_blocks("CylEquidistRad", radius, width)
    image = c.data_handler.image_matrix
    expected = NCDataGeneration.expected_block_count(
        image.shape[1], c.data_handler.pixel_per_mm, radius, width,
        c.data_handler.machine_profile.cylinder_laser_distance)
    assert expected == (None if blocks is None else len(blocks.blocks))  # None: more than 360 degrees


@pytest.mark.parametrize("mode, radius, width, field, suffix", [
    ("CylEquidistRad", "cyl_rad_spinbox", "cyl_block_width_spinbox", "cyl_block_count_field", " Bl."),
    ("automatic_hatch_mode_comboBox", "automatic_cyl_rad_spinBox", "automatic_cyl_block_width_spinbox",
     "automatic_cyl_block_count_field", ""),
])
def test_field_follows_radius_width_and_mode(wide_image, mode, radius, width, field, suffix):
    c, gui = wide_image, wide_image.gui
    mode_box = gui.hatch_mode_combobox if mode == "CylEquidistRad" else getattr(gui, mode)
    field = getattr(gui, field)
    mode_box.setCurrentText("Flat")
    assert field.text() == "1" + suffix and not field.isEnabled()
    mode_box.setCurrentText("CylEquidistRad")
    assert field.isEnabled()
    getattr(gui, radius).setValue(100.0)
    getattr(gui, width).setValue(0.0)
    assert field.text() == "1" + suffix
    width_mm = 600 / c.data_handler.pixel_per_mm
    getattr(gui, width).setValue(width_mm / 4)
    assert field.text() == "4" + suffix
    getattr(gui, radius).setValue(1.0)  # the image wraps more than once
    assert field.text() == "> 360°"


def test_field_follows_the_laser_distance_of_the_machine(wide_image):
    c, gui = wide_image, wide_image.gui
    gui.hatch_mode_combobox.setCurrentText("CylEquidistRad")
    gui.cyl_rad_spinbox.setValue(20.0)
    gui.cyl_block_width_spinbox.setValue(0.0)
    name = c.data_handler.machine_profile.name
    original = c.parser.profiles[name]
    try:
        c.parser.profiles[name] = dataclasses.replace(original, cylinder_laser_distance=20.0, path=None)
        c.parser.set_machine_profile(name)
        wide = gui.cyl_block_count_field.text()
        c.parser.profiles[name] = dataclasses.replace(original, cylinder_laser_distance=0.5, path=None)
        c.parser.set_machine_profile(name)
        assert int(gui.cyl_block_count_field.text().split()[0]) > int(wide.split()[0])
    finally:
        c.parser.profiles[name] = original
        c.parser.set_machine_profile(name)


def test_field_follows_the_image(app_components):
    c, gui = app_components, app_components.gui
    gui.hatch_mode_combobox.setCurrentText("CylEquidistRad")
    gui.cyl_rad_spinbox.setValue(100.0)
    load_image(c, make_test_image(width_px=120, height_px=80))
    gui.cyl_block_width_spinbox.setValue(120 / c.data_handler.pixel_per_mm / 2)
    assert gui.cyl_block_count_field.text() == "2 Bl."
    load_image(c, make_test_image(width_px=480, height_px=80), name="wide.png")
    assert gui.cyl_block_count_field.text() == "8 Bl."
