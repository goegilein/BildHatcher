from contextlib import nullcontext
from PyQt6 import QtWidgets, QtCore, QtGui
from PyQt6.QtCore import QRectF
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
import icons
import theme
import cv2
import numpy as np
from Database.database_main import DatabaseNavigatorWidget,NavigatorMode
from HelperClasses import DBColorPalette
import random
from UndoRedo import ColorOverlayAction, ImprintColorOverlaysAction, ImageMatrixAction, ReplaceOverlaysAction
from core import fill, image_doc, palette
from core import contours as contour_tools
import ColorProfile
from Masks import MaskTools
import Brush
import logging

log = logging.getLogger(__name__)

class ImageAdjuster:
    def __init__(self, data_handler, gui):
        self.data_handler = data_handler
        self.gui = gui
        self.undo_manager = getattr(data_handler, "undo_manager", None)
        self.image_matrix_base = None
        self.image_matrix_original = None
        self.inverted_colors = False
        self.last_adjustment = "None"
        self.sharpness_old = 0
        self.brightness_old = 0
        self.contrast_old = 0
        self.masked_pixels_list = []
        self.dont_update = False
        self.pre_slider_matrix = None
        self._last_output = None  # image array last written by this adjuster (B33)
        # coalesce slider ticks: the full-resolution image is recomputed at most every 40 ms
        self._slider_timer = QtCore.QTimer()
        self._slider_timer.setSingleShot(True)
        self._slider_timer.setInterval(40)
        self._slider_timer.timeout.connect(self.update_bright_cont_sharp)

        self.data_handler.add_image_changed_callback(self.reset_cached_image)

        # Color control variable and entry field
        self.color_count_label = gui.color_count_label
        self.color_count_spinbox = gui.color_count_spinbox
        self.color_count_spinbox.setValue(256)
        self.color_count_spinbox.editingFinished.connect(self.quantize_image_color)

        # Color quantization method
        self.quantize_method_label = gui.quantize_method_label
        self.quantize_method_combobox = gui.quantize_method_combobox
        self.quantize_method_combobox.addItems(["DEFAULT", "MAXCOVERAGE", "FASTOCTREE", "MEDIANCUT", "GRAYSCALE"])
        self.quantize_method_combobox.setCurrentText("DEFAULT")
        self.quantize_method_combobox.currentTextChanged.connect(self.quantize_image_color)

        # Invert color button
        self.invert_color_button = gui.invert_color_button
        self.invert_color_button.clicked.connect(self.invert_colors)

        # Restore color button
        self.restore_original_color_button = gui.restore_original_color_button
        self.restore_original_color_button.clicked.connect(self.restore_original_color)

        # Sharpening/Blurring Slider
        self.sharpness_label = gui.sharpness_label
        self.sharpness_slider = gui.sharpness_slider
        self.sharpness_slider.setRange(-10, 10)
        self.sharpness_slider.setValue(0)
        self.sharpness_slider.valueChanged.connect(self._slider_timer.start)
        self.sharpness_slider.sliderPressed.connect(self._on_slider_pressed)
        self.sharpness_slider.sliderReleased.connect(lambda: self._on_slider_released("Sharpness"))

        # Brightness Slider
        self.brightness_label = gui.brightness_label
        self.brightness_slider = gui.brightness_slider
        self.brightness_slider.setRange(-100, 100)
        self.brightness_slider.setValue(0)
        self.brightness_slider.valueChanged.connect(self._slider_timer.start)
        self.brightness_slider.sliderPressed.connect(self._on_slider_pressed)
        self.brightness_slider.sliderReleased.connect(lambda: self._on_slider_released("Brightness"))

        # Contrast Slider
        self.contrast_label = gui.contrast_label
        self.contrast_slider = gui.contrast_slider
        self.contrast_slider.setRange(-100, 100)
        self.contrast_slider.setValue(0)
        self.contrast_slider.valueChanged.connect(self._slider_timer.start)
        self.contrast_slider.sliderPressed.connect(self._on_slider_pressed)
        self.contrast_slider.sliderReleased.connect(lambda: self._on_slider_released("Contrast"))

        #simplyfying image button
        self.convolute_image_button = gui.convolute_image_button
        self.median_blur_spinbox = gui.median_blur_spinbox
        self.sigma_color_spinbox = gui.sigma_color_spinbox
        self.sigma_space_spinbox = gui.sigma_space_spinbox
        self.convolute_image_button.clicked.connect(lambda: self.convolute_image(
                                                                median_blur=self.median_blur_spinbox.value(),
                                                                sigma_color=self.sigma_color_spinbox.value(),
                                                                sigma_space=self.sigma_space_spinbox.value()))

    def _on_slider_pressed(self):
        if self.data_handler.image_matrix is not None:
            self.pre_slider_matrix = self.data_handler.image_matrix.copy()

    def _on_slider_released(self, name):
        if self._slider_timer.isActive():  # apply the final value before recording the undo step
            self._slider_timer.stop()
            self.update_bright_cont_sharp()
        if self.pre_slider_matrix is not None and self.data_handler.image_matrix is not None:
            post_matrix = self.data_handler.image_matrix.copy()
            if self.undo_manager and not np.array_equal(self.pre_slider_matrix, post_matrix):
                active_item = getattr(getattr(self.undo_manager, "image_controller", None), "active_image_item", None)
                action = ImageMatrixAction(
                    self.data_handler, self.gui, getattr(self.undo_manager, "image_controller", None),
                    self.pre_slider_matrix, post_matrix,
                    self.data_handler.pixel_per_mm, self.data_handler.pixel_per_mm,
                    image_item=active_item,
                    description=f"{name} Adjust"
                )
                self.undo_manager.push_action(action)
        self.pre_slider_matrix = None

    ## METHODS

    def _base(self, kind):
        """Image the adjustment `kind` starts from (B33): its previous base as long as the current image is still
        this adjuster's own last result of `kind` (moving a slider again, re-quantizing with another colour count);
        otherwise the current image - so edits made in between are kept and nothing is applied twice."""
        current = self.data_handler.image_matrix
        if current is None:
            self.image_matrix_base = None
            return None
        if not (self.last_adjustment == kind and current is self._last_output and self.image_matrix_base is not None):
            self.image_matrix_base = current.copy()
            if kind == "brightness":
                # the new base already contains the effect of all sliders that were not moved now -> show them at 0
                for slider, attr in ((self.sharpness_slider, "sharpness_old"), (self.brightness_slider, "brightness_old"),
                                     (self.contrast_slider, "contrast_old")):
                    if slider.value() == getattr(self, attr):
                        slider.blockSignals(True)
                        slider.setValue(0)
                        slider.blockSignals(False)
                        setattr(self, attr, 0)
        return self.image_matrix_base

    def _write(self, kind, image):
        self.set_handler_data(image)
        self.last_adjustment = kind
        self._last_output = self.data_handler.image_matrix

    def reset_cached_image(self):
        """Invalidate adjustment state when a different image becomes active."""
        self.image_matrix_base = None
        self.image_matrix_original = None
        self.last_adjustment = "None"

    def update_bright_cont_sharp(self):
        """Apply sharpening and brightness adjustments based on slider values."""

        if self.dont_update:
            return

        if self._base("brightness") is None:
            return
        image = Image.fromarray(image_doc.rgb_filled(self.image_matrix_base))

        try:
            # Apply sharpening/blurring
            sharpness_value = self.sharpness_slider.value()
            enhancer_sharpness = ImageEnhance.Sharpness(image)
            sharpness_factor = 1 + (sharpness_value / 10)
            image = enhancer_sharpness.enhance(sharpness_factor)
            self.sharpness_old = sharpness_value

            # Apply brightness adjustment
            brightness_value = self.brightness_slider.value()
            enhancer_brightness = ImageEnhance.Brightness(image)
            brightness_factor = 1 + (brightness_value / 100)
            image = enhancer_brightness.enhance(brightness_factor)
            self.brightness_old = brightness_value

            # Contrast Adjustment
            contrast_value = self.contrast_slider.value()
            contrast_factor = 1 + (contrast_value / 100)
            enhancer_contrast = ImageEnhance.Contrast(image)
            image = enhancer_contrast.enhance(contrast_factor)
            self.contrast_old = contrast_value

            self._write("brightness", image_doc.with_rgb(self.image_matrix_base, np.array(image)))

        except Exception:
            log.exception("Error applying adjustments")
    def quantize_image_color(self):

        if self.dont_update:
            return

        ctx = self.undo_manager.record_image_matrix("Quantize Colors") if self.undo_manager else nullcontext()
        with ctx:
            self._quantize_image_color_exec()

    def _quantize_image_color_exec(self):
        #only get new image if last adjustment was not brightness
        try:
            # Ensure the color count is a valid integer
            num_colors = self.color_count_spinbox.value()
            if num_colors > 256:
                self.color_count_spinbox.setValue(256)
            if num_colors <= 0:
                return  # Invalid number of colors; do not proceed
        except ValueError:
            return  # Non-integer input; do not proceed
        
        if self._base("quantize") is None:
            return
        opaque = image_doc.opaque_mask(self.image_matrix_base)
        if not opaque.any():
            return
        # all opaque pixels as a 1 x N image, so every quantizer only sees real colours
        image = Image.fromarray(self.image_matrix_base[opaque][None, :, :3])

        try:
            num_colors = self.color_count_spinbox.value()
            quantize_method = self.quantize_method_combobox.currentText()
            if quantize_method == "DEFAULT":
                image_matrix = np.array(image)
                # Flatten the image into a list of pixels
                pixels = image_matrix.reshape((-1, 3))
                # P6.2/P8.2: k-means on the distinct colours (weighted by count) in the perceptual CIELAB space
                simplified_image = palette.kmeans_quantize(pixels, num_colors).reshape(image_matrix.shape)
                image = Image.fromarray(simplified_image)

            elif quantize_method == "GRAYSCALE":
                image = image.convert('L')  # Convert to grayscale
                image = image.quantize(colors=num_colors)  # Quantize to incremental grayscale values
                image = image.convert('RGB')  # Convert back to RGB for display

            else:
                quantize_method = getattr(Image, quantize_method)
                if image.mode != 'RGB':
                    image = image.convert('RGB')
                image = image.quantize(colors=num_colors, method=quantize_method)
                image = image.convert('RGB')  # Convert back to RGB for display

            result = self.image_matrix_base.copy()
            result[opaque, :3] = np.array(image)[0]
            self._write("quantize", result)

        except Exception:
            log.exception("Error changing color scheme")
    def convolute_image(self, median_blur=5, sigma_color=100, sigma_space=100):

        """
        Simplifies a detailed image by smoothing.
        """
        ctx = self.undo_manager.record_image_matrix("Convolute Image") if self.undo_manager else nullcontext()
        with ctx:
            if self._base("convoluted") is None:
                return
            image_matrix = self.image_matrix_base.copy()

            # Show warning if median_blur is not odd
            if median_blur % 2 == 0:
                QtWidgets.QMessageBox.warning(
                    self.gui, "Invalid Median Blur Size",
                    "Median blur size must be an odd number. Change and try again."
                )
                return
            
            # Apply edge-preserving smoothing (on RGB with white background, alpha is kept)
            smoothed = cv2.bilateralFilter(image_doc.rgb_filled(image_matrix), d=9, sigmaColor=sigma_color, sigmaSpace=sigma_space)

            # Optional extra smoothing to reduce small pixel noise
            smoothed = cv2.medianBlur(smoothed, median_blur)

            self._write("convoluted", image_doc.with_rgb(image_matrix, smoothed))

    def invert_colors(self):
        try:
            ctx = self.undo_manager.record_image_matrix("Invert Colors") if self.undo_manager else nullcontext()
            with ctx:
                self.inverted_colors = not self.inverted_colors
                image = self.data_handler.image_matrix
                if image is not None:
                    self.last_adjustment = "invert"
                    self.set_handler_data(image_doc.with_rgb(image, 255 - image[..., :3]))
        except Exception:
            log.exception("Error inverting colors")
    def restore_original_color(self):
        try:
            ctx = self.undo_manager.record_image_matrix("Restore Colors") if self.undo_manager else nullcontext()
            with ctx:
                self.dont_update = True  # Prevents unnecessary updates during restoration

                # Reset sliders
                self.sharpness_slider.setValue(0)
                self.brightness_slider.setValue(0)
                self.contrast_slider.setValue(0)

                # Reset quantizer
                self.color_count_spinbox.setValue(256)
                self.quantize_method_combobox.setCurrentText("DEFAULT")

                # Reset invert colors
                self.inverted_colors = False

                # Reset last adjustment tracker
                self.last_adjustment = "restored"

                original_image = self.data_handler.image_matrix_original.copy()

                #self.update_current_image()
                self.set_handler_data(original_image)

                self.dont_update = False  # Prevents unnecessary updates during restoration

        except Exception:
            log.exception("Error restoring original color")
    def set_handler_data(self, image_matrix):
        self.data_handler.image_matrix= image_matrix

from PyQt6 import QtWidgets, QtCore, QtGui
from PIL import Image, ImageEnhance, ImageFilter, ImageOps
import cv2
import numpy as np
from PyQt6.QtCore import QRect, QRectF
from PyQt6.QtGui import (QImage, QPixmap, QPainter, QPen, QColor, 
                         QPainterPath, QBrush)
from PyQt6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, 
                             QPushButton, QHBoxLayout, QGraphicsView, 
                             QGraphicsScene, QGraphicsPixmapItem, QGraphicsPathItem,
                             QLabel, QSlider)
from PyQt6.QtCore import Qt, QPointF

class LimitColorPicker(QWidget):
    """The extra colour of a tool (Draw: "Only on" / "All but", Fill: "To Color"): where to take it from, and a
    swatch of the chosen one. Draw and Fill each have their own, so each remembers its colour."""

    def __init__(self, colorer, parent):
        super().__init__(parent)
        self.colorer = colorer
        self.source = QtWidgets.QComboBox()
        self.source.addItems(["Choose source...", "Color Palette", "Image", "Database"])
        self.source.textActivated.connect(self.choose)  # (also when the shown source is chosen again)
        self.swatch = QtWidgets.QLabel()
        self.swatch.setFixedSize(48, 24)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("Color"))
        row.addWidget(self.source, 1)
        row.addWidget(self.swatch)
        self.set_color([0, 0, 0, 255])

    def set_color(self, rgba):
        self.color = [int(v) for v in rgba]
        if self.color[3] == 0:  # transparent: checkerboard
            self.swatch.setStyleSheet("border: 1px solid #444;")
            self.swatch.setPixmap(QPixmap.fromImage(ImageColorer._checker_qimage(24, 48)))
        else:
            self.swatch.clear()
            self.swatch.setStyleSheet("background-color: rgb({}, {}, {}); border: 1px solid #444;".format(*self.color))

    def choose(self, source):
        self.colorer.end_limit_color_pick()
        if source == "Image":
            self.source.setCurrentText(source)  # shown while waiting for the click
            self.colorer.start_limit_color_pick(self)
            return
        color = None
        if source == "Color Palette":
            color = self.colorer.select_color_from_palette()
        elif source == "Database":
            color = self.colorer.select_color_from_db()
        if color is not None:
            self.set_color(list(color[:3]) + [255])
        self.source.setCurrentIndex(0)


class ImageColorer(MaskTools, QtCore.QObject):

    NO_OVERLAY = -1000  # value of the pixels without a colour overlay in _overlay_layer (no colour is close to it)
    
    def __init__(self, data_handler, event_handler, gui):
        super().__init__()  # Call the superclass constructor
        self.data_handler = data_handler
        self.event_handler = event_handler
        self.gui = gui
        self.undo_manager = getattr(data_handler, "undo_manager", None)
        self.active_color = [255, 255, 255, 255]  # RGBA, alpha 0 = transparent (erases)
        self.eraser_on = False  # the eraser is the active "colour": the tools remove colour overlays
        self.limit_color_target = None  # the LimitColorPicker waiting for a click into the image
        self._erase_preview = None  # while erasing with the pen: the ReplaceOverlaysAction of the merged preview
        self.state_callbacks = []  # P9.10: called after the active tool or colour changed (toolbar indicator)

        #Flags and variables for contouring
        self.contours_visible = False
        self.contours_list = []
        self.contour_mask = None  # bool (H, W): pixels of the last found contours
        self.contour_overlay_item = None
        self.contour_warning_item = None  # red marks of open contours (never imprinted)

        # toggle flags for coloring and masking
        self.flood_fill_color_on = False
        self.color_drawing_on = False  
        self.choose_color_on = False
        self.replace_color_on = False
        self.mask_drawing_on = False


        #Setup for pixel drawing
        self.pen_size = 1 # 1 pixel width

        self.temp_path_item = None
        self.current_path = None
        # self.data_handler.active_color_overlays = [] # Stack for Vector Items (Lightweight). Tracking datahandler!

        # Setup Pen for Pixel Art (Square Cap, No Aliasing)
        self.pixel_pen = QPen(QColor("red"), self.pen_size)
        self.pixel_pen.setCosmetic(False) # False = Scale with zoom (Width 1 means 1 image pixel, not 1 screen pixel)
        # the pen only carries the paint (colour / transparent checker); the round tip is Brush.Stroke
        self.stroke = None

        # Add a label, input field and toggle button for drawing on the image
        self.toggle_draw_button = gui.toggle_draw_button
        self.toggle_draw_button.clicked.connect(lambda: self.set_single_toggle_state('color_drawing_on'))

        self.pen_width_label = gui.pen_width_label
        self.pen_width_spinbox = gui.pen_width_spinbox
        self.pen_width_spinbox.setValue(1)
        self.pen_width_spinbox.valueChanged.connect(self.set_pen_size)

        self.draw_mode_combobox = gui.draw_mode_combobox
        self.draw_limit_picker = LimitColorPicker(self, gui.draw_options_widget)
        gui.draw_options_grid_layout.addWidget(self.draw_limit_picker, 0, 0)
        self.draw_mode_combobox.currentTextChanged.connect(self.update_draw_options_ui)
        self.update_draw_options_ui(self.draw_mode_combobox.currentText())

        # Add a label, input field and toggle button for filling a color patch in the image
        self.flood_fill_button = gui.flood_fill_button
        self.flood_fill_button.clicked.connect(lambda: self.set_single_toggle_state('flood_fill_color_on'))
        self.flood_fill_mode_combobox = gui.flood_fill_mode_combobox
        self.flood_fill_parameter_value = 0
        self.fill_option_label = QtWidgets.QLabel("Similarity")
        self.fill_option_spinbox = QtWidgets.QSpinBox(minimum=0, maximum=255)
        self.fill_option_spinbox.valueChanged.connect(self.on_fill_parameter_changed)
        self.fill_limit_picker = LimitColorPicker(self, gui.fill_options_widget)
        options = gui.fill_options_grid_layout
        options.addWidget(self.fill_option_label, 0, 0)  # P9.7: one row, no resizing
        options.addWidget(self.fill_option_spinbox, 0, 1)
        options.addWidget(self.fill_limit_picker, 0, 0, 1, 2)  # (instead of the spinbox)
        options.setColumnStretch(1, 1)
        options.setHorizontalSpacing(6)
        self.flood_fill_mode_combobox.currentTextChanged.connect(self.update_fill_options_ui)
        self.update_fill_options_ui(self.flood_fill_mode_combobox.currentText())

        # Add a label, input field and toggle button for replacing a color in the image
        self.replace_color_button = gui.replace_color_button
        self.replace_color_button.clicked.connect(lambda: self.set_single_toggle_state('replace_color_on'))

        self.show_tool_options("Draw")
        self.update_option_icons()
        theme.on_change(self.update_option_icons)

        # Color Chooser button and display
        self.default_color_buttons_layout = gui.default_color_buttons_layout
        self.setup_default_color_buttons()

        self.select_color_button = gui.select_color_color_button
        self.select_color_button.clicked.connect(lambda: self.apply_selected_color(self.select_color()))

        self.pick_color_from_image_button = gui.pick_color_from_image_button
        self.pick_color_from_image_button.clicked.connect(lambda: self.set_single_toggle_state('choose_color_on'))

        self.pick_color_from_db_button = gui.pick_color_from_db_button
        self.pick_color_from_db_button.clicked.connect(lambda: self.apply_selected_color(self.select_color_from_db()))

        self.active_color_dislplay_edit = gui.active_color_dislplay_edit
        self.set_active_color(self.active_color)

        # Add buttons to restore and undo mask steps original image
        self.restore_uncolored_image_button = gui.restore_uncolored_image_button
        self.restore_uncolored_image_button.clicked.connect(self.restore_uncolored_image)

        #Add button to imprint color edits
        self.imprint_color_overlays_button = gui.imprint_color_overlays_button
        self.imprint_color_overlays_button.clicked.connect(self.imprint_color_overlays)


        # Add Show Contours toggle button
        self.draw_contour_button = gui.draw_contour_button
        self.draw_contour_button.setCheckable(True)  # P9.7: checked while the contours are shown
        self.draw_contour_button.clicked.connect(self.toggle_contours)

        #Add combobox for contour mode
        self.contouring_mode_combobox = gui.contouring_mode_combobox
        # Contour fix: "shapes" outlines the filled shapes (closed by construction) and is the default for cutting
        self.contouring_mode_combobox.insertItem(0, "shapes")
        self.contouring_mode_combobox.setItemData(0, "Outline of the filled shapes; always closed (recommended for cutting)",
                                                  QtCore.Qt.ItemDataRole.ToolTipRole)
        self.contouring_mode_combobox.setCurrentIndex(0)
        self.contouring_mode_combobox.addItem("color regions")  # P6.7
        self.contouring_mode_combobox.currentTextChanged.connect(self.find_image_contours)

        #Add spinbox for contour sensitivity
        self.contour_sensitivity_spinbox = gui.contour_sensitivity_spinbox
        self.contour_sensitivity_spinbox.valueChanged.connect(self.find_image_contours)

        # Add label and entry field for contour thickness
        self.contour_thickness_label = gui.contour_thickness_label
        self.contour_thickness_spinbox = gui.contour_thickness_spinbox
        self.contour_thickness_spinbox.setValue(1)
        self.contour_thickness_spinbox.valueChanged.connect(self.find_image_contours)

        # Add label and entry field for contour space
        self.contour_space_label = gui.contour_space_label
        self.contour_space_spinbox = gui.contour_space_spinbox
        self.contour_space_spinbox.setValue(1)
        self.contour_space_spinbox.valueChanged.connect(self.find_image_contours)

        # database recolouring with the active colour profile (P8.5; P9.7: the profile is named in the tooltip)
        self.recolor_from_database_button = gui.recolor_from_database_button
        self.recolor_from_database_button.clicked.connect(self.recolor_color_from_db)
        self.data_handler.color_profiles.callbacks.append(self.show_color_profile)
        self.show_color_profile(self.data_handler.color_profile)

        # Add button to clean up image colors
        self.clean_up_image_colors_button = gui.clean_up_image_colors_button
        self.clean_up_image_colors_button.clicked.connect(self.clean_up_image_colors)

        self._init_masks(gui)  # P8.4: mask state and buttons (Masks.py)


        #Event callbacks for handling gui interactions
        self.event_handler.add_canvas_event_callback(self.trigger_canvas_event)
        self.event_handler.add_global_event_callback(self.trigger_global_event)
        self.data_handler.image_shape_changed_callback_list.append(self.fit_masks_to_image)  # B17
        self.data_handler.add_image_resized_callback(self.refresh_mask_outlines)  # B17: pixel size changed


    #### UI SETUP METHODS ####
    def setup_default_color_buttons(self):
        self.default_color_buttons_layout.setContentsMargins(0, 0, 0, 0) # Removes outer padding

        # Define  9 default colors (using Hex codes)
        colors = [
            "#FF0000", "#00FF00", "#0000FF", # Row 0: Red, Green, Blue
            "#FFFF00", "#FF00FF", "#00FFFF", # Row 1: Yellow, Magenta, Cyan
            "#000000", "#888888", "#FFFFFF"  # Row 2: Black, Gray, White
        ]

        def hex_to_rgb(hex_string):
            """Converts a hex color string like '#FF0000' to an RGB list [255, 0, 0]."""
            # Strip the '#' symbol from the start of the string
            hex_string = hex_string.lstrip('#')
        
            # Grab pairs of characters (0:2, 2:4, 4:6) and convert them from base-16 to base-10 integers
            return [int(hex_string[i:i+2], 16) for i in (0, 2, 4)]

        # Generate the buttons dynamically
        for index, hex_color in enumerate(colors):
            btn = QtWidgets.QPushButton()
            btn.setFixedSize(25, 25) # Forces the button to be a small square
            
            # Use Qt Style Sheets to set the background color
            # Added a 1px border so lighter colors (like white) don't vanish into the background
            btn.setStyleSheet(f"background-color: {hex_color}; border: 1px solid #444; border-radius: 3px;")

            rgb_color = hex_to_rgb(hex_color)
            
            # 4. Connect the click event
            # The 'c=hex_color' trick is required to capture the variable properly inside the loop
            btn.clicked.connect(lambda checked, c=rgb_color: self.set_active_color(c))

            # 5. Calculate the row and column based on the index
            row = index // 3
            col = index % 3
            
            # Add the button to the layout
            self.default_color_buttons_layout.addWidget(btn, row, col)

        transparent_btn = QtWidgets.QPushButton(objectName="transparent_color_button")
        transparent_btn.setProperty("styleClass", "IconButton")
        icons.set_icon(transparent_btn, "transparent", size=18,
                       tooltip="Transparent: painted / filled areas become background and are not hatched")
        transparent_btn.setFixedHeight(25)
        theme.on_change(lambda: transparent_btn.setIcon(icons.icon("transparent")))  # P11.3
        transparent_btn.clicked.connect(lambda checked: self.set_active_color(list(image_doc.TRANSPARENT)))

        eraser_btn = QtWidgets.QPushButton(objectName="eraser_color_button")
        eraser_btn.setProperty("styleClass", "IconButton")
        icons.set_icon(eraser_btn, "eraser", size=18,
                       tooltip="Erase: draw / fill / replace remove color overlays that are not imprinted yet; "
                               "the image stays as it is")
        eraser_btn.setFixedHeight(25)
        theme.on_change(lambda: eraser_btn.setIcon(icons.icon("eraser")))
        eraser_btn.clicked.connect(lambda checked: self.set_eraser())
        row = QHBoxLayout()
        row.setSpacing(max(self.default_color_buttons_layout.horizontalSpacing(), 0))
        row.addWidget(transparent_btn)
        row.addWidget(eraser_btn)
        self.default_color_buttons_layout.addLayout(row, 3, 0, 1, 3)
    
    ### EVENT HANDLING METHODS ###

    def trigger_canvas_event(self, event):
        # Handle canvas viewport events (mouse clicks/drag)
        if self.mask_drawing_on and self.mask_shape_mode == "polygon":  # as the hatch masks (Clustering)
            Type, Button = QtCore.QEvent.Type, QtCore.Qt.MouseButton
            if event.type() == Type.MouseMove and event.buttons() == Button.NoButton:
                self.polygon_mouse_moved(event)
                return None
            if (event.type() == Type.MouseButtonPress and event.button() == Button.RightButton) or \
                    (event.type() == Type.MouseButtonDblClick and event.button() == Button.LeftButton):
                self.close_polygon()
                return True
        if event.type() == QtCore.QEvent.Type.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.on_canvas_left_click(event)
        elif event.type() == QtCore.QEvent.Type.MouseMove and event.buttons() == QtCore.Qt.MouseButton.LeftButton:
            self.on_mouse_left_click_drag(event)
        elif event.type() == QtCore.QEvent.Type.MouseButtonRelease and event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.on_mouse_left_release(event)
    
    def trigger_global_event(self, event):
        # Handle keyboard events from entire UI
        if event.type() == QtCore.QEvent.Type.KeyPress:
            self.on_key_press(event)

    def on_canvas_left_click(self, event):
        # Check if clicking on an edit handle (only in edit mode)
        if self.mask_edit_mode:
            items_at_pos = self.gui.image_canvas.items(event.pos())
            for item in items_at_pos:
                if item in self.edit_handles:
                    self.dragging_handle = item
                    return
        
        if self.choose_color_on:
            color = self.choose_color(event)
            self.pick_color_from_image_button.setChecked(False)
            self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.ArrowCursor)
            self._notify_state()  # P9.10: pick mode ended
            if color is not None:
                self.set_active_color(color)
        elif self.limit_color_choose_on:
            self.choose_limit_color(event)
        elif self.color_drawing_on:
            self.start_color_drawing(event)
        elif self.flood_fill_color_on:
            mode = self.flood_fill_mode_combobox.currentText()
            self.flood_fill(event, mode)
        elif self.replace_color_on:
            self.replace_color(event)
        elif self.mask_drawing_on:
            if self.mask_shape_mode == "rectangle":
                self.start_mask_rect(event)
            elif self.mask_shape_mode == "ellipse":
                self.start_mask_ellipse(event)
            elif self.mask_shape_mode == "polygon":
                self.add_polygon_point(event)
        else:
            self.start_mask_move(event)  # P12.5: no tool – a click on a mask selects it, dragging moves it

    
    def on_key_press(self, event):
        if event.key() == QtCore.Qt.Key.Key_Z and (event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier):
            # Handled globally by UndoRedoManager QAction (Ctrl+Z)
            return
        elif event.key() == QtCore.Qt.Key.Key_Y and (event.modifiers() & QtCore.Qt.KeyboardModifier.ControlModifier):
            # Handled globally by UndoRedoManager QAction (Ctrl+Y / Ctrl+Shift+Z)
            return
        elif event.key() == QtCore.Qt.Key.Key_Return:
            if self.mask_drawing_on and self.mask_shape_mode == "polygon":
                self.close_polygon()
        # Esc (end the active tool): Tools.SingleActiveTool.escape
        # Backspace (last polygon corner back): Tools.PolygonBackspace
    
    def on_mouse_left_click_drag(self, event):
        # Check if we're dragging an edit handle
        if self.dragging_handle is not None:
            self.drag_edit_handle(event)
        elif self.is_moving_mask():
            self.drag_mask_move(event)
        elif self.mask_drawing_on and self.mask_start_point_scene is not None:
            if self.mask_shape_mode == "rectangle":
                self.update_mask_rect_preview(event)
            elif self.mask_shape_mode == "ellipse":
                self.update_mask_ellipse_preview(event)
        elif self.color_drawing_on:
            self.drag_color_drawing(event)

    
    def on_mouse_left_release(self, event):
        if self.dragging_handle is not None:
            self.finish_drag_edit_handle(event)
        elif self.is_moving_mask():
            self.finish_mask_move(event)
        elif self.mask_drawing_on:
            if self.mask_shape_mode == "rectangle":
                self.finish_mask_rect(event)
            elif self.mask_shape_mode == "ellipse":
                self.finish_mask_ellipse(event)
            # Note: polygon doesn't use drag, only clicks
        elif self.color_drawing_on:
            self.stop_color_drawing(event)


    def set_single_toggle_state(self, state_property):
        '''sets a single toggle state and resets all others, based on the passed state_property string and the sending button'''
        try:
            # Get sender button and its state to be set
            sender = self.sender()

            #check if sender has isChecked method (it should, but just to be safe)
            if hasattr(sender, 'isChecked'):
                state = sender.isChecked()
            else:
                state = None
            
            if self.stroke is not None:  # switched by a hotkey while drawing: finish the stroke first
                self.stop_color_drawing(None)

            # Reset all toggle states and buttons
            self.choose_color_on = False
            self.color_drawing_on = False
            self.flood_fill_color_on = False
            self.replace_color_on = False
            self.mask_drawing_on = False
            self.mask_edit_mode = False
            self.pick_color_from_image_button.setChecked(False)
            self.toggle_draw_button.setChecked(False)
            self.flood_fill_button.setChecked(False)
            self.replace_color_button.setChecked(False)
            self.rectangle_mask_button.setChecked(False)
            self.ellipse_mask_button.setChecked(False)
            self.polygon_mask_button.setChecked(False)
            self.edit_mask_button.setChecked(False)
            self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.ArrowCursor)

            #use emptty string to only reset all states
            if not state_property or state is None:
                return
            
            


            # Set only the desired state
            setattr(self, state_property, state)
            sender.setChecked(state)
            if state and state_property in ('color_drawing_on', 'flood_fill_color_on'):
                self.show_tool_options("Draw" if state_property == 'color_drawing_on' else "Fill")

            # Set cursor accordingly
            if state_property == 'choose_color_on':
                self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.PointingHandCursor if state else QtCore.Qt.CursorShape.ArrowCursor)
            
            # Handle special case for mask drawing mode to set correct shape
            if state_property == 'mask_drawing_on' and state:
                if sender == self.rectangle_mask_button:
                    self.mask_shape_mode = "rectangle"
                    self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor if state else QtCore.Qt.CursorShape.ArrowCursor)
                elif sender == self.ellipse_mask_button:
                    self.mask_shape_mode = "ellipse"
                    self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor if state else QtCore.Qt.CursorShape.ArrowCursor)
                elif sender == self.polygon_mask_button:
                    self.mask_shape_mode = "polygon"
                    self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.CrossCursor if state else QtCore.Qt.CursorShape.ArrowCursor)
            
            # Handle mask edit mode
            if state_property == 'mask_edit_mode':
                if state:
                    # Show edit handles if a mask is already selected
                    self.show_edit_handles_for_selected()
            # Clear edit handles when exiting edit mode
            if self.mask_edit_mode == False:
                self.clear_edit_handles()
                    
        except Exception:
            log.exception("Error in set_single_toggle_state")
        finally:
            self._notify_state()
    #### SELECT COLOR METHODS ####

    def select_color(self):
        # Open color chooser
        color_code = QtWidgets.QColorDialog.getColor()
        if color_code.isValid():
            return [color_code.red(), color_code.green(), color_code.blue()]
        return None

    def select_color_from_db(self):
        """A colour of the active colour profile (P8.5); without one, browse the whole database."""
        palette = self.data_handler.color_profile
        if palette is not None:
            return ColorProfile.pick_color_dialog(self.gui, palette)
        selected_color = {'value': None}

        def on_color_received(color_data):
            color_string = color_data['color_rgb']  # e.g., "255,0,0"
            selected_color['value'] = [int(c) for c in color_string.split(',')]
            dialog.accept()

        dialog = QtWidgets.QDialog(self.gui)
        dialog.setWindowTitle("Select Color")
        layout = QtWidgets.QVBoxLayout(dialog)
        navigator = DatabaseNavigatorWidget(mode=NavigatorMode.SELECT_COLOR, parent=dialog)
        navigator.selection_button_box.rejected.connect(dialog.reject)
        navigator.colorSelected.connect(on_color_received)
        layout.addWidget(navigator)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            return selected_color['value']
        return None

    def apply_selected_color(self, color):
        if color is not None:
            self.set_active_color(color)

    def choose_color(self, event):
        if not self.choose_color_on:
            return None

        image_matrix = self.data_handler.image_matrix
        height_px, width_px = image_matrix.shape[:2]

        x_canvas = event.position().x()
        y_canvas = event.position().y()

        # calc image coordinates from canvas click
        x_img, y_img = self.data_handler.canvas_to_image_coords(x_canvas, y_canvas)

        selected_color = None
        if 0 <= x_img < width_px and 0 <= y_img < height_px:
            selected_color = [int(v) for v in image_matrix[y_img, x_img]]

        # Disable pick mode after one pick
        self.choose_color_on = False
        return selected_color

    def set_active_color(self, color_list):
        """color_list: [r, g, b] or [r, g, b, a]; a == 0 selects the transparent colour."""
        self.eraser_on = False
        self.active_color = [int(v) for v in color_list] + [255] * (4 - len(color_list))
        if self.active_color[3] == 0:
            self.active_color = list(image_doc.TRANSPARENT)
            self.pixel_pen.setBrush(QBrush(QPixmap.fromImage(self._checker_qimage(8, 8))))
            self.active_color_dislplay_edit.setText("Transparent")
            self.active_color_dislplay_edit.setStyleSheet("color: black; background-color: white")
            self._notify_state()
            return
        self.pixel_pen.setColor(QColor(*self.active_color[:3]))

        #show chosen color in the color display
        color = QtGui.QColor(*self.active_color[:3])
        opposite_color = QtGui.QColor(255 - color.red(), 255 - color.green(), 255 - color.blue())
        color_string = f"R{color.red()}, G{color.green()}, B{color.blue()}"
        self.active_color_dislplay_edit.setText(color_string)
        self.active_color_dislplay_edit.setStyleSheet(f"color: {opposite_color.name()}; background-color: {color.name()}")
        self._notify_state()

    def set_eraser(self):
        """The eraser instead of a colour: draw / fill / replace remove pending colour overlays."""
        self.eraser_on = True
        self.active_color_dislplay_edit.setText("Erase")
        self.active_color_dislplay_edit.setStyleSheet("color: black; background-color: white")
        self._notify_state()

    def _notify_state(self):
        for callback in self.state_callbacks:
            callback()

    @property
    def active_tool(self):
        """Name of the active canvas tool (P9.10), '' if none."""
        for flag, name in (("color_drawing_on", "Draw"), ("flood_fill_color_on", "Fill"),
                           ("replace_color_on", "Replace"), ("choose_color_on", "Pick"),
                           ("mask_drawing_on", "Mask"), ("mask_edit_mode", "Mask")):
            if getattr(self, flag, False):
                return name
        return ""

    @property
    def erasing(self):
        """The active colour is transparent (cuts the image out when imprinted; not the eraser, see eraser_on)."""
        return self.active_color[3] == 0

    @staticmethod
    def _checker_rgba(h, w):
        """Light checkerboard (4 px squares): the look of 'will become transparent'."""
        yy, xx = np.indices((h, w))
        gray = np.where(((yy // 4) + (xx // 4)) % 2 == 0, 255, 204).astype(np.uint8)
        return np.dstack([gray, gray, gray, np.full((h, w), 255, np.uint8)])

    @staticmethod
    def _checker_qimage(h, w):
        return QImage(np.ascontiguousarray(ImageColorer._checker_rgba(h, w)).data, w, h, QImage.Format.Format_RGBA8888).copy()

    ### TOOL OPTIONS (pen, draw mode / fill mode and their limit colour) ###

    def show_tool_options(self, tool):
        """Show the settings of "Draw" or "Fill"; they stay until the other one is used, its button is marked."""
        self.gui.tool_options_stack.setCurrentWidget(
            self.gui.draw_options_page if tool == "Draw" else self.gui.fill_options_page)
        for button, name in ((self.toggle_draw_button, "Draw"), (self.flood_fill_button, "Fill")):
            button.setProperty("optionsShown", name == tool)
            button.style().unpolish(button)
            button.style().polish(button)

    def update_option_icons(self):
        for label, name in ((self.gui.draw_options_icon, "draw"), (self.gui.fill_options_icon, "fill")):
            label.setPixmap(icons.icon(name).pixmap(40, 40))

    def update_draw_options_ui(self, mode):
        self.end_limit_color_pick()
        self.draw_limit_picker.setVisible(mode != "Regular")

    def update_fill_options_ui(self, mode):
        self.end_limit_color_pick()
        spinbox = mode in ("Similar Color", "Diagonals + Similar", "Fill Lines")
        self.fill_option_label.setText("Tolerance" if mode == "Fill Lines" else "Similarity")
        self.fill_option_label.setVisible(spinbox)
        self.fill_option_spinbox.setVisible(spinbox)
        self.fill_limit_picker.setVisible(mode == "To Color")

    def on_fill_parameter_changed(self, value):
        self.flood_fill_parameter_value = value

    @property
    def limit_color_choose_on(self):
        return self.limit_color_target is not None

    def start_limit_color_pick(self, picker):
        """The next click into the image gives the limit colour of `picker`."""
        self.limit_color_target = picker
        self._notify_state()

    def end_limit_color_pick(self):
        if self.limit_color_target is not None:
            self.limit_color_target.source.setCurrentIndex(0)
            self.limit_color_target = None
            self._notify_state()

    def select_color_from_palette(self):
        """One of 16 standard colours [r, g, b], None if the dialog was closed."""
        dialog = QtWidgets.QDialog(self.gui)
        dialog.setWindowTitle("Pick Limit Color")
        layout = QtWidgets.QGridLayout(dialog)
        chosen = []

        def on_palette_color(color):
            chosen.append([color.red(), color.green(), color.blue()])
            dialog.accept()

        for index, hex_color in enumerate((
                "#FFFFFF", "#000000", "#FF0000", "#00FF00", "#0000FF", "#FFFF00", "#FF00FF", "#00FFFF",
                "#808080", "#800000", "#008000", "#000080", "#808000", "#800080", "#008080", "#C0C0C0")):
            btn = QtWidgets.QPushButton()
            btn.setFixedSize(24, 24)
            btn.setStyleSheet(f"background-color: {hex_color}; border: 1px solid #444;")
            btn.clicked.connect(lambda checked, c=QColor(hex_color): on_palette_color(c))
            layout.addWidget(btn, index // 8, index % 8)
        dialog.exec()
        return chosen[0] if chosen else None

    def choose_limit_color(self, event):
        """The clicked colour: of the image, with the eraser of the overlay there (no overlay: keep waiting)."""
        image_matrix = self.data_handler.image_matrix
        if image_matrix is not None:
            h, w = image_matrix.shape[:2]
            x, y = self.data_handler.canvas_to_image_coords(event.position().x(), event.position().y())
            if 0 <= x < w and 0 <= y < h:
                color = (self._overlay_layer() if self.eraser_on else image_matrix)[y, x]
                if color[3] == self.NO_OVERLAY:
                    return
                self.limit_color_target.set_color(color)
        self.end_limit_color_pick()

    ### COLORING METHODS ###

    def set_pen_size(self):
        size = self.gui.pen_width_spinbox.value()
        self.pen_size = size
        self.pixel_pen.setWidth(size)

    def snap_to_pixel_grid(self, position: QPointF):
        """ 
        Forces coordinates to integers. 
        Example: 10.4 -> 10.5 (Center of pixel 10) or just 10.0 depending on preference.
        For QPainterPath drawing with SquareCap, pointing to the center of the pixel is usually best.
        """
        x = np.floor(position.x()) + 0.5
        y = np.floor(position.y()) + 0.5
        return QPointF(x, y)

    def start_color_drawing(self, event):
        if self.data_handler.image_matrix is None:
            return
        # the image pixel under the mouse; the round pen tip is stamped there (Brush)
        layer = self._overlay_layer() if self.eraser_on else None
        self.stroke = Brush.Stroke(self.pen_size, self._pixel_under(event), self._drawable_pixels(layer))
        self.current_path = self.stroke.path()
        if self.eraser_on:
            # preview: the overlays merged into pixmaps in which the stroke is cleared; applied on release
            self._erase_preview = self._replace_overlays_action(layer)
            self._erase_preview.redo()
            self._update_erase_preview()
            return

        # in the clip layer of the image item: they move with it and are cut at the image edge
        self.temp_path_item = QGraphicsPathItem(self.current_path,
                                                getattr(self.gui, "image_clip_layer", None) or self.gui.image_item)
        self.temp_path_item.setPen(QPen(Qt.PenStyle.NoPen))  # the painted pixels are filled, not stroked
        self.temp_path_item.setBrush(self.pixel_pen.brush())
        self.temp_path_item.erases = self.erasing
        self.temp_path_item.setZValue(10) # Layer above image

        # Add to vector stack for Undo
        self.data_handler.active_color_overlays.append(self.temp_path_item)

    def drag_color_drawing(self, event):
        if self.stroke is not None and self.stroke.line_to(self._pixel_under(event)):  # (nothing new on the same pixel)
            self.current_path = self.stroke.path()
            if self._erase_preview is not None:
                self._update_erase_preview()
            elif self.temp_path_item is not None:
                self.temp_path_item.setPath(self.current_path)

    def stop_color_drawing(self, event):
        stroke, item = self.stroke, self.temp_path_item
        self.stroke = self.temp_path_item = self.current_path = None
        if self._erase_preview is not None:
            self._erase_preview.undo()  # back to the original overlays
            self._erase_preview = None
            self.erase_overlays(Brush.region_mask(stroke.region, *self.data_handler.image_matrix.shape[:2]),
                                "Erase Stroke")
        elif item is not None:
            if stroke is not None and stroke.region.isEmpty():  # draw mode: no pixel was allowed
                self.data_handler.active_color_overlays.remove(item)
                self.gui.image_scene.removeItem(item)
            elif self.undo_manager:
                self.undo_manager.push_action(ColorOverlayAction(
                    [item], self.gui.image_scene, self.data_handler.active_color_overlays,
                    description="Brush Stroke"))

    def _drawable_pixels(self, layer=None):
        """Draw mode: bool mask of the pixels the pen may paint (None = all). The limit colour is compared with
        the image; for the eraser with the overlays (layer, see _overlay_layer)."""
        mode = self.draw_mode_combobox.currentText()
        if mode == "Regular":
            return None
        source = self.data_handler.image_matrix if layer is None else layer
        on_color = np.all(source == np.asarray(self.draw_limit_picker.color), axis=2)
        return on_color if mode == "Only on" else ~on_color

    ### ERASER: removes pending colour overlays, never the image ###

    def _overlay_layer(self):
        """The pending colour overlays as seen from above: int16 RGBA (H, W, 4), image_doc.TRANSPARENT where they
        make the image transparent, NO_OVERLAY where there is none."""
        h, w = self.data_handler.image_matrix.shape[:2]
        images = []
        for transparent in (False, True):  # the painted pixels, then the ones that become transparent
            image = QImage(w, h, QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(0)
            painter = QPainter(image)
            for item in self.data_handler.active_color_overlays:
                self._paint_overlay(painter, item, cut_out=getattr(item, "erases", False) != transparent)
            painter.end()
            images.append(self._qimage_to_rgba(image))
        layer = np.full((h, w, 4), self.NO_OVERLAY, np.int16)
        painted, transparent = images[0][..., 3] > 127, images[1][..., 3] > 127
        layer[painted] = images[0][painted]
        layer[painted, 3] = 255
        layer[transparent] = image_doc.TRANSPARENT
        return layer

    def _replace_overlays_action(self, layer):
        """Undo action that exchanges the pending overlays for the content of `layer` (not done yet)."""
        before = [(item, item.parentItem()) for item in self.data_handler.active_color_overlays]
        after = []
        for alpha in (255, 0):
            mask = layer[..., 3] == alpha
            if mask.any():
                colors = layer.clip(0, 255).astype(np.uint8) if alpha else self._checker_rgba(*mask.shape)
                item = self._create_overlay_from_mask(mask, colors, erases=alpha == 0)
                self.gui.image_scene.removeItem(item)  # shown by the action
                after.append((item, self.gui.image_item))
        return ReplaceOverlaysAction(self.gui.image_scene, self.data_handler.active_color_overlays, before, after)

    def _update_erase_preview(self):
        for item, _ in self._erase_preview.after:
            pixmap = item.pixmap()
            item.setPixmap(QPixmap())  # (the only reference now: painting does not copy it)
            painter = QPainter(pixmap)
            painter.translate(-item.offset())
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillPath(self.current_path, QColor("black"))
            painter.end()
            item.setPixmap(pixmap)

    def erase_overlays(self, mask, description="Erase Overlays"):
        """Remove the pending colour overlays on the pixels of a bool mask (one undo step)."""
        layer = self._overlay_layer()
        mask = mask & (layer[..., 3] != self.NO_OVERLAY)
        if not mask.any():
            return
        layer[mask] = self.NO_OVERLAY
        if self.contours_visible:  # the shown contours are ordinary overlay pixels from now on (as when imprinted)
            self.contours_visible = False
            self.contour_overlay_item = None
            self._remove_contour_warnings()
            self.draw_contour_button.setChecked(False)
        action = self._replace_overlays_action(layer)
        action.description = description
        action.redo()
        if self.undo_manager:
            self.undo_manager.push_action(action)

    def _region_at(self, x, y):
        """Where fill / replace may work when (x, y) is clicked: inside the clicked mask, outside of all masks if
        the background was clicked, None (everywhere) without masks."""
        for mask in self.data_handler.masks_list:
            if mask[y, x] == 1:
                return mask == 1
        if self.data_handler.masks_list:
            return self.get_background_mask() == 1
        return None

    def _pixel_under(self, event):
        """Image pixel (x, y) under the mouse of a canvas event."""
        pos = self.gui.image_item.mapFromScene(self.gui.image_canvas.mapToScene(event.position().toPoint()))
        return int(np.floor(pos.x())), int(np.floor(pos.y()))

    def flood_fill(self, event, mode = "Regular"):
        """Flood fill from the clicked pixel; the result becomes a colour overlay (imprinted later)."""
        image_matrix = self.data_handler.image_matrix
        if image_matrix is None:
            return
        x_image, y_image = self.data_handler.canvas_to_image_coords(event.position().x(), event.position().y())
        self.flood_fill_at(x_image, y_image, mode)

    def flood_fill_at(self, x_image, y_image, mode="Regular"):
        image_matrix = self.data_handler.image_matrix
        h, w = image_matrix.shape[:2]
        if not (0 <= x_image < w and 0 <= y_image < h):
            return
        region = self._region_at(x_image, y_image)
        if self.eraser_on:
            layer = self._overlay_layer()
            overlays = layer[..., 3] != self.NO_OVERLAY
            if overlays[y_image, x_image]:
                # the fill modes on the overlays; "Fill Lines" needs a fill colour, the eraser has none
                self.erase_overlays(fill.fill_region(
                    layer, (x_image, y_image), "Regular" if mode == "Fill Lines" else mode,
                    tolerance=self.flood_fill_parameter_value, limit_color=self.fill_limit_picker.color,
                    region=overlays if region is None else overlays & region, contour_mask=self.contour_mask), "Erase Area")
            return
        if np.array_equal(image_matrix[y_image, x_image], self.active_color):
            return  # already the fill colour

        color_mask = fill.fill_region(
            image_matrix, (x_image, y_image), mode, tolerance=self.flood_fill_parameter_value,
            fill_color=self.active_color, limit_color=self.fill_limit_picker.color, region=region, contour_mask=self.contour_mask)

        # create overlay and add to stack
        if np.any(color_mask):
            overlay_item = self._create_overlay_from_mask(color_mask)
            self.data_handler.active_color_overlays.append(overlay_item) # Add to undo stack
            if self.undo_manager:
                action = ColorOverlayAction(
                    [overlay_item],
                    self.gui.image_scene,
                    self.data_handler.active_color_overlays,
                    description="Flood Fill"
                )
                self.undo_manager.push_action(action)

    def replace_color(self, event):
        """
        Replaces color globally or based on logic.
        """
        image_matrix = self.data_handler.image_matrix
        if image_matrix is None: return

        h, w = image_matrix.shape[:2]
        x_canvas = event.position().x()
        y_canvas = event.position().y()

        # Bounds Check
        x_image, y_image = self.data_handler.canvas_to_image_coords(x_canvas, y_canvas)
        if not (0 <= x_image < w and 0 <= y_image < h): return

        # all pixels of the clicked colour (RGBA), of the overlays with the eraser
        source = self._overlay_layer() if self.eraser_on else image_matrix
        color_mask = np.all(source == source[y_image, x_image], axis=2)
        region = self._region_at(x_image, y_image)
        if region is not None:
            color_mask &= region
        if self.eraser_on:
            self.erase_overlays(color_mask, "Erase Color")
            return

        # Create overlay
        if np.any(color_mask):
            overlay_item = self._create_overlay_from_mask(color_mask)
            self.data_handler.active_color_overlays.append(overlay_item)
            if self.undo_manager:
                action = ColorOverlayAction(
                    [overlay_item],
                    self.gui.image_scene,
                    self.data_handler.active_color_overlays,
                    description="Replace Color"
                )
                self.undo_manager.push_action(action)

    def show_color_profile(self, palette):
        from ColorProfile import profile_name
        self.recolor_from_database_button.setToolTip(
            f"Recolor with the colors of the active color profile ({profile_name(palette)})")

    def recolor_color_from_db(self):
        """Recolour the image with the colours of the active colour profile (P8.5; asked for if none is set)."""
        if self.data_handler.image_matrix is None:
            return
        palette = self.data_handler.color_profiles.require()
        if palette is None:  # B14: no profile chosen
            return

        color_list = palette.get_color_list()
        if not color_list:
            log.error("No colors available in the database.")
            return
        
        # Recolor all opaque pixels; transparent pixels stay transparent (alpha of the overlay = alpha of the image)
        image_matrix = self.data_handler.image_matrix.copy()
        pixels = image_matrix[..., :3].reshape(-1, 3)  # (num_pixels, 3)
        palette = np.stack(color_list)        # (num_palette, 3)

        # B14: match only the unique colours (pixels x palette x 3 could exhaust memory)
        unique_colors, inverse = np.unique(pixels, axis=0, return_inverse=True)
        dists = np.sum((unique_colors[:, None, :].astype(np.int64) - palette[None, :, :]) ** 2, axis=2)
        closest = np.argmin(dists, axis=1)  # (num_unique,)

        # Map each pixel to its closest palette color
        recolored_pixels = palette[closest][inverse.reshape(-1)]  # (num_pixels, 3)

        # Reshape back to image
        recolored_image = image_doc.with_rgb(image_matrix, recolored_pixels.reshape(image_matrix.shape[:2] + (3,)))

        h, w = recolored_image.shape[:2]
        img = QImage(recolored_image.data, w, h, w * 4, QImage.Format.Format_RGBA8888)
        img = img.copy() # Important: data copy
        
        # This is not a transparent overlay, but a completely new image
        # We simply place it on top.
        overlay_item = QGraphicsPixmapItem(QPixmap.fromImage(img), self.gui.image_item)
        overlay_item.setZValue(10)
        
        # overlay_item.setPos(self.gui.image_item.pos())
        # self.gui.image_scene.addItem(overlay_item)
        self.data_handler.active_color_overlays.append(overlay_item)
        if self.undo_manager:
            action = ColorOverlayAction(
                [overlay_item],
                self.gui.image_scene,
                self.data_handler.active_color_overlays,
                description="DB Recolor"
            )
            self.undo_manager.push_action(action)

    def _create_overlay_from_mask(self, mask_boolean, colors=None, erases=None):
        """
        Efficiently converts a boolean mask (H, W) into a QGraphicsPixmapItem overlay.
        colors: RGBA (H, W, 4) of the pixels instead of the active colour, then with erases.
        """
        # P6.5: the pixmap only covers the bounding box of the mask (placed there via setOffset)
        rows, cols = np.flatnonzero(mask_boolean.any(axis=1)), np.flatnonzero(mask_boolean.any(axis=0))
        y0, x0 = (rows[0], cols[0]) if len(rows) else (0, 0)
        y1, x1 = (rows[-1] + 1, cols[-1] + 1) if len(rows) else (1, 1)
        mask_boolean = mask_boolean[y0:y1, x0:x1]
        h, w = mask_boolean.shape

        # 1. Create RGBA array (4 channels: R, G, B, Alpha)
        rgba_overlay = np.zeros((h, w, 4), dtype=np.uint8)

        # 2./3. Only set pixels where the mask is True; transparent colour shows a checkerboard and erases on imprint
        erases = self.erasing if erases is None else erases
        if colors is not None:
            rgba_overlay[mask_boolean] = colors[y0:y1, x0:x1][mask_boolean]
        elif erases:
            rgba_overlay[mask_boolean] = self._checker_rgba(y1, x1)[y0:y1, x0:x1][mask_boolean]  # pattern aligned to the image
        else:
            rgba_overlay[mask_boolean] = self.active_color
        
        # 4. Convert to QImage
        # Format_RGBA8888 expects 4 bytes per pixel (R, G, B, A)
        overlay_img = QImage(rgba_overlay.data, w, h, QImage.Format.Format_RGBA8888)
        
        # 5. Create QGraphicsItem as child of image item
        # (keeps its alpha channel although every pixel may be opaque: the eraser preview clears pixels in it)
        pixmap_item = QGraphicsPixmapItem(
            QPixmap.fromImage(overlay_img, QtCore.Qt.ImageConversionFlag.NoOpaqueDetection), self.gui.image_item)
        pixmap_item.setOffset(float(x0), float(y0))
        pixmap_item.setZValue(10) # Above background
        pixmap_item.erases = erases
        return pixmap_item

    def imprint_color_overlays(self):
        """
        Bakes vector/overlay items into a pixel matrix and sends it to data_handler.
        Does NOT update the image_item directly.
        """
        if not self.data_handler.active_color_overlays:
            return 
        
        before_matrix = self.data_handler.image_matrix.copy() if self.data_handler.image_matrix is not None else None
        imprinted_items = list(self.data_handler.active_color_overlays)


        
        # 1.-2. paint the overlays onto a copy of the current pixmap, then take them out of the scene
        overlay_items = list(self.data_handler.active_color_overlays)
        parents = [item.parentItem() for item in overlay_items]  # before removeItem drops them (undo puts them back)
        result_pixmap = self._paint_pending_overlays(overlay_items)
        for item in overlay_items:
            if item.scene() is not None:
                self.gui.image_scene.removeItem(item)

        # 3. ensure lists are cleared
        self.data_handler.active_color_overlays.clear()
        self.data_handler.text_overlays.clear()
        self.data_handler.geometry_overlays.clear()

        # 4. QPixmap -> numpy
        self.data_handler.image_matrix = self._pixmap_to_rgba(result_pixmap)  # the data handler binarizes the alpha

        after_matrix = self.data_handler.image_matrix.copy()
        if self.undo_manager and before_matrix is not None:
            active_item = getattr(getattr(self.undo_manager, "image_controller", None), "active_image_item", None)
            if active_item is None and hasattr(self.gui, "images_ListWidget"):
                active_item = self.gui.images_ListWidget.currentItem()
            action = ImprintColorOverlaysAction(
                self.data_handler, self.gui, getattr(self.undo_manager, "image_controller", None),
                before_matrix, after_matrix, imprinted_items,
                self.gui.image_scene, self.data_handler.active_color_overlays,
                image_item=active_item,
                description="Imprint Color Overlays",
                parent_items=parents,
            )
            self.undo_manager.push_action(action)

        #ensure to reset contours
        self.contours_visible = False
        self.contour_overlay_item = None
        self._remove_contour_warnings()
        self.draw_contour_button.setChecked(False)





    @staticmethod
    def _pixmap_to_rgba(pixmap):
        return ImageColorer._qimage_to_rgba(pixmap.toImage())

    @staticmethod
    def _qimage_to_rgba(image):
        if image.format() != QImage.Format.Format_RGBA8888:
            image = image.convertToFormat(QImage.Format.Format_RGBA8888)
        width, height = image.width(), image.height()
        ptr = image.bits()
        ptr.setsize(height * width * 4)
        return np.frombuffer(ptr, np.uint8).reshape((height, width, 4)).copy()  # python owns the data

    def _paint_pending_overlays(self, overlay_items):
        """A copy of the current image pixmap with `overlay_items` painted onto it in order (erasing items cut
        out); the items stay in the scene."""
        # always with alpha channel: erasing on a pixmap without alpha (Qt drops it for fully opaque images) gave black
        image = self.gui.image_item.pixmap().toImage().convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
        result_pixmap = QPixmap.fromImage(image, QtCore.Qt.ImageConversionFlag.NoOpaqueDetection)
        painter = QPainter(result_pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        for item in overlay_items:
            self._paint_overlay(painter, item, cut_out=getattr(item, "erases", False))
        painter.end()
        return result_pixmap

    @staticmethod
    def _paint_overlay(painter, item, cut_out):
        """Paint one overlay in image pixels; cut_out: remove its pixels from the target instead."""
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationOut if cut_out
                                   else QPainter.CompositionMode.CompositionMode_SourceOver)
        if isinstance(item, QGraphicsPathItem):
            painter.setPen(item.pen())
            painter.setBrush(item.brush())  # pen strokes are filled pixel regions (Brush)
            painter.drawPath(item.path())
            painter.setBrush(QBrush())
        elif isinstance(item, QGraphicsPixmapItem):
            painter.drawPixmap((item.pos() + item.offset()).toPoint(), item.pixmap())
        else:  # text and geometries: they paint themselves, in their own coordinates
            painter.save()
            painter.translate(item.pos())
            painter.setTransform(item.transform(), True)
            if hasattr(item, 'paint_to_painter'):
                item.paint_to_painter(painter)
            else:
                item.paint(painter, None, None)
            painter.restore()

    def restore_uncolored_image(self):
        if self.data_handler.active_color_overlays:
            for item in self.data_handler.active_color_overlays:
                self.gui.image_scene.removeItem(item)
            self.data_handler.active_color_overlays.clear()
            self.temp_path_item = None
            self.current_path = None

    def undo_coloring(self, event=None):
        """ Handles both Vector Undo and Pixel Undo transparently via UndoRedoManager. """
        if getattr(self, "undo_manager", None) and self.undo_manager.undo():
            return
        
        # Priority 1: Undo active vector drawings (not yet imprinted)
        if self.data_handler.active_color_overlays:
            # Remove last drawn stroke/item
            last_item = self.data_handler.active_color_overlays.pop()
            if last_item.scene() is not None:
                self.gui.image_scene.removeItem(last_item)
            


            if hasattr(self.data_handler, "update_color_ovleray_imprint_button"):
                self.data_handler.update_color_ovleray_imprint_button()
            if hasattr(self.gui, "image_canvas") and self.gui.image_canvas:
                self.gui.image_canvas.viewport().update()
            if hasattr(self.gui, "image_scene") and self.gui.image_scene:
                self.gui.image_scene.update()
            return

        # Priority 2: Undo Imprint (Revert pixel changes)
        # if self.pixel_history:
        #     # Restore last saved pixmap
        #     previous_pixmap = self.pixel_history.pop()
        #     self.background_item.setPixmap(previous_pixmap)
        #     print("Undid imprint (restored pixels).")
        # else:
        #     print("Nothing to undo.")
        

    ### CONTOUR METHODS ###

    def toggle_contours(self):
        if not self.contours_visible:
            # Outlines are currently not visible; show them
            self.contours_visible = True
            self.draw_contour_button.setChecked(True)
            self.find_image_contours()

        else:
            # Outlines are visible; hide them
            self.contours_visible = False
            self.draw_contour_button.setChecked(False)
            # Hide overlay instead of removing it
            if self.contour_overlay_item is not None:
                self.contour_overlay_item.hide()
                if self.contour_overlay_item in self.data_handler.active_color_overlays:
                    self.data_handler.active_color_overlays.remove(self.contour_overlay_item) # Remove from undo stack when hidden
            if self.contour_warning_item is not None:
                self.contour_warning_item.hide()

    def find_image_contours(self):
        """Find contours and create an overlay for display."""
        try:
            # Remove old overlay if it exists
            if self.contour_overlay_item is not None:
                self.gui.image_scene.removeItem(self.contour_overlay_item)
                if self.contour_overlay_item in self.data_handler.active_color_overlays:
                    self.data_handler.active_color_overlays.remove(self.contour_overlay_item)
                self.contour_overlay_item = None
            self._remove_contour_warnings()

            # Get the current image data
            mode = self.contouring_mode_combobox.currentText()
            image_matrix = image_doc.rgb_filled(self.data_handler.image_matrix)
            height, width = image_matrix.shape[:2]

            # Find contours
            if mode == "shapes":
                region = None
                if self.data_handler.active_mask_index != -1:
                    region = self.data_handler.masks_list[self.data_handler.active_mask_index] == 1
                contours = contour_tools.shape_contours(contour_tools.shape_mask(
                    self.data_handler.image_matrix, region, tolerance=self.contour_sensitivity_spinbox.value()))
            elif mode == "color regions":
                # P6.7: exact outline of every area of one colour (no edge detection, independent of sensitivity)
                rgba = self.data_handler.image_matrix
                packed = np.ascontiguousarray(rgba).view(np.uint32)[..., 0]
                region = np.ones((height, width), bool)
                if self.data_handler.active_mask_index != -1:
                    region = self.data_handler.masks_list[self.data_handler.active_mask_index] == 1
                contours = []
                for color in np.unique(packed[(rgba[..., 3] > 0) & region]):
                    color_mask = ((packed == color) & region).astype(np.uint8)
                    contours.extend(cv2.findContours(color_mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_SIMPLE)[0])
            elif mode == "only external":
                contours, _ = cv2.findContours(self._contour_edges(image_matrix), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            elif mode == "all":
                contours, _ = cv2.findContours(self._contour_edges(image_matrix), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
            
            # cv2.RETR_EXTERNAL - Only extremnp.outerer contours (current, fastest)
            # cv2.RETR_LIST - All contours, no hierarchy
            # cv2.RETR_TREE - All contours with full hierarchy (parent-child relationships)
            # cv2.RETR_CCOMP - All contours in 2-level hierarchy
            
            # Create a mask with all the actual contour pixels
            contour_mask = np.zeros((height, width), dtype=np.uint8)
            # Draw contours on the mask with thickness
            cv2.drawContours(contour_mask, contours, -1, 1, thickness=self.contour_thickness_spinbox.value())

            # contour pixels are the boundary of the "To Contours" flood fill
            self.contour_mask = contour_mask == 1

            # Create overlay from the contour mask
            self.contour_overlay_item = self._create_overlay_from_mask(contour_mask.astype(bool))

            # Set overlay visibility based on contours_visible flag
            if self.contour_overlay_item is not None:
                if self.contours_visible:
                    self.contour_overlay_item.show()
                    self.data_handler.active_color_overlays.append(self.contour_overlay_item)
                else:
                    self.contour_overlay_item.hide()
                    if self.contour_overlay_item in self.data_handler.active_color_overlays:
                        self.data_handler.active_color_overlays.remove(self.contour_overlay_item)
            
            # Finally store contours as list of polylines and pass to datahandler for NC-Data Generation
            self.contours_list = []
            for idx, contour in enumerate(contours):
                # Convert contour to a list of (x, y) tuples
                polyline = contour.squeeze().tolist()
                # Perform further processing as needed
                self.contours_list.append(polyline)
            self.data_handler.contours_list = self.contours_list

            # Flag contours that do not close (they would leave an uncut gap in the toolpath)
            open_contours = contour_tools.find_open_contours(contours)
            self.data_handler.open_contours = open_contours
            if open_contours:
                log.warning("%d of %d contours are not closed", len(open_contours), len(contours))
                self._show_contour_warnings(contours, open_contours, height, width)

        except Exception:
            log.exception("Error finding image outlines")

    def _contour_edges(self, image_matrix):
        """Canny edges (inside the active mask) with small gaps bridged and widened by the contour space."""
        # Only apply edge detection to the masked region if there is one, otherwise to the whole image
        threshold1 = self.contour_sensitivity_spinbox.value()
        threshold2 = threshold1*3
        if self.data_handler.active_mask_index != -1:
            active_mask = self.data_handler.masks_list[self.data_handler.active_mask_index]
            # Use original image for edge detection, but only inside the mask
            edges = cv2.Canny(image_matrix, threshold1=threshold1, threshold2=threshold2)
            # Zero out edges outside the mask
            edges[active_mask == 0] = 0
        else:
            edges = cv2.Canny(image_matrix, threshold1=threshold1, threshold2=threshold2)

        # threshold1: Lower = more edges detected (more sensitive)
        # threshold2: Should be 2-3x threshold1

        # Canny loses a few pixels at sharp / narrow corners: join stroke ends across such small gaps,
        # otherwise the edge is an open line and its contour (and the toolpath) has a gap there
        edges, _ = contour_tools.bridge_gaps(edges)

        # Make edges "wider" by dilation
        kernel = np.ones((self.contour_space_spinbox.value(), self.contour_space_spinbox.value()), np.uint8)
        edges = cv2.dilate(edges, kernel, iterations=1)
        return edges

    def _remove_contour_warnings(self):
        if self.contour_warning_item is not None:
            if self.contour_warning_item.scene() is not None:
                self.contour_warning_item.scene().removeItem(self.contour_warning_item)
            self.contour_warning_item = None

    def _show_contour_warnings(self, contours, open_contours, height, width):
        """Red overlay of the open contours with a circle around every gap end (display only, never imprinted)."""
        marks = np.zeros((height, width, 4), np.uint8)
        red = (230, 30, 30, 255)
        cv2.drawContours(marks, [contours[i] for i, _ in open_contours], -1, red, thickness=1)
        for _, gaps in open_contours:
            for point in gaps:
                cv2.circle(marks, point, 4, red, thickness=1)
        image = QImage(marks.data, width, height, QImage.Format.Format_RGBA8888)
        self.contour_warning_item = QGraphicsPixmapItem(QPixmap.fromImage(image), self.gui.image_item)
        self.contour_warning_item.setZValue(11)  # above the contour overlay
        self.contour_warning_item.setVisible(self.contours_visible)

    def clean_up_image_colors(self):
        """P8.3: reduce the image to a few clear colour areas without anti-aliasing traces (see core/palette.py)."""
        if self.data_handler.image_matrix is None:
            return
        params = getattr(self, "_cleanup_params", {"n_colors": 8, "min_region": 6, "edge_threshold": 12.0})
        dialog = QtWidgets.QDialog(self.gui)
        dialog.setWindowTitle("Clean Up Colors")
        form = QtWidgets.QFormLayout(dialog)
        n_colors = QtWidgets.QSpinBox(minimum=1, maximum=64, value=params["n_colors"])
        n_colors.setToolTip("Number of colours of the result")
        min_region = QtWidgets.QSpinBox(minimum=1, maximum=10000, value=params["min_region"], suffix=" px")
        min_region.setToolTip("Colour areas smaller than this are merged into their neighbour")
        edge = QtWidgets.QDoubleSpinBox(minimum=1, maximum=100, value=params["edge_threshold"], decimals=1)
        edge.setToolTip("Colour difference (delta E) between neighbouring pixels that counts as an edge; "
                        "smaller = more pixels are treated as edge blends")
        form.addRow("Colors", n_colors)
        form.addRow("Min. region size", min_region)
        form.addRow("Edge sensitivity", edge)
        buttons = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        self._cleanup_params = {"n_colors": n_colors.value(), "min_region": min_region.value(), "edge_threshold": edge.value()}
        self.apply_color_cleanup(**self._cleanup_params)

    def apply_color_cleanup(self, n_colors=8, min_region=6, edge_threshold=12.0):
        ctx = self.undo_manager.record_image_matrix("Clean Up Colors") if self.undo_manager else nullcontext()
        with ctx:
            QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
            try:
                self.data_handler.image_matrix = palette.pixel_art_cleanup(
                    self.data_handler.image_matrix, n_colors, min_region, edge_threshold)
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()
