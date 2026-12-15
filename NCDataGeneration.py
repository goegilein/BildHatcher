from PyQt6 import QtWidgets, QtCore
from PyQt6.QtWidgets import QFileDialog, QProgressDialog 
from PyQt6.QtCore import QObject, QThread, QEventLoop, pyqtSignal
import logging
import numpy as np
import random
import dataclasses
from HelperClasses import HatchData, HatchBlock
from core import hatching
from core import smart_hatch
from core import contours as contour_tools
from core.toolpath import Layer, polyline, X, Y, MOVE, MOVE_TRAVEL, MOVE_BURN
from core.approach import sweep_normals as approach_normals, wrap_normal
import ezdxf
from ezdxf import path as dxf_path

log = logging.getLogger(__name__)


DXF_TOLERANCE = 0.01  # mm, max. deviation of the flattened curves


def dxf_polylines(modelspace, tolerance=DXF_TOLERANCE):
    """2-D vertex arrays of all path-like entities of a DXF modelspace (closed shapes end at their start point)."""
    polylines = []
    for entity in modelspace:
        try:
            p = dxf_path.make_path(entity)
        except (TypeError, ValueError):
            continue  # entity type without a path representation
        for sub in p.sub_paths():
            vertices = np.array([(v.x, v.y) for v in sub.flattening(tolerance)])
            if len(vertices) >= 2:
                polylines.append(vertices)
    return polylines


def _pattern(hatch_pattern, hatch_angle, hatch_distance, step_size, center, ppm, hatch_mode, cyl_rad, rng,
             origin=None, extent=None, state=None, color=None):
    """(labels, target, progress) -> [line collection per pass] for one colour, None for an unknown pattern.
    RandomMeander draws its random angle here: once per colour, the same for every part of the colour.
    Cylinder blocks: origin (line space) / extent anchor the pattern on one grid for all blocks; state (a dict
    over all blocks) keeps the random values of a colour, so every block uses the same ones."""
    def kw(progress):
        return dict(hatch_mode=hatch_mode, cyl_rad=cyl_rad, progress=progress)

    def drawn(key, draw):
        return draw() if state is None else state.setdefault((key, color), draw())
    grid = {} if origin is None else {"origin": origin}
    make = _make_pattern(hatch_pattern, hatch_angle, hatch_distance, step_size, center, ppm, rng, origin, extent,
                         kw, drawn, grid)
    return make


def _make_pattern(hatch_pattern, hatch_angle, hatch_distance, step_size, center, ppm, rng, origin, extent, kw, drawn,
                  grid):
    def tagged(make, angle):  # how the colour is hatched (job info)
        make.info = {"pattern": hatch_pattern, "angle": angle, "distance_mm": hatch_distance / ppm}
        return make
    if hatch_pattern == "FixedMeander":
        return tagged(lambda lab, t, p: [hatching.meander(lab, t, center, ppm, hatch_angle, hatch_distance, step_size,
                                                          **kw(p), **grid)], hatch_angle)
    if hatch_pattern == "RandomMeander":
        theta = drawn("theta", lambda: np.floor(rng.uniform(0, 180)))  # one random angle per colour
        return tagged(lambda lab, t, p: [hatching.meander(lab, t, center, ppm, theta, hatch_distance, step_size,
                                                          **kw(p), **grid)], float(theta))
    if hatch_pattern == "CrossedMeander":
        return tagged(lambda lab, t, p: [hatching.meander(lab, t, center, ppm, hatch_angle + cross, hatch_distance,
                                                          step_size, **kw(p), **grid) for cross in (0, 90)],
                      hatch_angle)
    if hatch_pattern == "Circular":
        if origin is not None:
            grid["ring_seed"] = drawn("rings", lambda: rng.getrandbits(32))  # the start angles of the rings
        return tagged(lambda lab, t, p: [hatching.circular(lab, t, center, ppm, hatch_distance, step_size, rng=rng,
                                                           **kw(p), **grid)], None)
    if hatch_pattern == "Spiral":
        return tagged(lambda lab, t, p: [hatching.spiral(lab, t, center, ppm, hatch_distance, step_size, **kw(p),
                                                         **grid)], None)
    if hatch_pattern == "Radial":
        if origin is not None:
            grid["extent"] = extent
        return tagged(lambda lab, t, p: [hatching.radial(lab, t, center, ppm, hatch_distance, step_size, **kw(p),
                                                         **grid)], None)
    return None


def add_smart_hatching_checkbox(gui, grid, buttons, name):
    """The Smart Hatching tick box above the action buttons of a section grid (the buttons move one row down)."""
    return add_checkbox_row(gui, grid, buttons, name, "Smart Hatching",
                            "Smart Hatching: hatch the separate areas (clusters) of a colour one after the other "
                            "instead of running every line over the whole image - much shorter travel moves. "
                            "Hatch masks (Clustering) divide colours into further clusters.")


def add_checkbox_row(gui, grid, buttons, name, text, tooltip):
    """A tick box in its own row above the action buttons of a section grid (the buttons move one row down)."""
    checkbox = QtWidgets.QCheckBox(text, objectName=name)
    checkbox.setToolTip(tooltip)
    rows = [grid.getItemPosition(grid.indexOf(b)) for b in buttons]
    row = min(r[0] for r in rows)
    for button, (r, c, rs, cs) in zip(buttons, rows):
        grid.removeWidget(button)
        grid.addWidget(button, r + 1, c, rs, cs)
    grid.addWidget(checkbox, row, 0, 1, grid.columnCount())
    setattr(gui, name, checkbox)
    return checkbox


def make_block_width_spinbox(gui, like, name):
    """Cylinder hatching: the width (mm along x) of the blocks the image is cut into; 0 = no limit (shown as ∞).
    The laser distance of the machine always limits the blocks further."""
    spinbox = QtWidgets.QDoubleSpinBox(objectName=name)
    spinbox.setRange(0.0, 100000.0)
    spinbox.setDecimals(1)
    spinbox.setSingleStep(10.0)
    spinbox.setSpecialValueText("∞")
    spinbox.setValue(0.0)
    spinbox.setToolTip("Cylinder hatching: width of the blocks (mm along x) the image is cut into: one process "
                       "block each (one file, one turn of the rotary axis). "
                       "∞: no limit. The laser distance of the machine always splits blocks further.")
    spinbox.setMinimumSize(like.minimumSize())
    spinbox.setMaximumSize(like.maximumSize())
    spinbox.setSizePolicy(like.sizePolicy())
    spinbox.setAlignment(like.alignment())
    setattr(gui, name, spinbox)
    return spinbox


def _move(grid, widget, row, column, row_span=1, column_span=1):
    grid.removeWidget(widget)
    grid.addWidget(widget, row, column, row_span, column_span)


def block_ranges(width_px, ppm, radius_mm, max_angle_deg, block_width_mm=0):
    """Cylinder hatching: the x ranges [(start, end)] (pixels) of the blocks. The image is cut into blocks of
    block_width_mm (0: the whole image, the last one takes the rest); a block that covers more than max_angle_deg
    of the cylinder (laser distance) is split further into equal parts."""
    step = width_px if not block_width_mm else max(1, int(round(block_width_mm * ppm)))
    ranges = []
    for start in range(0, width_px, step):
        end = min(start + step, width_px)
        angle = (end - start) / ppm / (2 * np.pi * radius_mm) * 360
        if angle > max_angle_deg:
            parts = int(np.ceil(angle / max_angle_deg))
            part_px = int(np.ceil((end - start) / parts))
            ranges.extend((a, min(a + part_px, end)) for a in range(start, end, part_px))
        else:
            ranges.append((start, end))
    return ranges


def max_block_angle(radius_mm, laser_distance_mm):
    """Cylinder hatching: the largest angle (degrees) a block may cover so that its surface stays within
    laser_distance_mm of the focus."""
    return np.degrees(np.arccos(np.clip((radius_mm - laser_distance_mm) / radius_mm, -1, 1)) * 2)  # B26: clip


def expected_block_count(width_px, ppm, radius_mm, block_width_mm, laser_distance_mm):
    """Number of blocks (process blocks) cylinder hatching cuts the image into, as calculate_blocks; None if the
    image wraps more than once around the cylinder (or there is no image / radius)."""
    if not width_px or not ppm or radius_mm <= 0:
        return None
    if width_px / ppm / (2 * np.pi * radius_mm) * 360 > 360:
        return None
    return len(block_ranges(width_px, ppm, radius_mm, max_block_angle(radius_mm, laser_distance_mm), block_width_mm))


def make_block_count_field(gui, like, name):
    """A read-only field with the expected number of blocks (see connect_block_count)."""
    field = QtWidgets.QLineEdit(objectName=name)
    field.setReadOnly(True)
    field.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    field.setToolTip("Cylinder hatching: number of blocks (process blocks, one file and one turn each) the image "
                     "will be cut into, from the image width, cylinder radius, block width and the laser distance "
                     "of the machine profile")
    field.setMinimumSize(like.minimumSize())
    field.setMaximumSize(like.maximumSize())
    field.setSizePolicy(like.sizePolicy())
    field.setAlignment(like.alignment())
    setattr(gui, name, field)
    return field


def connect_block_count(field, data_handler, mode_combobox, radius_spinbox, width_spinbox, suffix=""):
    """Keep `field` at the expected block count: updated when the hatch mode, radius, block width, the image or the
    machine profile changes. suffix: after the number (no label beside the field). Returns the refresh function."""
    def refresh(*_):
        cylinder = mode_combobox.currentText() != "Flat"
        field.setEnabled(cylinder)
        image = data_handler.image_matrix
        if not cylinder:
            text = "1" + suffix
        elif image is None:
            text = "-"
        else:
            count = expected_block_count(image.shape[1], data_handler.pixel_per_mm, radius_spinbox.value(),
                                         width_spinbox.value(),
                                         data_handler.machine_profile.cylinder_laser_distance)
            text = "> 360°" if count is None else f"{count}{suffix}"
        field.setText(text)

    mode_combobox.currentTextChanged.connect(refresh)
    radius_spinbox.valueChanged.connect(refresh)
    width_spinbox.valueChanged.connect(refresh)
    for callbacks in (data_handler.image_changed_callback_list, data_handler.image_resized_callback_list,
                      data_handler.image_shape_changed_callback_list, data_handler.machine_profile_callback_list):
        callbacks.append(refresh)
    refresh()
    return refresh


MEANDER_PATTERNS = ("FixedMeander", "RandomMeander", "CrossedMeander")


def _to_layer(color, line_collection, hatch=None, approach=None):
    """One hatched colour: list of row lists -> Layer with polyline arrays (hatch: how it was hatched, approach: the
    sweep normals of core.approach)."""
    return Layer((int(color[0]), int(color[1]), int(color[2])), [polyline(rows) for rows in line_collection],
                 hatch=dict(hatch) if hatch else None, approach=approach)

'''
This module contains the Hatcher class, which is responsible for generating hatching patterns based on the input image and user settings. 
It includes methods for creating different hatch patterns, calculating cylinder blocks for hatching, and managing the hatching process in a separate thread to keep the GUI responsive.

DATA-ARCHITECTURE (see core/toolpath.py):
- HatchData: a list of HatchBlocks and a type description.
- HatchBlock: one part of the image (cylindrical hatching may split the image). `data` is a list of Layers,
  plus the input image matrix of the block, its reference position and the cylinder radius.
- Layer: all polylines of one colour, with colour, speed and power of that colour.
- Polyline: float ndarray (N, 4) with rows (x, y, z, move) in mm; move is MOVE_TRAVEL / MOVE_BURN / MOVE_RAPID.
'''

class Hatcher(QObject):  # QObject so worker signals are delivered on the GUI thread
    def __init__(self, data_handler, gui):
        super().__init__()
        self.data_handler = data_handler
        self.gui = gui
        self.hatch_data = HatchData([], "")
        self.image_matrix = None
        self.open_contours = []  # core.contours.find_open_contours of the last contour toolpath
        self.pixel_per_mm = None
        self.hatching_cancelled = False
        self._last_progress = 0
        self.center_for_hatch = None  # Center of the image for Hatching

        # Initialize GUI elements from the preloaded PyQt6 GUI
        self.hatch_pattern_combobox = gui.hatch_pattern_combobox
        self.hatch_angle_spinbox = gui.hatch_angle_spinbox
        self.hatch_dist_mode_combobox = gui.hatch_dist_mode_combobox
        self.hatch_dist_min_spinbox = gui.hatch_dist_min_spinbox
        self.hatch_dist_max_spinbox = gui.hatch_dist_max_spinbox
        self.hatch_mode_combobox = gui.hatch_mode_combobox
        self.cyl_rad_spinbox = gui.cyl_rad_spinbox
        self.hatch_image_button = gui.hatch_image_button
        self.hatch_precision_spinbox = gui.hatch_precision_spinbox

        self.create_contours_button = gui.create_contours_button
        self.contour_source_combobox = gui.contour_source_combobox

        # P4.4: random seed for RandomMeander / Circular (0 = new random pattern every time; widget in the .ui, P10)
        self.random_seed_spinbox = gui.random_seed_spinbox

        # Initialize combobox values
        self.hatch_pattern_combobox.addItems(["FixedMeander", "RandomMeander", "CrossedMeander", "Circular", "Spiral", "Radial"])
        self.hatch_dist_mode_combobox.addItems(["ColorRanged", "Fixed"])
        self.hatch_mode_combobox.addItems(["Flat", "CylEquidistX", "CylEquidistRad"])
        self.contour_source_combobox.addItems(["Image", ".dxf File"])
        # kerf of the laser: image contours are moved half of it away from the shapes (default: machine profile)
        gui.contour_kerf_label = QtWidgets.QLabel("Kerf", objectName="contour_kerf_label")
        self.contour_kerf_spinbox = QtWidgets.QDoubleSpinBox(objectName="contour_kerf_spinbox")
        self.contour_kerf_spinbox.setRange(0.0, 10.0)
        self.contour_kerf_spinbox.setDecimals(3)
        self.contour_kerf_spinbox.setSingleStep(0.01)
        self.contour_kerf_spinbox.setSuffix(" mm")
        self.contour_kerf_spinbox.setValue(self.data_handler.machine_profile.kerf_width)
        tip = ("Kerf (cut width) of the laser. Contours from the image are moved half of it away from the shapes "
               "(outlines outwards, holes inwards), so the cut edge lies on the shape edge. 0: no offset. "
               "Default from the machine profile.")
        gui.contour_kerf_label.setToolTip(tip)
        self.contour_kerf_spinbox.setToolTip(tip)
        gui.contour_kerf_spinbox = self.contour_kerf_spinbox
        gui.contour_create_grid.addWidget(gui.contour_kerf_label, 1, 0)
        gui.contour_create_grid.addWidget(self.contour_kerf_spinbox, 1, 1)

        # Set default values for spinboxes
        self.hatch_angle_spinbox.setValue(45.0)
        self.hatch_dist_min_spinbox.setValue(300)
        self.hatch_dist_max_spinbox.setValue(700)
        self.cyl_rad_spinbox.setValue(100)
        self.hatch_precision_spinbox.setValue(0.01)  # P12.14: 10 um

        # cylinder hatching: block width next to the cylinder radius, the precision in its own row below
        grid = gui.hatch_grid
        _move(grid, gui.hatch_image_button, 7, 0, 1, 2)
        _move(grid, gui.load_db_hatch_settings_button, 7, 2)
        _move(grid, gui.cyl_rad_label, 4, 1)
        _move(grid, self.cyl_rad_spinbox, 5, 1)
        _move(grid, gui.hatch_precision_label, 6, 0)
        _move(grid, self.hatch_precision_spinbox, 6, 1)
        gui.cyl_block_width_label = QtWidgets.QLabel("Bl. width", objectName="cyl_block_width_label")
        gui.cyl_block_width_label.setToolTip("Cylinder hatching: block width (mm)")
        self.cyl_block_width_spinbox = make_block_width_spinbox(gui, self.cyl_rad_spinbox,
                                                                    "cyl_block_width_spinbox")
        grid.addWidget(gui.cyl_block_width_label, 4, 2)
        grid.addWidget(self.cyl_block_width_spinbox, 5, 2)
        # the expected number of blocks, beside the precision (below the block width)
        self.cyl_block_count_field = make_block_count_field(gui, self.cyl_rad_spinbox, "cyl_block_count_field")
        grid.addWidget(self.cyl_block_count_field, 6, 2)
        self.refresh_block_count = connect_block_count(self.cyl_block_count_field, data_handler,
                                                       self.hatch_mode_combobox, self.cyl_rad_spinbox,
                                                       self.cyl_block_width_spinbox, suffix=" Bl.")

        # Smart Hatching (one tick box here, an independent one in the Automation section)
        self.smart_hatching_checkbox = add_smart_hatching_checkbox(
            gui, gui.hatch_grid, (gui.hatch_image_button, gui.load_db_hatch_settings_button), "smart_hatching_checkbox")
        # Clustering section: () -> [(colour (r, g, b), bool mask (H, W) in image orientation)] of the active image
        self.hatch_masks_provider = None

        # Connect signals to methods
        self.hatch_pattern_combobox.currentTextChanged.connect(self.update_angle_entry_state)
        self.hatch_dist_mode_combobox.currentTextChanged.connect(self.update_hatch_dist_mode_state)
        self.hatch_mode_combobox.currentTextChanged.connect(self.update_hatch_mode_state)
        self.hatch_image_button.clicked.connect(lambda: self.create_hatching(mode = "manual"))
        self.create_contours_button.clicked.connect(self.create_contours)

        # Initialize the state of the UI based on default selections
        self.update_angle_entry_state()
        self.update_hatch_dist_mode_state()
        self.update_hatch_mode_state()

    def update_angle_entry_state(self, *args):
        # Enable hatch angle spinbox only for FixedMeander or CrossedMeander patterns
        text = self.hatch_pattern_combobox.currentText()
        if text in ["FixedMeander", "CrossedMeander"]:
            self.hatch_angle_spinbox.setEnabled(True)
        else:
            self.hatch_angle_spinbox.setEnabled(False)

    def update_hatch_dist_mode_state(self, *args):
        # Enable/disable the maximum hatch distance spinbox based on the selected mode
        text = self.hatch_dist_mode_combobox.currentText()
        if text == "Fixed":
            self.hatch_dist_max_spinbox.setEnabled(False)
        else:
            self.hatch_dist_max_spinbox.setEnabled(True)

    def update_hatch_mode_state(self, *args):
        # Enable/disable the cylinder radius spinbox based on the selected hatch mode
        text = self.hatch_mode_combobox.currentText()
        self.cyl_rad_spinbox.setEnabled(text != "Flat")
        self.cyl_block_width_spinbox.setEnabled(text != "Flat")

    def calculate_blocks(self, hatch_mode, workpiece_radius, block_width_mm=0):
        hatch_data= HatchData([], "")
        image_matrix = self.image_matrix #np.flipud(self.image_matrix)

        if hatch_mode in ["CylEquidistX", "CylEquidistRad"]:

            # Check if the image ist too large for cylindrical hatching (Laser Distance has to be maintained). Dive then.
            image_width_px = image_matrix.shape[1]
            image_with_mm = image_width_px / self.pixel_per_mm
            z_dist = self.data_handler.machine_profile.cylinder_laser_distance  # mm the surface may leave the focus
            radius_mm = workpiece_radius
            
            #calculate the maximum angle allowed to maintain laser distance
            max_angle_allowed = max_block_angle(radius_mm, z_dist)

            #calculate the angle that the image would cover on the cylinder
            max_angle_image=image_with_mm/(2*np.pi*radius_mm)*360
            if max_angle_image>360:
                return None
            
            #get the center of the image_matrix for hatching
            if self.center_for_hatch is None:
                self.center_for_hatch = [(image_matrix.shape[1]-1)/2,
                                (image_matrix.shape[0]-1)/2]
            
            # blocks of the chosen width; the laser distance always splits further
            ranges = block_ranges(image_width_px, self.pixel_per_mm, radius_mm, max_angle_allowed, block_width_mm)
            if len(ranges) > 1:
                for start_x, end_x in ranges:
                    block_matrix = image_matrix[:, start_x:end_x]
                    # pixel i covers [i - 0.5, i + 0.5]: the middle of the block is (start + end - 1) / 2, as its
                    # hatch centre below (was (start + end) / 2: every block turned by half a pixel)
                    block_mid_x_rel_to_image_center = ((start_x + end_x - 1) / 2 - self.center_for_hatch[0]) / self.pixel_per_mm
                    angle_for_block_mid = (block_mid_x_rel_to_image_center/(2*radius_mm*np.pi) * 360) #*-1 #invert angle for correct rotation direction
                    ref_position = [0, 0, 0, angle_for_block_mid]  # x, y, z, rotation
                    block_center = [(block_matrix.shape[1]-1)/2, self.center_for_hatch[1], 0]
                    strip = HatchBlock(None, block_matrix, ref_position, block_center, radius_mm)
                    strip.pixel_offset = start_x  # (hatch masks are cut like the image)
                    hatch_data.blocks.append(strip)
                self._set_grid(hatch_data.blocks, ranges, hatch_mode, radius_mm)
                return hatch_data
        else:
            radius_mm = 0  # Not used for non-cylindrical hatching

        #if not cylindrical hatching or image fits within laser distance, return a single block
        hatch_data.blocks.append(HatchBlock(None, image_matrix, ref_position=[0,0,0,0], block_center=self.center_for_hatch, cylinder_radius=radius_mm))
        if hatch_mode in ["CylEquidistX", "CylEquidistRad"]:
            self._set_grid(hatch_data.blocks, None, hatch_mode, radius_mm)

        return hatch_data

    def _set_grid(self, blocks, ranges, hatch_mode, radius_mm):
        """Cylinder hatching: one pattern grid over all blocks. Every block gets `grid_origin`, the hatch centre
        of the image in its line space (hatching.to_line_x), and `grid_extent`, the largest distance (pixels) from
        the hatch centre to a corner of the image.
        CylEquidistRad: the line space is the image (arc length), the grid runs on exactly. CylEquidistX: every
        block has its own projection; the origin is carried from block to block so that the line distance in
        projection is kept across the border (gap = rest before the border in the one + rest after it in the other
        projection)."""
        height, width = self.image_matrix.shape[:2]
        xg, yc = float(self.center_for_hatch[0]), float(self.center_for_hatch[1])
        extent = max(np.hypot(x - xg, y - yc) for x in (-0.5, width - 0.5) for y in (-0.5, height - 0.5))
        if ranges is None:
            ranges = [(0, width)]
            mids = [xg]  # one block: centred on the hatch centre
        else:
            mids = [(end - start - 1) / 2 for start, end in ranges]
        cyl_rad = radius_mm * self.pixel_per_mm

        def line_x(c, x):  # x in block c's pixels -> its line space
            return float(hatching.to_line_x(x, mids[c], cyl_rad, hatch_mode))
        anchor = next((c for c, (start, end) in enumerate(ranges) if start - 0.5 <= xg < end - 0.5),
                      0 if xg < 0 else len(ranges) - 1)
        origins = [0.0] * len(ranges)
        origins[anchor] = line_x(anchor, xg - ranges[anchor][0])
        for c in range(anchor + 1, len(ranges)):
            border = ranges[c - 1][1] - ranges[c - 1][0] - 0.5
            origins[c] = origins[c - 1] + line_x(c, -0.5) - line_x(c - 1, border)
        for c in range(anchor - 1, -1, -1):
            border = ranges[c][1] - ranges[c][0] - 0.5
            origins[c] = origins[c + 1] - (line_x(c + 1, -0.5) - line_x(c, border))
        for block, origin in zip(blocks, origins):
            block.grid_origin = [origin, yc]
            block.grid_extent = float(extent)

    def collect_hatch_settings(self, mode="manual", **overrides):
        """Read all hatch parameters from the GUI. Must run on the GUI thread."""
        settings = dict(
            mode=mode,
            db_color_palette=None,
            hatch_pattern=self.hatch_pattern_combobox.currentText(),
            hatch_angle=self.hatch_angle_spinbox.value(),
            hatch_dist_mode="Fixed" if mode == "automatic" else self.hatch_dist_mode_combobox.currentText(),
            hatch_dist_min=self.hatch_dist_min_spinbox.value(),
            hatch_dist_max=self.hatch_dist_max_spinbox.value(),
            cyl_rad_mm=self.cyl_rad_spinbox.value(),
            cyl_block_width_mm=self.cyl_block_width_spinbox.value(),
            hatch_mode=self.hatch_mode_combobox.currentText(),
            stepsize_mm=self.hatch_precision_spinbox.value(),
            random_seed=self.random_seed_spinbox.value(),
            smart_hatching=self.smart_hatching_checkbox.isChecked(),
        )
        settings.update(overrides)
        # hatch masks only cut colours into clusters with Smart Hatching (read here: GUI thread)
        settings["hatch_masks"] = self.active_hatch_masks() if settings["smart_hatching"] else []
        return settings

    def active_hatch_masks(self):
        """[(colour, bool mask in image orientation)] of the Clustering section for the active image."""
        if self.hatch_masks_provider is None:
            return []
        return [(tuple(int(v) for v in color), mask) for color, mask in self.hatch_masks_provider()]

    def confirm_masks_without_smart_hatching(self, smart_hatching, enable_smart=None):
        """Hatch masks exist but Smart Hatching is off: they would be ignored. Ask before hatching.
        Returns "smart" (hatch with Smart Hatching), "plain" (hatch without the masks) or None (cancel)."""
        if smart_hatching or not self.active_hatch_masks():
            return "plain" if not smart_hatching else "smart"
        box = QtWidgets.QMessageBox(self.gui)
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.setWindowTitle("Hatch masks are not used")
        box.setText("This image has hatch masks (Clustering), but Smart Hatching is off.\n\n"
                    "Hatch masks only divide colours into clusters with Smart Hatching.")
        smart = box.addButton("Use Smart Hatching", QtWidgets.QMessageBox.ButtonRole.AcceptRole)
        plain = box.addButton("Hatch without masks", QtWidgets.QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(smart)
        box.exec()
        if box.clickedButton() is smart:
            if enable_smart is not None:
                enable_smart.setChecked(True)
            return "smart"
        if box.clickedButton() is plain:
            return "plain"
        return None

    def create_hatching(self, mode="manual", **overrides):
        """Start hatching in a worker thread. In automatic mode this blocks until the worker is done
        and returns True if a result was produced."""
        if mode == "manual":
            choice = self.confirm_masks_without_smart_hatching(self.smart_hatching_checkbox.isChecked(),
                                                               self.smart_hatching_checkbox)
            if choice is None:
                return None
        settings = self.collect_hatch_settings(mode, **overrides)

        self.progress_dialog= QProgressDialog("Hatching in progress...", "Cancel", 0, 100, self.gui)
        self.progress_dialog.setWindowTitle("Creating Hatch Pattern")
        self.progress_dialog.setModal(True)

        self.hatching_cancelled = False
        self._last_progress = 0
        self._hatch_result = None
        self._hatch_error = None


        self.worker = HatchingWorker(self, settings)
        self.worker.progress.connect(self.progress_dialog.setValue)
        # single completion slot (QThread.finished is always emitted, also on error/cancel) -> deterministic order
        self.worker.finished.connect(self._on_worker_done)
        self.progress_dialog.canceled.connect(self.cancel_hatching)

        self._worker_done = False
        self._wait_loop = QEventLoop() if mode == "automatic" else None
        self.worker.start()
        self.progress_dialog.show()
        if self._wait_loop is not None:
            if not self._worker_done:
                self._wait_loop.exec()
            self._wait_loop = None
            return self._hatch_result is not None
        return None

    def create_hatching_worker(self, mode="manual", db_color_palette=None, hatch_pattern=None, hatch_angle=None,
                               hatch_dist_mode="Fixed", hatch_dist_min=None, hatch_dist_max=None, cyl_rad_mm=None,
                               cyl_block_width_mm=0, hatch_mode=None, stepsize_mm=None, random_seed=0, smart_hatching=False,
                               hatch_masks=()):
        """Runs in the worker thread: must not touch any widget."""
        try:
            self.get_handler_data()
            self._report_progress(0)

            #check if hatching was cancelled
            if self.hatching_cancelled:
                return None

            #divide the image into blocks to hatch (cylinder) and store in the output format already, then loop over them
            hatch_data = self.calculate_blocks(hatch_mode, cyl_rad_mm, cyl_block_width_mm)
            if hatch_data is None:
                self._hatch_error = "The image is too wide to be wrapped around the cylinder (more than 360 degrees)."
                return None

            rng = random.Random(random_seed) if random_seed else random
            pattern_state = {} if hatch_mode in ["CylEquidistX", "CylEquidistRad"] else None  # same values in all blocks
            for idx, block in enumerate(hatch_data.blocks):
                block_progress = (idx+1)/len(hatch_data.blocks)*100
                #first get the colors of the block (as label image, transparent = -1)
                labels, color_list = hatching.label_colors(block.input_matrix)
                masks = self._block_masks(hatch_masks, block, labels.shape) if smart_hatching else {}
                block.data = self.hatch_block(
                    smart_hatching=smart_hatching,
                    color_masks=masks,
                    labels = labels,
                    block_center = block.block_center,
                    mode=mode,
                    color_list=color_list,
                    hatch_pattern=hatch_pattern,
                    hatch_angle=hatch_angle,
                    hatch_dist_mode=hatch_dist_mode,
                    hatch_dist_min=hatch_dist_min,
                    hatch_dist_max=hatch_dist_max,
                    cyl_rad_mm=cyl_rad_mm,
                    hatch_mode=hatch_mode,
                    stepsize_mm=stepsize_mm,
                    db_color_palette=db_color_palette,
                    block_progress = block_progress,
                    rng = rng,
                    grid_origin=getattr(block, "grid_origin", None),
                    grid_extent=getattr(block, "grid_extent", None),
                    pattern_state=pattern_state,
                )
                if block.data == 0 or block.data is None:
                    return None

            if mode == "automatic":
                hatch_data.type = "Image: database profile"
            else:
                hatch_data.type = f"Image: {hatch_pattern} with {hatch_dist_mode} Lines"
            if smart_hatching:
                hatch_data.type += ", smart"

            #check if hatching was cancelled
            if self.hatching_cancelled:
                return None
            if hatch_mode in ["CylEquidistX", "CylEquidistRad"]:
                for block in hatch_data.blocks:
                    block.data = self.make_hatch_cylindrical(block.data, cyl_rad_mm)
                hatch_data.type += f" and {hatch_mode}"
            height_px, width_px = self.image_matrix.shape[:2]
            cylinder = hatch_mode in ["CylEquidistX", "CylEquidistRad"]
            hatch_data.settings = {
                "mode": "automatic (colour profile)" if mode == "automatic" else "manual",
                "hatch mode": hatch_mode,
                "cylinder radius (mm)": cyl_rad_mm if cylinder else None,
                "block width (mm)": (cyl_block_width_mm or "unlimited") if cylinder else None,
                "line distance mode": None if mode == "automatic" else hatch_dist_mode,
                "precision (mm)": stepsize_mm,
                "smart hatching": "on" if smart_hatching else "off",
                "random seed": random_seed or "new every time",
                "image": f"{width_px} x {height_px} px, {width_px / self.pixel_per_mm:.2f} x "
                         f"{height_px / self.pixel_per_mm:.2f} mm ({self.pixel_per_mm:.3f} px/mm)",
            }
            return hatch_data

        except Exception as e:
            log.exception("Error hatching")
            self._hatch_error = str(e)
            return None

    def _block_masks(self, hatch_masks, block, shape):
        """{colour: [bool masks]} cut and flipped like the block's image (row 0 = bottom row)."""
        offset = getattr(block, "pixel_offset", 0)
        out = {}
        for color, mask in hatch_masks or ():
            flipped = np.flipud(np.asarray(mask, dtype=bool))[:, offset:offset + shape[1]]
            if flipped.shape == shape and flipped.any():
                out.setdefault(tuple(color), []).append(flipped)
        return out

    def _report_progress(self, value):
        """Emit progress (0-100) only when it increased, to keep signal traffic low."""
        value = int(value)
        if value > self._last_progress and not self.hatching_cancelled:
            self._last_progress = value
            self.worker.progress.emit(value)

    def hatching_finished(self, result):
        self._hatch_result = result
        if result:
            self.hatch_data = result
            self.set_handler_data()

    def _on_worker_done(self):
        self._worker_done = True
        self.progress_dialog.canceled.disconnect(self.cancel_hatching)  # close() emits canceled
        self.progress_dialog.close()
        if not self.hatching_cancelled:
            self.hatching_finished(self.worker.result)
            if self.worker.result is None:
                QtWidgets.QMessageBox.warning(self.gui, "Hatching failed", self._hatch_error or "Hatching produced no result.")
        if self._wait_loop is not None:
            self._wait_loop.quit()

    def cancel_hatching(self):
        if not hasattr(self, 'worker'):
            return
        self.hatching_cancelled = True
        # keep QThread.finished connected: it closes the dialog and ends the automatic-mode wait loop
        self.worker.progress.disconnect()
        self.worker.wait()

    def apply_db_parameters(self, param):
        """P12.14: the hatch settings of a colour of the colour database (pattern, angle, fixed line distance)."""
        if self.hatch_pattern_combobox.findText(param["hatch_pattern"]) >= 0:
            self.hatch_pattern_combobox.setCurrentText(param["hatch_pattern"])
        self.hatch_angle_spinbox.setValue(float(param["hatch_angle"]))
        self.hatch_dist_mode_combobox.setCurrentText("Fixed")  # a database colour has one line distance
        self.hatch_dist_min_spinbox.setValue(int(round(float(param["hatch_distance"]))))

    def load_settings_from_profile(self, profiles, parser=None):
        """Choose a colour of the active colour profile and take over its hatch settings; if the user leaves the
        dialog's tick box on, `parser` (Parsing.Parser) also takes over its Build NC Data settings."""
        from ColorProfile import pick_parameter_dialog
        palette = profiles.require()
        if palette is None:
            return None
        param, apply_nc = pick_parameter_dialog(self.gui, palette)
        if param is not None:
            self.apply_db_parameters(param)
            if apply_nc and parser is not None:
                parser.apply_db_parameters(param, palette)
        return param

    def hatch_block(self, labels, block_center, mode="manual", color_list=None, hatch_pattern="RandomMeander", hatch_angle=90, hatch_dist_mode="ColorRanged", hatch_dist_min=300, hatch_dist_max=700, cyl_rad_mm = 100, hatch_mode = "Flat", stepsize_mm = 0.1, db_color_palette=None, block_progress=0, rng=random, smart_hatching=False, color_masks=None, grid_origin=None, grid_extent=None, pattern_state=None):
        """Hatch every colour of one block. labels: label image from hatching.label_colors, color_list: its colours.
        smart_hatching: the separate clusters of a colour one after the other (core.smart_hatch), color_masks:
        {colour: [bool masks]} hatch masks that cut a colour into further clusters.
        grid_origin / grid_extent / pattern_state (cylinder): the pattern on one grid over all blocks
        (see _set_grid), every colour worked in +x direction - the direction of rotation."""
        hatched_block = []
        position = None  # Smart Hatching: where the laser is (mm), the next cluster is the nearest
        cyl_rad = cyl_rad_mm * self.pixel_per_mm
        center = block_center
        step_size = stepsize_mm * self.pixel_per_mm  # Step size in pixels

        for color_index, color in enumerate(color_list):
            #check if hatching was cancelled
            if self.hatching_cancelled:
                return None

            #if mode is automatic, get hatch settings from best fit color of database color palette
            if mode == "automatic":
                bestfit_color = db_color_palette.find_paramset_by_color(np.array(color, dtype=np.int64))
                hatch_distance = bestfit_color['hatch_distance']/1000
                hatch_pattern = bestfit_color['hatch_pattern']
                hatch_angle = bestfit_color['hatch_angle']
            elif hatch_dist_mode == "ColorRanged":
                hatch_distance = (hatch_dist_min + sum(color) / 765 * (hatch_dist_max - hatch_dist_min))/1000
            elif hatch_dist_mode == "Fixed":
                hatch_distance = hatch_dist_min/1000
            else:
                log.warning("Hatch distance mode %r not recognized", hatch_dist_mode)
                continue
            hatch_distance = hatch_distance * self.pixel_per_mm  # Hatch distance in pixels

            def progress(fraction, done=color_index):
                self._report_progress(np.ceil((done + fraction) / len(color_list) * block_progress))
                return self.hatching_cancelled

            make = _pattern(hatch_pattern, hatch_angle, hatch_distance, step_size, center, self.pixel_per_mm,
                            hatch_mode, cyl_rad, rng, grid_origin, grid_extent, pattern_state, tuple(color))
            if make is None:
                log.warning("Unknown hatch pattern %r", hatch_pattern)
                continue
            if grid_origin is not None and hatch_pattern in ("Circular", "Spiral", "Radial") \
                    and grid_origin[0] > center[0] + 0.5:
                # the block lies left of the pattern centre: from outside in, so it is worked in +x direction
                info = make.info
                make = (lambda inner: lambda lab, t, p: [None if lines is None else hatching.reverse_path(lines)
                                                         for lines in inner(lab, t, p)])(make)
                make.info = info
            if grid_origin is not None:
                # every colour starts at the border to the block before (direction of rotation)
                position = np.array([(-0.5 - center[0]) / self.pixel_per_mm,
                                     0.0 if position is None else float(position[1])])
            if smart_hatching:
                # the same lines, cluster after cluster (hatch masks: every mask section gets its own label, so the
                # lines are cut at the mask edges)
                masks = (color_masks or {}).get(tuple(int(v) for v in color), [])
                section_labels, targets = smart_hatch.split_sections(labels, color_index, masks)
                results = []
                for k, target in enumerate(targets):
                    result = make(section_labels, target,
                                  lambda f, k=k: progress((k + f) / len(targets)))
                    if result is None or any(lines is None for lines in result):  # cancelled
                        return None
                    results.append(result)
                passes = [[line for result in results for line in result[p]] for p in range(len(results[0]))] \
                    if results else []
                chunks = [result[p] for p in range(len(results[0])) for result in results] if results else []
                sequences, position = smart_hatch.smart_order_sequences(passes, section_labels, targets, center,
                                                                        self.pixel_per_mm, position, chunks)
                ordered = [line for sequence in sequences for line in sequence]
                approach = approach_normals(sequences) if hatch_pattern in MEANDER_PATTERNS else None
                hatched_block.append(_to_layer(color, ordered, make.info, approach))
            else:
                line_collections = make(labels, color_index, progress)
                if any(lines is None for lines in line_collections):  # cancelled
                    return None
                hatched_block.extend(
                    _to_layer(color, lines, make.info,
                              approach_normals([lines]) if hatch_pattern in MEANDER_PATTERNS else None)
                    for lines in line_collections)

            # Update progress bar
            self._report_progress(np.ceil((color_index + 1) / len(color_list) * block_progress))
        return hatched_block

    def make_hatch_cylindrical(self, layers, cyl_rad_mm=100):
        """Wrap flat layers around a cylinder of radius cyl_rad_mm (x becomes the arc length)."""
        radius = cyl_rad_mm
        layers_cylindrical = []
        for layer in layers:
            #check if hatching was cancelled
            if self.hatching_cancelled:
                return None

            polylines_cyl, approach_cyl = [], []
            approach = layer.approach or [None] * len(layer.polylines)
            for line, normal in zip(layer.polylines, approach):
                if len(line) == 2:  # a single straight line: subdivide in 100 um steps along x before bending
                    num_nodes = int(np.ceil(max(np.abs(line[0, X] - line[1, X]) * 10, 2)))
                    line = np.column_stack([
                        np.linspace(line[0, X], line[1, X], num_nodes),
                        np.linspace(line[0, Y], line[1, Y], num_nodes),
                        np.zeros(num_nodes),
                        np.where(np.arange(num_nodes) == 0, line[0, MOVE], line[1, MOVE]),
                    ])
                elif len(line) < 2:
                    log.warning("Single hatch point encountered. This should not happen. Skipping it.")
                    continue
                angle = line[:, X] / radius
                polylines_cyl.append(np.column_stack([
                    radius * np.sin(angle), line[:, Y], radius * np.cos(angle) - radius, line[:, MOVE]]))
                approach_cyl.append(wrap_normal(normal, line[0, X], radius))
            layers_cylindrical.append(dataclasses.replace(
                layer, polylines=polylines_cyl, approach=approach_cyl if layer.approach else None))
        return layers_cylindrical
    
    def create_contours(self):
        source = self.contour_source_combobox.currentText()
        if source == "Image":
            self.contour_from_image()
        elif source == ".dxf File":
            self.contour_from_dxf()
        else:
            log.error("Error: contour source not supported.")
    def contour_from_image(self):
        self.get_handler_data()
        height = self.image_matrix.shape[0]
        center = self.center_for_hatch
        polylines = []
        valid = [contour for contour in self.contours_list if type(contour[0]) != int]  # skip single points
        for pixels in self.kerf_offset(valid):
            pixels = np.vstack([pixels, pixels[:1]])  # always close contours
            moves = np.full(len(pixels), MOVE_BURN)
            moves[0] = MOVE_TRAVEL
            polylines.append(np.column_stack([
                (pixels[:, 0] - center[0]) / self.pixel_per_mm,
                ((height - pixels[:, 1] - 1) - center[1]) / self.pixel_per_mm,
                np.zeros(len(pixels)),
                moves,
            ]))
        block = HatchBlock([Layer((0, 0, 0), polylines)], self.image_matrix, ref_position=[0,0,0,0], block_center=self.center_for_hatch, cylinder_radius=0)
        self.hatch_data = HatchData([block], "Contours")
        self.hatch_data.settings = {"kerf (mm)": self.contour_kerf_spinbox.value()}
        self.set_handler_data()
        self.open_contours = contour_tools.find_open_contours(valid)
        if self.open_contours:
            self.warn_open_contours(len(valid), height, center)

    def kerf_offset(self, contours):
        """The contours (pixels) moved half the kerf away from the shapes. The contours run through the centres of
        the edge pixels, half a pixel inside the shape edge: with a kerf that half pixel is added, so the cut runs
        half the kerf outside the pixel edge. Kerf 0: the contours unchanged."""
        kerf_mm = self.contour_kerf_spinbox.value()
        if kerf_mm <= 0:
            return [np.asarray(c, np.float64).reshape(-1, 2) for c in contours]
        distance_px = kerf_mm / 2 * self.pixel_per_mm + 0.5
        arc_tolerance_px = max(0.005 * self.pixel_per_mm, 0.01)  # rounded corners within 5 um
        return contour_tools.offset_contours(contours, distance_px, arc_tolerance_px)

    def warn_open_contours(self, n_contours, height, center):
        """A contour that does not enclose an area is an open line traced twice: the cut would leave a gap."""
        gaps = [(x, y) for _, points in self.open_contours for x, y in points]
        lines = [f"X {(x - center[0]) / self.pixel_per_mm:.2f} / Y {((height - y - 1) - center[1]) / self.pixel_per_mm:.2f} mm"
                 for x, y in gaps[:8]]
        if len(gaps) > 8:
            lines.append(f"... and {len(gaps) - 8} more")
        text = (f"{len(self.open_contours)} of {n_contours} contours are not closed. The toolpath runs along these lines "
                "and back again and leaves the gap uncut.\n\n"
                "Use the contour mode \"shapes\" (always closed) or fix the image at the marked spots.")
        if lines:
            text += "\n\nGap ends:\n" + "\n".join(lines)
        log.warning("Open contours: %d of %d, gaps %s", len(self.open_contours), n_contours, gaps)
        QtWidgets.QMessageBox.warning(self.gui, "Open contours", text)
    
    def contour_from_dxf(self):
        """Import the outlines of a DXF file as one layer of polylines, shifted so the lower left corner is (0, 0).
        P6.8: every entity ezdxf can turn into a path (lines, (LW)polylines incl. bulges, circles, arcs, ellipses,
        splines, ...) is flattened with DXF_TOLERANCE; other entities (text, blocks, ...) are skipped."""
        file_path, _ = QFileDialog.getOpenFileName(self.gui, "Import DXF", "", "DXF Files (*.dxf);;All Files (*)")
        if not file_path:
            return
        polylines = dxf_polylines(ezdxf.readfile(file_path).modelspace())
        if not polylines:
            QtWidgets.QMessageBox.warning(self.gui, "Import DXF", "No supported geometry found in the DXF file.")
            return
        offset = np.min(np.concatenate(polylines), axis=0)
        line_collection = [[(px, py, 0, MOVE_TRAVEL if i == 0 else MOVE_BURN) for i, (px, py) in enumerate(poly - offset)]
                           for poly in polylines]
        block_data = [_to_layer((0, 0, 0), line_collection)]
        self.hatch_data = HatchData([HatchBlock(block_data, None, ref_position=[0,0,0,0], block_center=None, cylinder_radius=0)], "DXF_Imported")
        self.set_handler_data()

 

    def set_handler_data(self):
        self.data_handler.hatch_data = self.hatch_data

    def get_handler_data(self):
        rgba = np.flipud(self.data_handler.image_matrix) #account for the fact that image coordinates are flipped in y direction compared to canvas coordinates
        # int16 RGB with -1 for transparent pixels: matches no colour, so the background is never hatched
        self.image_matrix = rgba[..., :3].astype(np.int16)
        self.image_matrix[rgba[..., 3] == 0] = -1
        self.pixel_per_mm = self.data_handler.pixel_per_mm
        # B28: rows are flipped as r -> H-1-r (flipud above), the center must use the same mapping (was H-r: 1 px y offset)
        self.center_for_hatch = [self.data_handler.center_for_hatch[0], self.data_handler.image_matrix.shape[0] - 1 - self.data_handler.center_for_hatch[1]]
        self.contours_list = self.data_handler.contours_list


class HatchingWorker(QThread):
    """Runs the hatching; the result is read in Hatcher._on_worker_done (connected to QThread.finished)."""
    progress = pyqtSignal(int)

    def __init__(self, hatcher, settings: dict):
        super().__init__()
        self.hatcher = hatcher
        self.settings = settings
        self.result = None

    def run(self):
        self.result = self.hatcher.create_hatching_worker(**self.settings)
