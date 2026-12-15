from PyQt6 import QtWidgets, QtCore
import CustomUiElements
from PyQt6.QtWidgets import QFileDialog
import numpy as np
import datetime
from pathlib import Path
from HelperClasses import HatchData
from core import gcode, machine, job_info
from core.postprocess import PostProcessor, apply_speed_and_power, make_process_blocks
import copy
import logging

log = logging.getLogger(__name__)


def _number(value):
    """A J0 coordinate: up to 9 decimals, no trailing zeros (0.0 -> 0). 9 decimals keep a turn on whole rotary
    ticks exact (e.g. 360 / 12288 = 0.029296875 deg), see docs/BILDHATCHER_SEAMS.md."""
    text = f"{float(value):.9f}".rstrip("0").rstrip(".")
    return "0" if text in ("", "-0") else text


# P10: speed / power formats: constant maximum, scaled by colour brightness, test structure steps
FORMATS = ["max", "scaled", "test"]

class Parser:
    def __init__(self, data_handler, gui):
        self.data_handler = data_handler
        self.post_processor = PostProcessor()
        self.gui = gui
        self.hatch_data = HatchData(None, None)

        # Initialize GUI elements from the preloaded PyQt6 GUI
        self.post_processing_combobox = gui.post_processing_combobox
        self.laser_mode_combobox = gui.laser_mode_combobox
        self.min_power_spinbox = gui.min_power_spinbox
        self.max_power_spinbox = gui.max_power_spinbox
        self.power_format_combobox = gui.power_format_combobox
        self.min_speed_spinbox = gui.min_speed_spinbox
        self.max_speed_spinbox = gui.max_speed_spinbox
        self.speed_format_combobox = gui.speed_format_combobox
        self.offset_x_spinbox = gui.offset_x_spinbox
        self.offset_y_spinbox = gui.offset_y_spinbox
        self.offset_z_spinbox = gui.offset_z_spinbox
        self.export_format_combobox = gui.export_format_combobox
        self.export_button = gui.export_button
        self.add_process_block_button = gui.add_process_block_button
        self.remove_process_block_button = gui.remove_process_block_button
        self.process_listWidget = gui.process_listWidget
        CustomUiElements.enable_rename(self.process_listWidget)  # right click -> Rename
        self.air_assist_combobox = gui.air_assist_combobox
        self.enclosure_fan_spinbox = gui.enclosure_fan_spinbox  # % of the process block (default: machine profile)
        self.power_mode_combobox = gui.power_mode_combobox

        # Set default values for spinboxes and comboboxes
        self.post_processing_combobox.addItems(["None", "Maximize Lines", "Constant Drive", "Over Drive"])
        self.power_format_combobox.addItems(FORMATS)
        self.speed_format_combobox.addItems(FORMATS)
        self.export_format_combobox.addItems([".jcode", ".gcode", ".txt"])

        # P5.1: machine profile selection; fills the mode drop-downs (shown in the toolbar, MainLayout)
        gui.machine_profile_label = QtWidgets.QLabel("Machine", gui)
        gui.machine_profile_label.hide()
        gui.machine_profile_combobox = QtWidgets.QComboBox(gui)
        gui.machine_profile_combobox.setToolTip("Machine profile (JSON files in " + str(machine.USER_DIR) + ")")
        self.machine_profile_combobox = gui.machine_profile_combobox
        self.machine_profile_combobox.currentTextChanged.connect(self.set_machine_profile)
        self.reload_machine_profiles()

        self.min_power_spinbox.setValue(0)
        self.max_power_spinbox.setValue(100)
        self.min_speed_spinbox.setValue(0)
        self.max_speed_spinbox.setValue(80)
        self.offset_x_spinbox.setValue(0)
        self.offset_y_spinbox.setValue(0)
        self.offset_z_spinbox.setValue(0)

        # Connect signals to methods
        self.export_button.clicked.connect(self.export_data)
        self.add_process_block_button.clicked.connect(lambda: self.add_process_block())
        self.remove_process_block_button.clicked.connect(self.remove_selected_process_block)

    def format_gcode_for_jcode(self, process_block):
        header = gcode.generate_gcode_header(process_block.machine)
        footer = gcode.generate_gcode_footer(process_block.machine)
        return "\n".join(header + gcode.generate_gcode(process_block) + footer)

    def all_process_blocks(self):
        """The process blocks of all entries of the list, in order (an entry holds the blocks of one hatching)."""
        blocks = []
        for index in range(self.process_listWidget.count()):
            blocks.extend(self.process_listWidget.item(index).data(QtCore.Qt.ItemDataRole.UserRole))
        return blocks

    def ask_export_path(self, caption, file_filter, extension):
        """Ask for the file name as usual; the export goes into a new folder of that name (without the extension):
        <chosen folder>/<name>/<name><extension>. All files of the export land there. Returns the full file path
        without the extension (the base of all file names), or None if cancelled."""
        savepath, _ = QFileDialog.getSaveFileName(
            caption=caption, filter=file_filter, directory="",
            options=QFileDialog.Option.DontConfirmOverwrite)  # the file is not written there: asked below
        if not savepath:
            return None
        chosen = Path(savepath)
        name = chosen.name[:-len(extension)] if chosen.name.lower().endswith(extension) else chosen.name
        if not name.strip(". "):
            QtWidgets.QMessageBox.critical(self.gui, "Error", "Please enter a file name.")
            return None
        folder = chosen.parent / name
        if folder.is_dir() and any(folder.iterdir()):
            answer = QtWidgets.QMessageBox.question(
                self.gui, "Folder exists",
                f"The folder\n{folder}\nalready exists and is not empty. Files with the same names are overwritten, "
                "other files stay.\n\nExport into it anyway?")
            if answer != QtWidgets.QMessageBox.StandardButton.Yes:
                return None
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            QtWidgets.QMessageBox.critical(self.gui, "Error", f"Could not create the folder\n{folder}\n\n{e}")
            return None
        return str(folder / name)

    def save_jcode(self, block_list=None):
        """J-code export: one .nc file per process block, each started by J0 (its offset and turn) and J1."""
        if block_list is None:
            block_list = self.all_process_blocks()
        if not block_list:
            QtWidgets.QMessageBox.critical(self.gui, "Error", "No Process Blocks available to save.")
            return

        # always a folder of its own: the J-code and the G-code files of all process blocks
        base_path = self.ask_export_path("Save J-code File", "J-code files (*.jcode);;All files (*.*)", ".jcode")
        if base_path is None:
            return
        savepath = base_path + '.jcode'
        digits = max(2, len(str(len(block_list))))
        lines = ['; This file was created by BildHatcher',
                 f'; Created: {datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}']
        files = [savepath]
        for number, block in enumerate(block_list, start=1):
            filename = f'{base_path}_block-{number:0{digits}d}.nc'
            x, y, z, r = (_number(v) for v in block.ref_position)
            lines.append(f"J0 X{x} Y{y} Z{z} R{r}")
            # relative to the .jcode: all files of the export are in one folder, it can be moved as a whole
            lines.append(f"J1 {Path(filename).name}")
            with open(filename, 'w') as file:
                file.write(self.format_gcode_for_jcode(block))
            files.append(filename)
        with open(savepath, 'w') as file:
            file.write(lines[0] + "\n" + lines[1] + "\n" + "".join("\n" + line for line in lines[2:]))
        self.write_job_info(base_path + "_info.txt", block_list, ".jcode", files)

    def write_job_info(self, path, block_list, export_format, files):
        """The info file next to every export: settings of all colours, process blocks, scan area, estimated time."""
        try:
            job_info.write_job_info(path, block_list, export_format, [Path(f).name for f in files])
        except Exception:
            log.exception("Could not write the job info %s", path)

    def save_gcode(self, block_list=None):
        """G-code export: all process blocks in one file. There is no J0: the offsets are added to the coordinates,
        a turn of the rotary axis is not possible (use .jcode)."""
        if block_list is None:
            block_list = self.all_process_blocks()
        if not block_list:
            QtWidgets.QMessageBox.critical(self.gui, "Error", "No Process Blocks available to save.")
            return
        for number, block in enumerate(block_list, start=1):
            if block.ref_position[3] != 0:
                QtWidgets.QMessageBox.critical(
                    self.gui, "Error", f"Process Block {number} needs a turn of the rotary axis "
                    f"({block.ref_position[3]:g}°).\nCannot save as single G-code file. Use .jcode instead.")
                return

        # always a folder of its own (as the J-code export)
        base_path = self.ask_export_path("Save G-code File", "G-code files (*.gcode);;All files (*.*)", ".gcode")
        if base_path is None:
            return
        savepath = base_path + ".gcode"
        full_gcode = gcode.generate_gcode_header(block_list[0].machine)
        for block in block_list:
            full_gcode += gcode.generate_gcode(block, with_offset=True)
        full_gcode += gcode.generate_gcode_footer(block_list[0].machine)
        with open(savepath, 'w') as file:
            file.write("\n".join(full_gcode))
        self.write_job_info(base_path + "_info.txt", block_list, ".gcode", [savepath])

    def automatic_jcode(self, db_color_palette, offset=(0, 0, 0)):
        self.get_handler_data()
        hatch_data = apply_speed_and_power(
            self.hatch_data, power_mode="db_based", speed_mode="db_based",
            db_color_palette=db_color_palette)
        blocks = make_process_blocks(
            hatch_data, offset, self.post_processor,
            post_processing=db_color_palette.post_processing,
            laser_mode=db_color_palette.laser_mode,
            air_assist=db_color_palette.air_assist,
            enclosure_fan=db_color_palette.enclosure_fan,
            power_mode=db_color_palette.power_mode,
            machine=self.data_handler.machine_profile)
        self.save_jcode(block_list=blocks)

    def reload_machine_profiles(self, select=None, apply=True):
        """(Re)read the profile files; keeps the current selection if it still exists (or selects `select`).
        apply=False: if the selection stays the same, its new state is used without resetting the defaults (kerf,
        fan, modes) in the UI, e.g. after another profile was edited."""
        active = self.data_handler.machine_profile.name
        current = select or self.machine_profile_combobox.currentText() or active
        self.profiles = machine.load_profiles()
        if not self.profiles:  # no readable file at all: fall back to the bundled default
            self.profiles = {self.data_handler.machine_profile.name: self.data_handler.machine_profile}
        combobox = self.machine_profile_combobox
        combobox.blockSignals(True)
        combobox.clear()
        combobox.addItems(list(self.profiles))
        index = combobox.findText(current)
        if index < 0:  # the chosen profile is gone: the default machine, not just the first name
            index = combobox.findText(machine.default_profile().name)
        combobox.setCurrentIndex(max(index, 0))
        combobox.blockSignals(False)
        name = combobox.currentText()
        if apply or name != active:
            self.set_machine_profile(name)
        else:
            self.data_handler.machine_profile = self.profiles[name]
            self._machine_profile_changed()

    def _machine_profile_changed(self):
        for callback in self.data_handler.machine_profile_callback_list:  # e.g. the expected block count
            callback()

    def choose_machine_profile(self):
        """Startup question: which machine is used? Cancel keeps the preselected profile."""
        names = [self.machine_profile_combobox.itemText(i) for i in range(self.machine_profile_combobox.count())]
        if not names:
            return
        current = max(self.machine_profile_combobox.currentIndex(), 0)
        name, ok = QtWidgets.QInputDialog.getItem(self.gui, "Machine Profile", "Which machine do you use?",
                                                  names, current, False)
        if ok and name:
            self.machine_profile_combobox.setCurrentText(name)

    def _reread_profile(self, name):
        """The profile `name` read again from its file, so edits are used without a restart. On a read error the
        last loaded state is kept (and the error is shown)."""
        profile = self.profiles.get(name)
        if profile is None or profile.path is None or not Path(profile.path).exists():
            return profile
        try:
            fresh = machine.MachineProfile.load(profile.path)
        except Exception as e:
            log.error("Could not reload machine profile %s: %s", profile.path, e)
            QtWidgets.QMessageBox.warning(self.gui, "Machine Profile",
                                          f"Could not reload {profile.path}:\n{e}\n\nThe last loaded state is used.")
            return profile
        fresh.name = name  # the combobox entry stays valid even if the name in the file was edited
        self.profiles[name] = fresh
        return fresh

    def set_machine_profile(self, name):
        profile = self._reread_profile(name)
        if profile is None:
            return
        self.data_handler.machine_profile = profile
        kerf = getattr(self.gui, "contour_kerf_spinbox", None)
        if kerf is not None:  # the contour offset defaults to the kerf of the machine
            kerf.setValue(profile.kerf_width)
        self.enclosure_fan_spinbox.setValue(int(profile.enclosure_fan_default))
        self.enclosure_fan_spinbox.setEnabled(bool(profile.enclosure_fan))  # a machine without enclosure fan
        for combobox, options in ((self.laser_mode_combobox, profile.laser_modes),
                                  (self.power_mode_combobox, profile.power_modes),
                                  (self.air_assist_combobox, profile.air_assist)):
            current = combobox.currentText()
            combobox.clear()
            combobox.addItems(list(options))
            combobox.setEnabled(bool(options))  # e.g. a laser without power modes
            if combobox.findText(current) >= 0:
                combobox.setCurrentText(current)
        self._machine_profile_changed()

    def apply_db_parameters(self, param, palette):
        """Build NC Data settings of a database colour: its constant laser power and speed ("max" format, as in the
        automatic mode) and the post processing / laser / air assist / power mode of its profile (material type).
        Options the active machine profile does not offer are left unchanged. The enclosure fan of the material type
        is taken over too."""
        for spinbox in (self.min_power_spinbox, self.max_power_spinbox):
            spinbox.setValue(int(round(float(param["laser_power"]))))
        for spinbox in (self.min_speed_spinbox, self.max_speed_spinbox):
            spinbox.setValue(int(round(float(param["speed"]))))
        self.power_format_combobox.setCurrentText("max")
        self.speed_format_combobox.setCurrentText("max")
        for combobox, value in ((self.post_processing_combobox, palette.post_processing),
                                (self.laser_mode_combobox, palette.laser_mode),
                                (self.air_assist_combobox, palette.air_assist),
                                (self.power_mode_combobox, palette.power_mode)):
            if combobox.findText(str(value)) >= 0:
                combobox.setCurrentText(str(value))
            elif combobox.count():  # (no options at all: the machine has no such setting)
                log.warning("%s '%s' of the colour profile is not available here", combobox.objectName(), value)
        fan = getattr(palette, "enclosure_fan", None)
        if fan is not None:
            self.enclosure_fan_spinbox.setValue(int(fan))

    def add_process_block(self):
        """The process blocks of the active hatching (one per hatch block) as one entry of the process list."""
        offset = [self.offset_x_spinbox.value(), self.offset_y_spinbox.value(), self.offset_z_spinbox.value()]
        self.get_handler_data()
        hatch_data = apply_speed_and_power(
            self.hatch_data,
            power_mode=self.power_format_combobox.currentText(),
            speed_mode=self.speed_format_combobox.currentText(),
            min_pwr=self.min_power_spinbox.value(), max_pwr=self.max_power_spinbox.value(),
            min_speed=self.min_speed_spinbox.value(), max_speed=self.max_speed_spinbox.value(),
            pwr_struc_num=self.gui.structnum_pwr_spinbox.value(),
            speed_struc_num=self.gui.structnum_speed_spinbox.value())
        blocks = make_process_blocks(
            hatch_data, offset, self.post_processor,
            post_processing=self.post_processing_combobox.currentText(),
            laser_mode=self.laser_mode_combobox.currentText(),
            air_assist=self.air_assist_combobox.currentText(),
            enclosure_fan=self.enclosure_fan_spinbox.value(),
            power_mode=self.power_mode_combobox.currentText(),
            machine=self.data_handler.machine_profile)
        name = self.hatch_data.type + (f" ({len(blocks)} Blocks)" if len(blocks) > 1 else "")
        list_item = QtWidgets.QListWidgetItem(name)
        list_item.setData(QtCore.Qt.ItemDataRole.UserRole, blocks)  # the process blocks of this entry
        self.process_listWidget.addItem(list_item)

    def remove_selected_process_block(self):
        '''Removes the selected process block from the QListWidget'''
        selected_items = self.process_listWidget.selectedItems()
        if not selected_items:
            return  # No item selected

        for item in selected_items:
            self.process_listWidget.takeItem(self.process_listWidget.row(item))  # Remove the selected item
            
    def save_txt(self):
        folder = QFileDialog.getExistingDirectory(caption="Select Folder")
        if not folder:
            return
        blocks = self.all_process_blocks()
        idx_code, files = [], []
        for number, block in enumerate(blocks, start=1):
            name = f"temp_block-{number}.txt"
            with open(folder + "/" + name, 'w') as file:
                file.write(gcode.generate_txt_code(block))
            idx_code.append(f"0 0 0 {name} {number}")  # B06: same name as the file written above
            files.append(name)
        with open(folder + "/temp_INDEX.txt", 'w') as file:
            file.write("\n".join(idx_code))
        if blocks:
            self.write_job_info(folder + "/temp_info.txt", blocks, ".txt", files + ["temp_INDEX.txt"])

    def export_data(self):
        format = self.export_format_combobox.currentText()
        if format == ".jcode":
            self.save_jcode()
        elif format == ".gcode":
            self.save_gcode()
        elif format == ".txt":
            self.save_txt()
        log.info("finished exporting")
    def get_handler_data(self):
        self.hatch_data = self.data_handler.hatch_data



