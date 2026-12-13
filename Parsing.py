from PyQt6 import QtWidgets, QtCore
import CustomUiElements
from PyQt6.QtWidgets import QFileDialog
import numpy as np
import datetime
from pathlib import Path
from HelperClasses import ProcessBlock, HatchData, HatchCluster
from core import gcode, machine, job_info
from core.postprocess import PostProcessor, apply_speed_and_power
import copy
import logging

log = logging.getLogger(__name__)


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
        self.iterations_spinbox = gui.iterations_spinbox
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
        self.iterations_spinbox.setValue(1)

        # Connect signals to methods
        self.export_button.clicked.connect(self.export_data)
        self.add_process_block_button.clicked.connect(lambda: self.add_process_block(self.iterations_spinbox.value()))
        self.remove_process_block_button.clicked.connect(self.remove_selected_process_block)

    def format_gcode_for_jcode(self, process_block, cluster_index):
        header = gcode.generate_gcode_header(process_block.machine)
        footer = gcode.generate_gcode_footer(process_block.machine)
        full_gcode = header
        full_gcode += gcode.generate_gcode(process_block, cluster_index)
        full_gcode += footer
        return "\n".join(full_gcode)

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

    def export_gcode_for_jcode(self, path, process_block:ProcessBlock, cluster_index):
        # Open a save file dialog
        savepath = path
        if savepath:
            with open(savepath, 'w') as file:
                file.write(self.format_gcode_for_jcode(process_block, cluster_index))
    
    def save_jcode(self, block_list = None):
        if block_list is None:
            block_list = []
            for block_idx in range(self.process_listWidget.count()):
                list_item = self.process_listWidget.item(block_idx)  # Get the item at the given index
                process_block = list_item.data(QtCore.Qt.ItemDataRole.UserRole)  # Retrieve the stored ProcessBlock object
                block_list.append(process_block)
            
        if not block_list:
            QtWidgets.QMessageBox.critical(self.gui, "Error", "No Process Blocks available to save.")
            return

        # always a folder of its own: the J-code and the G-code files of all clusters
        base_path = self.ask_export_path("Save J-code File", "J-code files (*.jcode);;All files (*.*)", ".jcode")
        if base_path is None:
            return
        savepath = base_path + '.jcode'
        with open(savepath, 'w') as file:
            file.write('; This file was created by BildHatcher\n')
            current_datetime = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            file.write(f'; Created: {current_datetime}\n')

        files = [savepath]
        #first loop over all process blocks
        for block_idx, process_block in enumerate(block_list):

            #loop over all iterations
            for block_iter in range(process_block.iterations):
                #loop over all hatch clusters. write to jcode and create separate gcode files for every cluster
                hatch_clusters = process_block.hatch_data.hatch_clusters
                for cluster_index, hatch_cluster in enumerate(hatch_clusters):
                    cluster_pos = hatch_cluster.ref_position
                    cluster_filename = f'{base_path}_block-{block_idx+1}_cluster-{cluster_index+1}.nc'
                    with open(savepath, 'a') as file:
                        file.write(f"\nJ0 X{cluster_pos[0]} Y{cluster_pos[1]} Z{cluster_pos[2]} R{cluster_pos[3]}")
                        # relative to the .jcode: all files of the export are in one folder, it can be moved as a whole
                        file.write(f"\nJ1 {Path(cluster_filename).name}")
                    
                    if block_iter > 0:
                        #in this case the gcode for this cluster was already created.
                        continue

                    #create gcode for every cluster here
                    self.export_gcode_for_jcode(cluster_filename, process_block, cluster_index)
                    files.append(cluster_filename)
        self.write_job_info(base_path + "_info.txt", block_list, ".jcode", files)

    def write_job_info(self, path, block_list, export_format, files):
        """The info file next to every export: settings of all colours, clusters, scan area, estimated time."""
        try:
            job_info.write_job_info(path, block_list, export_format, [Path(f).name for f in files])
        except Exception:
            log.exception("Could not write the job info %s", path)

    def save_gcode(self, block_list = None):

        #frist get all blocks so we can make a sanity check
        if block_list is None:
            block_list = []
            for block_idx in range(self.process_listWidget.count()):
                list_item = self.process_listWidget.item(block_idx)  # Get the item at the given index
                process_block = list_item.data(QtCore.Qt.ItemDataRole.UserRole)  # Retrieve the stored ProcessBlock object
                block_list.append(process_block)
        
        if not block_list:
            QtWidgets.QMessageBox.critical(self.gui, "Error", "No Process Blocks available to save.")
            return

        #santiy check if all clusters of all blocks use the wp as ref position
        ref_position = [0,0,0,0]

        for block_idx, process_block in enumerate(block_list):
            for cluster_index, hatch_cluster in enumerate(process_block.hatch_data.hatch_clusters):
                if not hatch_cluster.ref_position == ref_position:
                    QtWidgets.QMessageBox.critical(self.gui, "Error", f"Cluster {cluster_index+1} of Process Block {block_idx+1} has a non-zero reference position. \nCannot save as single G-code file. Use .jcode instead.")
                    return

        # always a folder of its own (as the J-code export)
        base_path = self.ask_export_path("Save G-code File", "G-code files (*.gcode);;All files (*.*)", ".gcode")
        if base_path is None:
            return
        savepath = base_path + ".gcode"

        #setup gcode
        header = gcode.generate_gcode_header(block_list[0].machine)
        footer = gcode.generate_gcode_footer(block_list[0].machine)
        full_gcode = header 
        #now loop over all process blocks and clusters and pack everything into a single gcode file
        for block_idx, process_block in enumerate(block_list):
        
            #loop over all iterations
            for block_iter in range(process_block.iterations):
                #loop over all hatch clusters. write to jcode and create separate gcode files for every cluster
                hatch_clusters = process_block.hatch_data.hatch_clusters
                for cluster_index, hatch_cluster in enumerate(hatch_clusters):

                    
                    full_gcode += gcode.generate_gcode(process_block, cluster_index)
        
        full_gcode += footer
        formated_gcode = "\n".join(full_gcode)

        with open(savepath, 'w') as file:
            file.write(formated_gcode)
        self.write_job_info(base_path + "_info.txt", block_list, ".gcode", [savepath])

    
    def automatic_jcode(self, db_color_palette, offset = [0,0,0]):
        post_processing = db_color_palette.post_processing
        laser_mode = db_color_palette.laser_mode
        enclosure_fan = db_color_palette.enclosure_fan
        air_assist = db_color_palette.air_assist
        power_mode = db_color_palette.power_mode

        self.get_handler_data()

        hatch_data = apply_speed_and_power(
            self.hatch_data, power_mode="db_based", speed_mode="db_based",
            db_color_palette=db_color_palette)
        
        process_block = self.post_processor.process_block(ProcessBlock(
            hatch_data,
            iterations=1,
            post_processing=post_processing,
            laser_mode=laser_mode,
            air_assist=air_assist,
            enclosure_fan=enclosure_fan,
            power_mode=power_mode,
            offset=offset,
            machine=self.data_handler.machine_profile)
        )

        self.save_jcode(block_list=[process_block])

    def reload_machine_profiles(self):
        """(Re)read the profile files; keeps the current selection if it still exists."""
        current = self.machine_profile_combobox.currentText() or self.data_handler.machine_profile.name
        self.profiles = machine.load_profiles()
        if not self.profiles:  # no readable file at all: fall back to the bundled default
            self.profiles = {self.data_handler.machine_profile.name: self.data_handler.machine_profile}
        self.machine_profile_combobox.blockSignals(True)
        self.machine_profile_combobox.clear()
        self.machine_profile_combobox.addItems(list(self.profiles))
        self.machine_profile_combobox.blockSignals(False)
        index = self.machine_profile_combobox.findText(current)
        if index < 0:  # the chosen profile is gone: the default machine, not just the first name
            index = self.machine_profile_combobox.findText(machine.default_profile().name)
        self.machine_profile_combobox.setCurrentIndex(max(index, 0))
        self.set_machine_profile(self.machine_profile_combobox.currentText())

    def set_machine_profile(self, name):
        profile = self.profiles.get(name)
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

    def add_process_block(self,iterations=1):
        '''Creates a process block from the active hatch data and puts it into the processListWidget'''
        post_processing = self.post_processing_combobox.currentText()
        laser_mode = self.laser_mode_combobox.currentText()
        air_assist = self.air_assist_combobox.currentText()
        power_mode = self.power_mode_combobox.currentText()
        offset = [
            self.offset_x_spinbox.value(),
            self.offset_y_spinbox.value(),
            self.offset_z_spinbox.value()
        ]

        self.get_handler_data()

        hatch_data = apply_speed_and_power(
            self.hatch_data,
            power_mode=self.power_format_combobox.currentText(),
            speed_mode=self.speed_format_combobox.currentText(),
            min_pwr=self.min_power_spinbox.value(), max_pwr=self.max_power_spinbox.value(),
            min_speed=self.min_speed_spinbox.value(), max_speed=self.max_speed_spinbox.value(),
            pwr_struc_num=self.gui.structnum_pwr_spinbox.value(),
            speed_struc_num=self.gui.structnum_speed_spinbox.value())
        process_block = self.post_processor.process_block(ProcessBlock(
            hatch_data, iterations, post_processing, laser_mode, air_assist=air_assist, power_mode=power_mode,
            enclosure_fan=self.enclosure_fan_spinbox.value(), offset=offset,
            machine=self.data_handler.machine_profile))
        list_item = QtWidgets.QListWidgetItem(f"{iterations}x {self.hatch_data.type}")
        list_item.setData(QtCore.Qt.ItemDataRole.UserRole, process_block)  # Store the process block in the item's data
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
        
        idx_code=[]
        for index in range(self.process_listWidget.count()):
            list_item = self.process_listWidget.item(index)  # Get the item at the given index
            process_block = list_item.data(QtCore.Qt.ItemDataRole.UserRole)  # Retrieve the stored ProcessBlock object

            block_path=folder + "/"+ 'temp' + f"_block-{index+1}.txt"
            txt_commands=gcode.generate_txt_code(process_block)
            with open(block_path, 'w') as file:
                file.write(txt_commands)
            
            idx_code.append(f"0 0 0 " + "temp" + f"_block-{index+1}.txt"+ f" {index+1}")  # B06: same name as the file written above
        #save the idx_code to file here
        idx_path=folder + "/"+ "temp" + "_INDEX.txt"
        idx_code="\n".join(idx_code)
        with open(idx_path, 'w') as file:
                file.write(idx_code)
        blocks = [self.process_listWidget.item(i).data(QtCore.Qt.ItemDataRole.UserRole)
                  for i in range(self.process_listWidget.count())]
        files = [f"temp_block-{i + 1}.txt" for i in range(len(blocks))] + ["temp_INDEX.txt"]
        if blocks:
            self.write_job_info(folder + "/temp_info.txt", blocks, ".txt", files)
    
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



