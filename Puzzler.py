"""Puzzler (Hatching group): a puzzle overlay over the whole image, cut by the laser.

Mode "Regular" (classic jigsaw pieces with knobs) or "Polygon" (random polygons) and the number of pieces (roughly,
Regular rounds it to a grid) define the puzzle; every generation is new at random ("New puzzle"; a change of mode or
number makes a new one too). The puzzle belongs to its image and always spans all of it. Its lines are drawn on the
canvas like the cut overlays. Buttons: export the lines as DXF, use them as the active hatch (toolpath), delete.
Geometry: core/puzzle.py.
"""
import logging
import random

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets, sip

import icons
import theme
from Cutting import CUT_COLOR, _icon_button
from core import cut_shapes, puzzle
from core.toolpath import Layer, MOVE_BURN, MOVE_TRAVEL
from HelperClasses import HatchCluster, HatchData
from UndoRedo import Action

log = logging.getLogger(__name__)

DEFAULT_PIECES = 24
MAX_PIECES = 2000
Z_PUZZLE = 19  # just below the cut overlays


def build_section(gui):
    """The Puzzler section (outside / inside frame like the other sections); widgets become gui attributes."""
    frame = QtWidgets.QGroupBox(objectName="puzzler_frame")
    frame.setProperty("styleClass", "outsideFrame")
    outer = QtWidgets.QVBoxLayout(frame)
    outer.setContentsMargins(0, 0, 0, 0)
    outer.setSpacing(0)
    inside = QtWidgets.QGroupBox("Puzzler", objectName="inside_puzzler_frame")
    inside.setProperty("styleClass", "insideFrame")
    outer.addWidget(inside)
    grid = QtWidgets.QGridLayout(inside)
    grid.setHorizontalSpacing(4)
    grid.setVerticalSpacing(4)

    gui.puzzle_mode_combobox = QtWidgets.QComboBox(objectName="puzzle_mode_combobox")
    gui.puzzle_mode_combobox.addItems(puzzle.MODES)
    gui.puzzle_mode_combobox.setItemData(0, "Classic jigsaw pieces with knobs", QtCore.Qt.ItemDataRole.ToolTipRole)
    gui.puzzle_mode_combobox.setItemData(1, "Random polygons", QtCore.Qt.ItemDataRole.ToolTipRole)
    gui.puzzle_pieces_spinbox = QtWidgets.QSpinBox(objectName="puzzle_pieces_spinbox")
    gui.puzzle_pieces_spinbox.setRange(2, MAX_PIECES)
    gui.puzzle_pieces_spinbox.setValue(DEFAULT_PIECES)
    gui.puzzle_pieces_spinbox.setKeyboardTracking(False)  # a new puzzle when the input is finished
    gui.puzzle_pieces_spinbox.setToolTip("Number of pieces (roughly: Regular rounds it to a grid)")
    gui.puzzle_count_label = QtWidgets.QLabel(objectName="puzzle_count_label")
    gui.puzzle_count_label.setWordWrap(True)
    for widget in (gui.puzzle_mode_combobox, gui.puzzle_pieces_spinbox):  # as wide as the section allows
        widget.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
    grid.addWidget(QtWidgets.QLabel("Mode"), 0, 0)
    grid.addWidget(gui.puzzle_mode_combobox, 0, 1)
    grid.addWidget(QtWidgets.QLabel("Pieces"), 1, 0)
    grid.addWidget(gui.puzzle_pieces_spinbox, 1, 1)
    grid.addWidget(gui.puzzle_count_label, 2, 0, 1, 2)
    grid.setColumnStretch(1, 1)

    buttons = QtWidgets.QHBoxLayout()
    buttons.setSpacing(2)  # three pictograms + "Use as Hatch" fit the panel width
    gui.puzzle_new_button = _icon_button("puzzle_new_button", "New puzzle over the whole image (new at random)")
    gui.puzzle_delete_button = _icon_button("puzzle_delete_button", "Delete the puzzle of this image")
    gui.puzzle_export_button = _icon_button("puzzle_export_button", "Export the puzzle as .dxf")
    gui.puzzle_use_as_hatch_button = QtWidgets.QPushButton("Use as Hatch", objectName="puzzle_use_as_hatch_button")
    gui.puzzle_use_as_hatch_button.setToolTip("Use the puzzle lines as the active hatch (toolpath; the border last)")
    gui.puzzle_use_as_hatch_button.setProperty("styleClass", "PrimaryButton")
    gui.puzzle_use_as_hatch_button.setIconSize(QtCore.QSize(18, 18))
    gui.puzzle_use_as_hatch_button.setFixedHeight(30)
    for button in (gui.puzzle_new_button, gui.puzzle_delete_button, gui.puzzle_export_button):
        buttons.addWidget(button)
    buttons.addStretch(1)
    buttons.addWidget(gui.puzzle_use_as_hatch_button)
    grid.addLayout(buttons, 3, 0, 1, 2)

    _set_icons(gui)
    theme.on_change(lambda: _set_icons(gui))  # bright / dark mode
    gui.puzzler_frame = frame
    gui.inside_puzzler_frame = inside
    return frame


def _set_icons(gui):
    gui.puzzle_new_button.setIcon(icons.icon("puzzle-new"))
    gui.puzzle_delete_button.setIcon(icons.icon("puzzle-delete"))
    gui.puzzle_export_button.setIcon(icons.icon("puzzle-export"))
    gui.puzzle_use_as_hatch_button.setIcon(icons.icon("puzzle-to-hatch"))


class PuzzleAction(Action):
    """Undo / redo of a new or deleted puzzle of one image."""

    def __init__(self, manager, document, before, after, description):
        super().__init__(description)
        self.manager, self.document = manager, document
        self.before = dict(before) if before else None
        self.after = dict(after) if after else None

    def undo(self):
        self.document.puzzle = dict(self.before) if self.before else None
        self.manager.refresh()

    def redo(self):
        self.document.puzzle = dict(self.after) if self.after else None
        self.manager.refresh()


class PuzzlerManager(QtCore.QObject):
    """The puzzle of the active image: settings, canvas overlay, export, hatch."""

    def __init__(self, data_handler, gui, hatcher):
        super().__init__(gui.puzzler_frame)  # (no signals after the window is closed)
        self.data_handler, self.gui, self.hatcher = data_handler, gui, hatcher
        self.undo_manager = getattr(data_handler, "undo_manager", None)
        self._item = None
        self._updating = False
        gui.puzzle_new_button.clicked.connect(lambda: self.new_puzzle())
        gui.puzzle_delete_button.clicked.connect(self.delete_puzzle)
        gui.puzzle_export_button.clicked.connect(lambda: self.export_dxf())
        gui.puzzle_use_as_hatch_button.clicked.connect(self.use_as_hatch)
        gui.puzzle_mode_combobox.currentTextChanged.connect(self._on_settings_changed)
        gui.puzzle_pieces_spinbox.valueChanged.connect(self._on_settings_changed)
        data_handler.add_image_changed_callback(self.refresh)
        data_handler.image_shape_changed_callback_list.append(self.refresh)
        self.refresh()

    # --- state ---
    def document(self):
        return self.data_handler.active_document

    def settings(self):
        return self.gui.puzzle_mode_combobox.currentText(), self.gui.puzzle_pieces_spinbox.value()

    def image_size(self):
        image = self.data_handler.image_matrix
        return (image.shape[1], image.shape[0]) if image is not None else (0, 0)

    def lines(self):
        """The cut lines of the active image's puzzle in image pixels (see core.puzzle.generate); [] without."""
        document = self.document()
        if document is None or not document.puzzle:
            return []
        w, h = self.image_size()
        p = document.puzzle
        return puzzle.generate(p["mode"], p["pieces"], w, h, p["seed"])

    # --- actions ---
    def new_puzzle(self, seed=None):
        """A new puzzle with the current settings over the whole active image (new at random)."""
        document = self.document()
        if document is None:
            QtWidgets.QMessageBox.information(self.gui, "Puzzler", "Load an image first.")
            return None
        mode, pieces = self.settings()
        after = {"mode": mode, "pieces": pieces, "seed": random.getrandbits(32) if seed is None else int(seed)}
        self._set(document, after, "New Puzzle")
        return after

    def delete_puzzle(self):
        document = self.document()
        if document is not None and document.puzzle:
            self._set(document, None, "Delete Puzzle")

    def _set(self, document, after, description):
        before = document.puzzle
        document.puzzle = dict(after) if after else None
        if self.undo_manager is not None:
            self.undo_manager.push_action(PuzzleAction(self, document, before, after, description))
        self.refresh()

    def _on_settings_changed(self, *_):
        """A change of mode or number of pieces makes a new puzzle (if the image has one)."""
        if self._updating:
            return
        document = self.document()
        if document is not None and document.puzzle:
            self.new_puzzle()
        else:
            self._show_count()

    # --- view ---
    def refresh(self):
        """Settings of the active image's puzzle, its overlay and the piece count."""
        if sip.isdeleted(self.gui.puzzle_mode_combobox):
            return
        document = self.document()
        if document is not None and document.puzzle:
            self._updating = True
            try:
                self.gui.puzzle_mode_combobox.setCurrentText(document.puzzle["mode"])
                self.gui.puzzle_pieces_spinbox.setValue(document.puzzle["pieces"])
            finally:
                self._updating = False
        self._draw()
        self._show_count()
        has = bool(document is not None and document.puzzle)
        for button in (self.gui.puzzle_delete_button, self.gui.puzzle_export_button,
                       self.gui.puzzle_use_as_hatch_button):
            button.setEnabled(has)

    def _show_count(self):
        mode, pieces = self.settings()
        w, h = self.image_size()
        if not w:
            self.gui.puzzle_count_label.setText("")
            return
        count = puzzle.piece_count(mode, pieces, w, h)
        text = f"{count} pieces"
        if mode == "Regular":
            rows, cols = puzzle.grid_size(pieces, w, h)
            text += f" ({cols} × {rows})"
        ppm = self.data_handler.pixel_per_mm or 1
        text += f", about {w / ppm * h / ppm / count / 100:.1f} cm² each"
        document = self.document()
        if document is None or not document.puzzle:
            text += " – no puzzle yet"
        self.gui.puzzle_count_label.setText(text)

    def _draw(self):
        if self._item is not None and not sip.isdeleted(self._item) and self._item.scene() is not None:
            self._item.scene().removeItem(self._item)
        self._item = None
        lines = self.lines()
        if not lines or sip.isdeleted(self.gui.image_item):
            return
        path = QtGui.QPainterPath()
        for line in lines:
            path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(x, y) for x, y in line]))
        self._item = QtWidgets.QGraphicsPathItem(path, self.gui.image_item)
        pen = QtGui.QPen(CUT_COLOR, 1.5)
        pen.setCosmetic(True)  # the same width at every zoom
        pen.setJoinStyle(QtCore.Qt.PenJoinStyle.RoundJoin)
        self._item.setPen(pen)
        self._item.setZValue(Z_PUZZLE)
        self._item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)

    # --- output ---
    def hatch_center(self):
        center = self.data_handler.center_for_hatch
        if center is not None:
            return float(center[0]), float(center[1])
        w, h = self.image_size()
        return (w - 1) / 2, (h - 1) / 2

    def mm_lines(self):
        """The cut lines in mm relative to the hatch centre, y up (as the cut overlays)."""
        ppm, center = self.data_handler.pixel_per_mm, self.hatch_center()
        return [cut_shapes.to_mm(line, center, ppm) for line in self.lines()]

    def toolpath_polylines(self):
        polylines = []
        for xy in self.mm_lines():
            moves = np.full(len(xy), MOVE_BURN)
            moves[0] = MOVE_TRAVEL
            polylines.append(np.column_stack([xy, np.zeros(len(xy)), moves]))
        return polylines

    def use_as_hatch(self):
        """The puzzle lines become the active hatch (one black layer, like the cut overlays)."""
        if not self.lines():
            QtWidgets.QMessageBox.information(self.gui, "Use as Hatch", "Make a puzzle first.")
            return None
        hatcher = self.hatcher
        hatcher.get_handler_data()
        cluster = HatchCluster([Layer((0, 0, 0), self.toolpath_polylines())], hatcher.image_matrix,
                               ref_position=[0, 0, 0, 0], cluster_center_for_hatch=hatcher.center_for_hatch,
                               cylinder_radius=0)
        hatcher.hatch_data = HatchData([cluster], f"Puzzle ({self.document().puzzle['mode']})")
        hatcher.set_handler_data()
        return hatcher.hatch_data

    def export_dxf(self, path=None):
        if not self.lines():
            QtWidgets.QMessageBox.information(self.gui, "Export DXF", "Make a puzzle first.")
            return None
        if path is None:
            path, _ = QtWidgets.QFileDialog.getSaveFileName(self.gui, "Export DXF", "", "DXF Files (*.dxf)")
            if not path:
                return None
            if not path.lower().endswith(".dxf"):
                path += ".dxf"
        entities = [{"shape": "polyline", "points": xy} for xy in self.mm_lines()]
        cut_shapes.write_dxf(path, entities)
        log.info("puzzle exported to %s (%d lines)", path, len(entities))
        return path
