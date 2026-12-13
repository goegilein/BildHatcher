"""Settings -> Edit Machine Profiles."""
import json

import pytest
from PyQt6 import QtWidgets

import MachineProfileEditor as mpe
from core import machine

NAME = "Editor Test"


@pytest.fixture
def profile_file(app_components):
    path = machine.USER_DIR / "editor_test.json"
    path.write_text(json.dumps({"name": NAME, "laser_modes": {"constant": ["M3 P0"]}, "own_key": [1, 2]}),
                    encoding="utf-8")
    app_components.parser.reload_machine_profiles()
    yield path
    path.unlink()
    app_components.parser.reload_machine_profiles(select="Snapmaker Artisan 455nm 40W")


def _editor(c, name=NAME):
    editor = mpe.MachineProfileEditor(c.gui, c.parser)
    editor.profile_combobox.setCurrentText(name)
    return editor


def test_texts_round_trip_for_the_bundled_profiles():
    for path in machine.BUNDLED_DIR.glob("*.json"):
        values = mpe.file_values(mpe.read_file(path))
        for name, value in values.items():
            kind = mpe.KINDS[name]
            assert mpe.from_text(kind, mpe.to_text(kind, value)) == value, (path.name, name)


def test_options_text():
    text = "[on]\nM8\nG4 S1.0\n\n[off]\nM9\n[none]"
    assert mpe.from_text(mpe.OPTIONS, text) == {"on": ["M8", "G4 S1.0"], "off": ["M9"], "none": []}
    with pytest.raises(ValueError):
        mpe.from_text(mpe.OPTIONS, "M8\n[on]")


def test_every_profile_field_is_editable():
    fields = set(machine.MachineProfile.__dataclass_fields__) - {"path"}
    assert set(mpe.FIELD_NAMES) == fields


def test_editor_shows_defaults_of_missing_fields(app_components, profile_file):
    editor = _editor(app_components)
    assert editor.editors["approach_overshoot"].text() == "0.2"
    assert editor.editors["enclosure_fan_default"].text() == "100"
    assert editor.editors["laser_modes"].toPlainText() == "[constant]\nM3 P0"


def test_save_writes_the_file_and_reloads(app_components, profile_file):
    c = app_components
    c.gui.machine_profile_combobox.setCurrentText(NAME)
    editor = _editor(c)
    editor.editors["approach_overshoot"].setText("0.08")
    editor.editors["enclosure_fan_default"].setText("0")
    assert editor.save()
    data = json.loads(profile_file.read_text(encoding="utf-8"))
    assert data["approach_overshoot"] == 0.08 and data["enclosure_fan_default"] == 0
    assert data["kerf_width"] == 0 and data["own_key"] == [1, 2]  # missing fields added, unknown keys kept
    assert c.data_handler.machine_profile.approach_overshoot == 0.08  # in use without restart
    assert c.gui.enclosure_fan_spinbox.value() == 0


def test_saving_another_profile_keeps_the_active_settings(app_components, profile_file):
    c = app_components
    active = c.data_handler.machine_profile.name
    c.gui.enclosure_fan_spinbox.setValue(33)
    editor = _editor(c)
    editor.editors["kerf_width"].setText("0.2")
    assert editor.save()
    assert c.data_handler.machine_profile.name == active
    assert c.gui.enclosure_fan_spinbox.value() == 33
    assert c.parser.profiles[NAME].kerf_width == 0.2


def test_cancel_drops_the_changes(app_components, profile_file):
    before = profile_file.read_text(encoding="utf-8")
    editor = _editor(app_components)
    editor.editors["feedrate"].setText("1234")
    editor.cancel_button.click()
    assert profile_file.read_text(encoding="utf-8") == before


def test_invalid_values_are_not_saved(app_components, profile_file, monkeypatch):
    warnings = []
    monkeypatch.setattr(QtWidgets.QMessageBox, "warning", lambda *a, **k: warnings.append(a))
    before = profile_file.read_text(encoding="utf-8")
    editor = _editor(app_components)
    editor.editors["feedrate"].setText("fast")
    editor.editors["name"].setText("Snapmaker Artisan 455nm 40W")  # taken
    assert not editor.save()
    assert "feedrate" in warnings[0][2]
    assert profile_file.read_text(encoding="utf-8") == before


def test_menu_entry_replaces_the_folder_entry(app_components):
    texts = [a.text() for m in app_components.gui.menubar.findChildren(QtWidgets.QMenu) for a in m.actions()]
    assert "Edit Machine Profiles" in texts
    assert "Open Machine Profiles Folder" not in texts
