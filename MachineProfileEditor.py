"""Machine profile editor (Settings -> Edit Machine Profiles): shows every field of a profile file for editing.

Save writes the file (all fields, also those the file did not have yet; unknown keys are kept) and reloads the
profiles. Cancel drops all changes.
"""
import json
import logging
import re
from dataclasses import MISSING, fields
from pathlib import Path

from PyQt6 import QtCore, QtGui, QtWidgets

from core import machine

log = logging.getLogger(__name__)

# how a field is shown: one line of text, G-code lines, options with G-code lines, a number, a list of numbers
TEXT, LINES, OPTIONS, NUMBER, INTEGER, NUMBERS = "text", "lines", "options", "number", "integer", "numbers"
KINDS = {
    "name": TEXT,
    "header": LINES,
    "footer": LINES,
    "laser_modes": OPTIONS,
    "power_modes": OPTIONS,
    "air_assist": OPTIONS,
    "enclosure_fan": LINES,
    "burn_power": TEXT,
    "feedrate": NUMBER,
    "rapid_speed": NUMBER,
    "acceleration": NUMBER,
    "over_drive_fit": NUMBERS,
    "cylinder_laser_distance": NUMBER,
    "kerf_width": NUMBER,
    "enclosure_fan_default": INTEGER,
    "approach_overshoot": NUMBER,
}
HINTS = {
    "name": "Shown in the machine drop-down",
    "header": "G-code lines at the start of every file, one per line; {feedrate} is replaced",
    "footer": "G-code lines at the end of every file, one per line",
    "laser_modes": "[option name] followed by its G-code lines",
    "power_modes": "[option name] followed by its G-code lines; empty if the laser has none",
    "air_assist": "[option name] followed by its G-code lines",
    "enclosure_fan": "G-code lines with {fan} (percent); empty if the machine has none",
    "burn_power": "Appended to a G1 move (mind the leading space): {power} = percent, {s} = 0-255",
    "feedrate": "mm/min, default feed of the header",
    "rapid_speed": "mm/s, lead-in travel moves of the drive post-processing",
    "acceleration": "mm/s², sets the lead-in / lead-out length of the drive post-processing",
    "over_drive_fit": "a, b, c, n of the over-drive length a + (b - a) / (1 + (speed / c)^n) in mm",
    "cylinder_laser_distance": "mm the surface may move away from the focus on a cylinder",
    "kerf_width": "mm cut width: default of the contour offset",
    "enclosure_fan_default": "% enclosure fan of a new process block",
    "approach_overshoot": "mm backlash compensation of Over Drive before every meander sweep",
}
FIELD_NAMES = [f.name for f in fields(machine.MachineProfile) if f.name in KINDS]


def default_value(name):
    f = machine.MachineProfile.__dataclass_fields__[name]
    return f.default_factory() if f.default_factory is not MISSING else f.default


def _number_text(value):
    value = float(value)
    return str(int(value)) if value.is_integer() else repr(value)


def to_text(kind, value):
    """The editable text of a field value."""
    if kind in (TEXT,):
        return str(value)
    if kind == LINES:
        return "\n".join(value)
    if kind == OPTIONS:
        blocks = []
        for option, lines in value.items():
            blocks.append("\n".join([f"[{option}]", *lines]))
        return "\n".join(blocks)
    if kind in (NUMBER, INTEGER):
        return _number_text(value)
    if kind == NUMBERS:
        return ", ".join(_number_text(v) for v in value)
    raise ValueError(kind)


def _json_number(value):
    return int(value) if float(value).is_integer() else float(value)


def from_text(kind, text):
    """The field value of an edited text; raises ValueError with a readable message."""
    if kind == TEXT:
        return text  # as typed: the leading space of burn_power belongs to the G-code
    if kind == LINES:
        return [line.rstrip() for line in text.splitlines() if line.strip()]
    if kind == OPTIONS:
        options = {}
        current = None
        for line in text.splitlines():
            if not line.strip():
                continue
            match = re.fullmatch(r"\s*\[(.+)\]\s*", line)
            if match:
                current = match.group(1).strip()
                if current in options:
                    raise ValueError(f"option [{current}] appears twice")
                options[current] = []
            elif current is None:
                raise ValueError(f"line {line.strip()!r} before the first [option name]")
            else:
                options[current].append(line.rstrip())
        return options
    if kind in (NUMBER, INTEGER):
        try:
            value = float(text.strip().replace(",", "."))
        except ValueError:
            raise ValueError(f"{text.strip()!r} is not a number") from None
        if kind == INTEGER:
            if not value.is_integer():
                raise ValueError(f"{text.strip()!r} is not a whole number")
            return int(value)
        return _json_number(value)
    if kind == NUMBERS:
        parts = [p for p in re.split(r"[,;\s]+", text.strip()) if p]
        try:
            return [_json_number(float(p)) for p in parts]
        except ValueError:
            raise ValueError(f"{text.strip()!r} is not a list of numbers") from None
    raise ValueError(kind)


def read_file(path):
    """The raw JSON of a profile file."""
    return json.loads(Path(path).read_text(encoding="utf-8"))


def file_values(raw):
    """Every editable field: the file value or, if the file does not have it, the built-in default."""
    return {name: raw.get(name, default_value(name)) for name in FIELD_NAMES}


def write_file(path, raw, values):
    """Write all fields in the usual order; keys of the file the program does not know stay at the end."""
    data = {name: values[name] for name in FIELD_NAMES}
    data.update({k: v for k, v in raw.items() if k not in data})
    Path(path).write_text(json.dumps(data, indent=4, ensure_ascii=False) + "\n", encoding="utf-8")


def _text_field_style():
    """The theme's input field look for QPlainTextEdit: its general QAbstractScrollArea rule (no border) comes later
    in the theme and would win, so the multi-line fields would not look editable."""
    import theme
    rules = []
    for selectors, body in re.findall(r"([^{}]+)\{([^}]*)\}", theme.render(theme.MODE)):
        selectors = re.sub(r"/\*.*?\*/", "", selectors, flags=re.S)
        own = [s.strip() for s in selectors.split(",") if s.strip().startswith("QPlainTextEdit")]
        if own:
            rules.append(f"{', '.join(own)} {{{body}}}")
    return "\n".join(rules)


class MachineProfileEditor(QtWidgets.QDialog):
    def __init__(self, parent=None, parser=None):
        super().__init__(parent)
        self.parser = parser
        self.setWindowTitle("Edit Machine Profiles")
        self.profiles = machine.load_profiles()  # fresh from the files
        self.raw = {}
        self.loaded = {}  # texts as loaded: to see unsaved changes
        self.editors = {}

        layout = QtWidgets.QVBoxLayout(self)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("Profile"))
        self.profile_combobox = QtWidgets.QComboBox()
        self.profile_combobox.addItems(list(self.profiles))
        top.addWidget(self.profile_combobox, 1)
        layout.addLayout(top)
        self.path_label = QtWidgets.QLabel()
        self.path_label.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path_label.setEnabled(False)  # dim: only information
        layout.addWidget(self.path_label)

        form_widget = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(form_widget)
        for name in FIELD_NAMES:
            kind = KINDS[name]
            if kind in (LINES, OPTIONS):
                editor = QtWidgets.QPlainTextEdit()
                editor.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
                editor.setFont(QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont))
                editor.setFixedHeight(editor.fontMetrics().lineSpacing() * (6 if kind == OPTIONS else 4) + 12)
            else:
                editor = QtWidgets.QLineEdit()
            editor.setToolTip(HINTS[name])
            label = QtWidgets.QLabel(name)
            label.setToolTip(HINTS[name])
            form.addRow(label, editor)
            self.editors[name] = editor
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(form_widget)
        layout.addWidget(scroll, 1)

        buttons = QtWidgets.QHBoxLayout()
        self.folder_button = QtWidgets.QPushButton("Open Folder")
        self.folder_button.clicked.connect(
            lambda: QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(machine.USER_DIR))))
        buttons.addWidget(self.folder_button)
        buttons.addStretch(1)
        self.cancel_button = QtWidgets.QPushButton("Cancel")
        self.cancel_button.clicked.connect(self.reject)
        self.save_button = QtWidgets.QPushButton("Save")
        self.save_button.setDefault(True)
        self.save_button.clicked.connect(self.save)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.save_button)
        layout.addLayout(buttons)

        active = parser.data_handler.machine_profile.name if parser is not None else None
        if active in self.profiles:
            self.profile_combobox.setCurrentText(active)
        self.shown_name = None
        self.profile_combobox.currentTextChanged.connect(self._profile_chosen)
        self.show_profile(self.profile_combobox.currentText())
        self.setStyleSheet(_text_field_style())
        self.resize(720, 760)

    # --- showing ---
    def show_profile(self, name):
        self.shown_name = name
        profile = self.profiles.get(name)
        if profile is None:
            return
        self.path_label.setText(str(profile.path))
        try:
            self.raw = read_file(profile.path)
        except Exception as e:  # e.g. broken JSON: show what the program loaded last
            log.error("Could not read %s: %s", profile.path, e)
            QtWidgets.QMessageBox.warning(self, "Machine Profile", f"Could not read {profile.path}:\n{e}")
            self.raw = {}
        values = file_values(self.raw)
        for field_name, editor in self.editors.items():
            text = to_text(KINDS[field_name], values[field_name])
            if isinstance(editor, QtWidgets.QPlainTextEdit):
                editor.setPlainText(text)
            else:
                editor.setText(text)
        self.loaded = self.texts()

    def texts(self):
        return {name: (e.toPlainText() if isinstance(e, QtWidgets.QPlainTextEdit) else e.text())
                for name, e in self.editors.items()}

    def has_changes(self):
        return self.texts() != self.loaded

    def _profile_chosen(self, name):
        if name == self.shown_name:
            return
        if self.has_changes():
            reply = QtWidgets.QMessageBox.question(
                self, "Unsaved Changes", f"Discard the changes of {self.shown_name!r}?",
                QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
                QtWidgets.QMessageBox.StandardButton.No)
            if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                self.profile_combobox.blockSignals(True)
                self.profile_combobox.setCurrentText(self.shown_name)
                self.profile_combobox.blockSignals(False)
                return
        self.show_profile(name)

    # --- saving ---
    def values(self):
        """The edited field values; raises ValueError listing every field that cannot be read."""
        values, errors = {}, []
        for name, text in self.texts().items():
            try:
                values[name] = from_text(KINDS[name], text)
            except ValueError as e:
                errors.append(f"{name}: {e}")
        if not errors:
            values["name"] = values["name"].strip()
        if not errors and not values["name"]:
            errors.append("name: must not be empty")
        if not errors and values["name"] != self.shown_name and values["name"] in self.profiles:
            errors.append(f"name: a profile {values['name']!r} exists already")
        if errors:
            raise ValueError("\n".join(errors))
        return values

    def save(self):
        try:
            values = self.values()
        except ValueError as e:
            QtWidgets.QMessageBox.warning(self, "Machine Profile", f"Not saved:\n{e}")
            return False
        path = self.profiles[self.shown_name].path
        try:
            write_file(path, self.raw, values)
        except OSError as e:
            QtWidgets.QMessageBox.warning(self, "Machine Profile", f"Could not write {path}:\n{e}")
            return False
        log.info("Machine profile %s saved", path)
        if self.parser is not None:
            active = self.parser.data_handler.machine_profile.name == self.shown_name
            # the edited profile in use: take over its new defaults; another one: keep the current settings
            self.parser.reload_machine_profiles(select=values["name"] if active else None, apply=active)
        self.accept()
        return True
