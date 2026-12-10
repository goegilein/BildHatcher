from PyQt6 import QtWidgets

class AutomatedProcessor:
    def __init__(self, data_handler, hatcher, parser, gui):
        self.data_handler = data_handler
        self.hatcher = hatcher
        self.parser = parser
        self.gui = gui

        #load the GUI
        #DB Settings
        self.load_material_profile_button = gui.load_material_profile_button
        self.load_material_profile_button.clicked.connect(self.load_material_profile)
        self.profiles = data_handler.color_profiles
        self.profiles.callbacks.append(self.show_profile)
        self.show_profile(data_handler.color_profile)

        #Hatching and Parsing Settings
        self.automatic_gcode_file_button = gui.automatic_gcode_file_button
        self.automatic_gcode_file_button.clicked.connect(self.automatic_gcode_file)
        self.automatic_post_processing_comboBox = gui.automatic_post_processing_comboBox
        self.automatic_post_processing_comboBox.addItems(["None", "Maximize Lines", "Constant Drive", "Over Drive"])
        self.automatic_hatch_mode_comboBox = gui.automatic_hatch_mode_comboBox
        self.automatic_hatch_mode_comboBox.addItems(["Flat", "CylEquidistX", "CylEquidistRad"])
        self.automatic_cyl_rad_spinBox = gui.automatic_cyl_rad_spinBox
        # cylinder hatching: cluster width, a row below the cylinder radius (the buttons move one row down)
        from NCDataGeneration import make_cluster_width_spinbox, _move
        grid = gui.jcode_grid
        _move(grid, gui.load_material_profile_button, 4, 0)
        _move(grid, gui.automatic_gcode_file_button, 4, 1)
        label = QtWidgets.QLabel("Cl. width", objectName="automatic_cyl_cluster_width_label")
        label.setToolTip("Cylinder hatching: cluster width (mm)")
        self.automatic_cyl_cluster_width_spinbox = make_cluster_width_spinbox(
            gui, self.automatic_cyl_rad_spinBox, "automatic_cyl_cluster_width_spinbox")
        grid.addWidget(label, 3, 0)
        grid.addWidget(self.automatic_cyl_cluster_width_spinbox, 3, 1)
        self.automatic_hatch_mode_comboBox.currentTextChanged.connect(
            lambda text: self.automatic_cyl_cluster_width_spinbox.setEnabled(text != "Flat"))
        self.automatic_cyl_cluster_width_spinbox.setEnabled(self.automatic_hatch_mode_comboBox.currentText() != "Flat")
        # Smart Hatching of the automatic mode: independent of the tick box in the Hatch section
        from NCDataGeneration import add_smart_hatching_checkbox
        self.smart_hatching_checkbox = add_smart_hatching_checkbox(
            gui, gui.jcode_grid, (gui.load_material_profile_button, gui.automatic_gcode_file_button),
            "automatic_smart_hatching_checkbox")
        # cylinder hatching: repeat the seam line of the cluster before (independent of the Hatch section)
        from NCDataGeneration import add_repeat_cluster_line_checkbox
        self.repeat_cluster_line_checkbox = add_repeat_cluster_line_checkbox(
            gui, gui.jcode_grid, (gui.load_material_profile_button, gui.automatic_gcode_file_button),
            "automatic_repeat_cluster_line_checkbox")
        self.automatic_hatch_mode_comboBox.currentTextChanged.connect(
            lambda text: self.repeat_cluster_line_checkbox.setEnabled(text != "Flat"))
        self.repeat_cluster_line_checkbox.setEnabled(self.automatic_hatch_mode_comboBox.currentText() != "Flat")


    def load_material_profile(self):
        self.profiles.choose()  # P8.5: sets the application-wide profile

    def show_profile(self, palette):
        """P9.9: the active profile is shown in the toolbar and in the tooltip of the profile button."""
        from ColorProfile import profile_name
        self.load_material_profile_button.setToolTip(f"Choose the color profile (active: {profile_name(palette)})")
    
    def automatic_gcode_file(self):
        palette = self.profiles.require()
        if palette is None:
            QtWidgets.QMessageBox.warning(self.gui, "No Profile Selected", "Please select a material profile first.")
            return
        choice = self.hatcher.confirm_masks_without_smart_hatching(self.smart_hatching_checkbox.isChecked(),
                                                                   self.smart_hatching_checkbox)
        if choice is None:
            return
        hatched = self.hatcher.create_hatching(
            mode="automatic",
            smart_hatching=choice == "smart",
            db_color_palette = palette,
            hatch_pattern = None,
            cyl_rad_mm = self.automatic_cyl_rad_spinBox.value(),
            cyl_cluster_width_mm = self.automatic_cyl_cluster_width_spinbox.value(),
            repeat_cluster_line = self.repeat_cluster_line_checkbox.isChecked(),
            hatch_mode = self.automatic_hatch_mode_comboBox.currentText(),
            stepsize_mm=  0.1)
        if not hatched:  # failed or cancelled: do not export stale hatch data
            return

        self.parser.automatic_jcode(
            db_color_palette = palette,
            offset = [0,0,0]
        )