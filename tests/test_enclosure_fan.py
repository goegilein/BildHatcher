"""Enclosure fan of the manual export: its own field (default from the machine profile, 100 %), taken over from a
database colour, saved with the settings. The automation keeps the fan of the material type in the database."""
import dataclasses

from PyQt6 import QtCore

from core import machine
from HelperClasses import DBColorPalette
from test_characterization import load_image, make_test_image, run_hatching


def test_profile_default_is_100_percent():
    assert machine.MachineProfile(name="x").enclosure_fan_default == 100
    assert machine.default_profile().enclosure_fan_default == 100
    for path in machine.BUNDLED_DIR.glob("*.json"):
        assert machine.MachineProfile.load(path).enclosure_fan_default == 100, path.name


def test_the_field_sets_the_fan_of_the_process_block(app_components):
    c, gui = app_components, app_components.gui
    assert gui.enclosure_fan_spinbox.value() == 100 and gui.enclosure_fan_spinbox.isEnabled()
    load_image(c, make_test_image())
    run_hatching(c, pattern="FixedMeander", angle=0.0)
    gui.enclosure_fan_spinbox.setValue(35)
    c.parser.add_process_block()
    block = c.parser.process_listWidget.item(0).data(QtCore.Qt.ItemDataRole.UserRole)[0]
    assert block.enclosure_fan == 35
    from core import gcode
    assert any(line.startswith("M2000 W2 P35") for line in gcode.generate_gcode(block))


def test_profile_switch_sets_its_default(app_components):
    c, gui = app_components, app_components.gui
    name = c.data_handler.machine_profile.name
    original = c.parser.profiles[name]
    c.parser.profiles[name] = dataclasses.replace(original, enclosure_fan_default=40, path=None)  # in memory only: not re-read
    try:
        c.parser.set_machine_profile(name)
        assert gui.enclosure_fan_spinbox.value() == 40
        c.parser.profiles[name] = dataclasses.replace(original, enclosure_fan=[], path=None)  # no fan: field off
        c.parser.set_machine_profile(name)
        assert not gui.enclosure_fan_spinbox.isEnabled()
    finally:
        c.parser.profiles[name] = original
        c.parser.set_machine_profile(name)
    assert gui.enclosure_fan_spinbox.value() == 100 and gui.enclosure_fan_spinbox.isEnabled()


def test_database_colour_sets_the_fan(app_components):
    c, gui = app_components, app_components.gui
    palette = DBColorPalette([], {"post_processing": "None", "laser_mode": "constant", "enclosure_fan": 20,
                                  "air_assist": "off", "power_mode": "half"})
    c.parser.apply_db_parameters({"laser_power": 50, "speed": 30}, palette)
    assert gui.enclosure_fan_spinbox.value() == 20


def test_fan_is_saved_with_the_settings(app_components):
    import Settings
    c = app_components
    c.gui.enclosure_fan_spinbox.setValue(55)
    saved = c.settings.collect_settings(Settings.HATCHING_SETTINGS)
    assert saved["enclosure_fan"] == 55
    keys = list(Settings.HATCHING_SETTINGS)
    assert keys.index("enclosure_fan") > keys.index("machine_profile")  # the saved value wins over the default
