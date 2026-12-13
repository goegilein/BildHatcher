"""P5.1: machine profiles."""
import json

from PyQt6 import QtCore

from core import gcode, machine
from test_characterization import load_image, make_test_image, run_hatching, run_parser

OLD_HEADER_TAIL = [  # hard-coded header lines before 2.0
    "G90 ; Use absolute coordinates",
    "G21 ; Set units to millimeters",
    "M2000 W1 P100 ; Artisan Setting to turn on Enclosure lights 100%",
    "G0 F6000 ; set default feedrate for laser off moves",
    "G1 F6000 ; set default feedrate for laser on moves",
    "",
]
FOOTER = [  # only the laser off: every process block sets its own modes, the machine cleans up at the end
    "; Footer",
    "M5 ; Turn off laser",
    "; End of G-code",
]


def test_default_profile_header_and_footer():
    profile = machine.default_profile()
    assert gcode.generate_gcode_header(profile)[-6:] == OLD_HEADER_TAIL
    assert gcode.generate_gcode_footer(profile) == FOOTER


def test_bundled_footers_switch_nothing_but_the_laser_off():
    for path in machine.BUNDLED_DIR.glob("*.json"):
        assert machine.MachineProfile.load(path).footer == ["M5 ; Turn off laser"], path.name


def test_every_process_block_file_sets_its_own_modes(app_components, tmp_path, monkeypatch):
    import dataclasses
    from PyQt6 import QtWidgets
    c = app_components
    dh = c.data_handler
    dh.machine_profile = dataclasses.replace(dh.machine_profile, cylinder_laser_distance=17)
    load_image(c, make_test_image(width_px=600, height_px=80))
    run_hatching(c, pattern="FixedMeander", angle=90.0, hatch_mode="CylEquidistRad", cyl_rad=20.0)
    run_parser(c, laser_mode="constant", power_mode="half", air_assist="on")
    monkeypatch.setattr(QtWidgets.QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "job.jcode"), ""))
    c.parser.save_jcode()
    files = sorted((tmp_path / "job").glob("*.nc"))
    assert len(files) > 1
    for path in files:
        lines = path.read_text().splitlines()
        footer = lines[lines.index("; Footer"):]
        assert footer == FOOTER
        body = lines[:lines.index("; Footer")]
        for command in ("M3 P0", "M2000 L23 P0", "M2000 W2 P", "M8 "):  # laser mode, power mode, fan, air assist
            assert any(line.startswith(command) for line in body), (path.name, command)
        assert not any(line.startswith(("M9", "M2000 L23 P1")) for line in lines), path.name


def test_second_profile_changes_commands_and_mode_options(app_components, tmp_path, monkeypatch):
    c = app_components
    other = {
        "name": "Generic GRBL",
        "header": ["G90", "G21"],
        "footer": ["M5"],
        "laser_modes": {"dynamic": ["M4"]},
        "power_modes": {"default": []},
        "air_assist": {"off": []},
        "enclosure_fan": [],
        "burn_power": " S{power}",
        "rapid_speed": 50,
    }
    (machine.USER_DIR / "grbl.json").write_text(json.dumps(other), encoding="utf-8")
    try:
        c.parser.reload_machine_profiles()
        assert c.gui.machine_profile_combobox.findText("Generic GRBL") >= 0
        c.gui.machine_profile_combobox.setCurrentText("Generic GRBL")
        assert c.data_handler.machine_profile.name == "Generic GRBL"
        assert [c.gui.laser_mode_combobox.itemText(i) for i in range(c.gui.laser_mode_combobox.count())] == ["dynamic"]

        load_image(c, make_test_image())
        run_hatching(c, pattern="FixedMeander", angle=0.0)
        text = run_parser(c, laser_mode="dynamic", power_mode="default", air_assist="off")
        assert "M2000" not in text and "\nM4\n" in text
        burns = [line for line in text.splitlines() if line.startswith("G1") and " S" in line]
        assert burns and all(" P" not in line for line in burns)  # GRBL power format: S only
        block = c.parser.process_listWidget.item(0).data(QtCore.Qt.ItemDataRole.UserRole)[0]
        assert block.machine.name == "Generic GRBL"
    finally:
        (machine.USER_DIR / "grbl.json").unlink()
        c.parser.reload_machine_profiles()
    assert c.data_handler.machine_profile.name == "Snapmaker Artisan 455nm 40W"


def test_switching_profiles_rereads_the_file(app_components):
    c = app_components
    path = machine.USER_DIR / "reload_test.json"
    data = {"name": "Reload Test", "approach_overshoot": 0.2}
    path.write_text(json.dumps(data), encoding="utf-8")
    combobox = c.gui.machine_profile_combobox
    try:
        c.parser.reload_machine_profiles()
        combobox.setCurrentText("Reload Test")
        assert c.data_handler.machine_profile.approach_overshoot == 0.2
        combobox.setCurrentText("Snapmaker Artisan 455nm 40W")
        path.write_text(json.dumps(dict(data, approach_overshoot=0.05)), encoding="utf-8")  # edited while running
        combobox.setCurrentText("Reload Test")
        assert c.data_handler.machine_profile.approach_overshoot == 0.05  # no restart needed
    finally:
        path.unlink()
        c.parser.reload_machine_profiles()


def test_broken_profile_file_keeps_the_last_state(app_components, monkeypatch):
    from PyQt6 import QtWidgets
    c = app_components
    path = machine.USER_DIR / "reload_test.json"
    path.write_text(json.dumps({"name": "Reload Test", "kerf_width": 0.1}), encoding="utf-8")
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: warnings.append(a))
    combobox = c.gui.machine_profile_combobox
    try:
        c.parser.reload_machine_profiles()
        combobox.setCurrentText("Reload Test")
        combobox.setCurrentText("Snapmaker Artisan 455nm 40W")
        path.write_text('{"name": "Reload Test", "kerf_width": 0.3', encoding="utf-8")  # missing brace
        combobox.setCurrentText("Reload Test")
        assert c.data_handler.machine_profile.kerf_width == 0.1
        assert warnings
    finally:
        path.unlink()
        c.parser.reload_machine_profiles()


def test_startup_asks_for_the_machine_profile(app_components, monkeypatch):
    from PyQt6 import QtWidgets
    c = app_components
    asked = []

    def get_item(parent, title, label, items, current, editable):
        asked.append((list(items), current))
        return "Snapmaker Artisan 1064nm 2W", True

    monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", get_item)
    try:
        c.parser.choose_machine_profile()
        assert "Snapmaker Artisan 1064nm 2W" in asked[0][0]
        assert c.data_handler.machine_profile.name == "Snapmaker Artisan 1064nm 2W"
        monkeypatch.setattr(QtWidgets.QInputDialog, "getItem", lambda *a: ("Snapmaker Artisan 455nm 40W", False))
        c.parser.choose_machine_profile()  # cancel keeps the profile
        assert c.data_handler.machine_profile.name == "Snapmaker Artisan 1064nm 2W"
    finally:
        c.gui.machine_profile_combobox.setCurrentText("Snapmaker Artisan 455nm 40W")


def test_settings_store_machine_profile(app_components):
    import Settings
    saved = app_components.settings.collect_settings(Settings.HATCHING_SETTINGS)
    assert saved["machine_profile"] == "Snapmaker Artisan 455nm 40W"


def test_artisan_2w_profile_has_no_power_modes(app_components):
    c = app_components
    assert c.gui.machine_profile_combobox.findText("Snapmaker Artisan 1064nm 2W") >= 0
    c.gui.machine_profile_combobox.setCurrentText("Snapmaker Artisan 1064nm 2W")
    try:
        profile = c.data_handler.machine_profile
        assert profile.name == "Snapmaker Artisan 1064nm 2W" and profile.cylinder_laser_distance == 17
        assert profile.power_modes == {} and not c.gui.power_mode_combobox.isEnabled()
        assert c.gui.power_mode_combobox.count() == 0
        assert profile.option_lines("power_modes", "") == [] and profile.option_lines("power_modes", "half") == []
        footer = gcode.generate_gcode_footer(profile)
        assert not any("L23" in line for line in footer)
        load_image(c, make_test_image())
        run_hatching(c, pattern="FixedMeander", angle=0.0)
        text = run_parser(c, laser_mode="constant", power_mode="", air_assist="off")
        assert "L23" not in text
    finally:
        c.gui.machine_profile_combobox.setCurrentText("Snapmaker Artisan 455nm 40W")
    assert c.gui.power_mode_combobox.isEnabled() and c.gui.power_mode_combobox.count() == 2
