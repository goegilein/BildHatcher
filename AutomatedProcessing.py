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
        # cylinder hatching: block width, a row below the cylinder radius (the buttons move one row down)
        from NCDataGeneration import make_block_width_spinbox, make_block_count_field, connect_block_count, _move
        grid = gui.jcode_grid
        _move(grid, gui.load_material_profile_button, 5, 0)
        _move(grid, gui.automatic_gcode_file_button, 5, 1)
        label = QtWidgets.QLabel("Bl. width", objectName="automatic_cyl_block_width_label")
        label.setToolTip("Cylinder hatching: block width (mm)")
        self.automatic_cyl_block_width_spinbox = make_block_width_spinbox(
            gui, self.automatic_cyl_rad_spinBox, "automatic_cyl_block_width_spinbox")
        grid.addWidget(label, 3, 0)
        grid.addWidget(self.automatic_cyl_block_width_spinbox, 3, 1)
        self.automatic_hatch_mode_comboBox.currentTextChanged.connect(
            lambda text: self.automatic_cyl_block_width_spinbox.setEnabled(text != "Flat"))
        self.automatic_cyl_block_width_spinbox.setEnabled(self.automatic_hatch_mode_comboBox.currentText() != "Flat")
        # the expected number of blocks, below the block width
        count_label = QtWidgets.QLabel("Blocks", objectName="automatic_cyl_block_count_label")
        self.automatic_cyl_block_count_field = make_block_count_field(
            gui, self.automatic_cyl_rad_spinBox, "automatic_cyl_block_count_field")
        count_label.setToolTip(self.automatic_cyl_block_count_field.toolTip())
        grid.addWidget(count_label, 4, 0)
        grid.addWidget(self.automatic_cyl_block_count_field, 4, 1)
        self.refresh_block_count = connect_block_count(
            self.automatic_cyl_block_count_field, data_handler, self.automatic_hatch_mode_comboBox,
            self.automatic_cyl_rad_spinBox, self.automatic_cyl_block_width_spinbox)
        # Smart Hatching of the automatic mode: independent of the tick box in the Hatch section
        from NCDataGeneration import add_smart_hatching_checkbox
        self.smart_hatching_checkbox = add_smart_hatching_checkbox(
            gui, gui.jcode_grid, (gui.load_material_profile_button, gui.automatic_gcode_file_button),
            "automatic_smart_hatching_checkbox")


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
            cyl_block_width_mm = self.automatic_cyl_block_width_spinbox.value(),
            hatch_mode = self.automatic_hatch_mode_comboBox.currentText(),
            stepsize_mm=  0.1)
        if not hatched:  # failed or cancelled: do not export stale hatch data
            return

        self.parser.automatic_jcode(
            db_color_palette = palette,
            offset = [0,0,0]
        )