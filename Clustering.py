"""Clustering section (Hatching group): hatch masks divide a colour of the image into clusters for Smart Hatching.

The user chooses a colour of the image and draws masks for it (rectangle, ellipse, polygon - as the colour masks).
Hatch masks never change the image: the pixels of the colour inside a mask are hatched as clusters of their own
(Smart Hatching hatches cluster after cluster). Example: a large ring of one colour, cut into a few pieces, is
engraved piece by piece instead of line by line over the whole ring.

The masks belong to their image (ImageDocument.hatch_masks, core.hatch_masks), they move along when the image is
rotated / mirrored / cropped. Their outlines - and the cluster preview - are shown while the section is open.

Editing works as with the colour masks: a click on a mask selects it, Edit shows the handles to resize it (corners
and edge middles; polygons: their corners). Like a lifted colour mask, a selected hatch mask is moved by dragging it
and turned with the round handle above it (Shift: 15 degree steps) - while no other tool is on. Every drag is one
undo step.
"""
import logging
import math

import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets, sip

import CustomUiElements
import icons
import theme
from Cutting import _icon_button
from core import hatch_masks
from UndoRedo import Action

log = logging.getLogger(__name__)

SHAPE_BUTTONS = (("rectangle", "Rectangle", "mask-rect"), ("ellipse", "Ellipse", "mask-ellipse"),
                 ("polygon", "Polygon", "mask-polygon"))
OUTLINE_COLOR = QtGui.QColor(255, 145, 0)  # hatch masks: orange dashes (colour masks: cyan)
PREVIEW_COLORS = [(230, 57, 70), (29, 136, 229), (67, 160, 71), (255, 179, 0), (142, 36, 170), (0, 172, 193),
                  (244, 81, 30), (124, 179, 66), (94, 53, 177), (216, 27, 96), (0, 137, 123), (255, 112, 67)]
CLOSE_DISTANCE_PX = 10  # polygon: a click this close (screen pixels) to the first point closes it
Z_OUTLINE, Z_PREVIEW = 15, 14


def _swatch(color):
    pixmap = QtGui.QPixmap(16, 16)
    pixmap.fill(QtGui.QColor(*color))
    return QtGui.QIcon(pixmap)


def color_text(color):
    return f"({color[0]}, {color[1]}, {color[2]})"


class _SectionFrame(QtWidgets.QGroupBox):
    """The section card; tells when it is shown or hidden (the outlines are only drawn while it is shown)."""
    visibility_changed = QtCore.pyqtSignal(bool)

    def showEvent(self, event):
        super().showEvent(event)
        self.visibility_changed.emit(True)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.visibility_changed.emit(False)


def build_section(gui):
    """The Clustering section (outside / inside frame like the other sections); widgets become gui attributes."""
    frame = _SectionFrame(objectName="clustering_frame")
    frame.setProperty("styleClass", "outsideFrame")
    outer = QtWidgets.QVBoxLayout(frame)
    outer.setContentsMargins(0, 0, 0, 0)
    inside = QtWidgets.QGroupBox("Clustering", objectName="inside_clustering_frame")
    inside.setProperty("styleClass", "insideFrame")
    outer.addWidget(inside)
    grid = QtWidgets.QGridLayout(inside)
    grid.setHorizontalSpacing(4)
    grid.setVerticalSpacing(4)

    gui.cluster_color_combobox = QtWidgets.QComboBox(objectName="cluster_color_combobox")
    gui.cluster_color_combobox.setToolTip("The image colour the hatch masks divide into clusters")
    gui.cluster_color_combobox.setSizePolicy(QtWidgets.QSizePolicy.Policy.Ignored, QtWidgets.QSizePolicy.Policy.Fixed)
    grid.addWidget(QtWidgets.QLabel("Color"), 0, 0)
    grid.addWidget(gui.cluster_color_combobox, 0, 1, 1, 3)

    shapes = QtWidgets.QHBoxLayout()
    shapes.setSpacing(4)
    gui.cluster_shape_buttons = {}
    for shape, label, _ in SHAPE_BUTTONS:
        how = "click the corners; double click, right click or a click on the first corner closes it; Backspace removes the last corner" \
            if shape == "polygon" else "drag on the image"
        button = _icon_button(f"cluster_{shape}_button", f"Draw a {label.lower()} hatch mask ({how})", checkable=True)
        shapes.addWidget(button)
        gui.cluster_shape_buttons[shape] = button
    gui.cluster_edit_button = _icon_button("cluster_edit_button", "Edit the selected hatch mask: handles to "
                                           "resize it (polygon: move its corners)", checkable=True)
    shapes.addWidget(gui.cluster_edit_button)
    shapes.addStretch(1)
    gui.cluster_preview_button = _icon_button("cluster_preview_button",
                                              "Show the clusters of the colour (each in its own colour)", True)
    shapes.addWidget(gui.cluster_preview_button)
    grid.addLayout(shapes, 1, 0, 1, 4)

    gui.cluster_mask_list_widget = QtWidgets.QListWidget(objectName="cluster_mask_list_widget")
    gui.cluster_mask_list_widget.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection)
    gui.cluster_mask_list_widget.setMaximumHeight(120)
    grid.addWidget(gui.cluster_mask_list_widget, 2, 0, 1, 4)

    buttons = QtWidgets.QHBoxLayout()
    buttons.setSpacing(4)
    gui.cluster_delete_button = _icon_button("cluster_delete_button", "Delete the selected hatch masks (Del)")
    gui.cluster_delete_all_button = _icon_button("cluster_delete_all_button", "Delete all hatch masks of the image")
    buttons.addWidget(gui.cluster_delete_button)
    buttons.addWidget(gui.cluster_delete_all_button)
    buttons.addStretch(1)
    gui.cluster_count_label = QtWidgets.QLabel(objectName="cluster_count_label")
    gui.cluster_count_label.setToolTip("Clusters of the colour that Smart Hatching hatches one after the other")
    buttons.addWidget(gui.cluster_count_label)
    grid.addLayout(buttons, 3, 0, 1, 4)
    grid.setColumnStretch(1, 1)

    _set_icons(gui)
    theme.on_change(lambda: _set_icons(gui))
    gui.clustering_frame = frame
    gui.inside_clustering_frame = inside
    return frame


def _set_icons(gui):
    for shape, _, icon_name in SHAPE_BUTTONS:
        gui.cluster_shape_buttons[shape].setIcon(icons.icon(icon_name))
    gui.cluster_preview_button.setIcon(icons.icon("clusters"))
    gui.cluster_edit_button.setIcon(icons.icon("mask-edit"))
    gui.cluster_delete_button.setIcon(icons.icon("delete"))
    gui.cluster_delete_all_button.setIcon(icons.icon("delete-all"))


class HatchMaskAction(Action):
    """Undo / redo of a change of the hatch masks of one image (snapshots of the list)."""

    def __init__(self, manager, document, before, after, description):
        super().__init__(description)
        self.manager, self.document = manager, document
        self.before, self.after = [dict(m) for m in before], [dict(m) for m in after]

    def undo(self):
        self.document.hatch_masks = [dict(m) for m in self.before]
        self.manager.refresh()

    def redo(self):
        self.document.hatch_masks = [dict(m) for m in self.after]
        self.manager.refresh()


class ClusteringManager(QtCore.QObject):
    """Hatch masks of the active image: drawing, list, outlines, cluster preview; the masks for the hatcher."""

    def __init__(self, data_handler, gui, event_handler, hatcher):
        super().__init__(gui.clustering_frame)  # (no signals after the window is closed)
        self.data_handler, self.gui = data_handler, gui
        self.undo_manager = getattr(data_handler, "undo_manager", None)
        self.draw_shape = None
        self.on_tool_activated = None  # set by Tools.SingleActiveTool
        self._start = None             # rectangle / ellipse: pixel where the drag started
        self._polygon = []             # polygon: its corners so far
        self._cursor = None            # polygon: the pixel under the mouse (the preview's open end)
        self._preview = None           # the shape being drawn
        self._outlines = []
        self._cluster_item = None
        self._updating = False
        self.edit_mode = False         # Edit: resize handles for the selected mask
        self.other_tool_active = lambda: False  # set by Tools.SingleActiveTool: dragging masks only without a tool
        self._handles = []             # [(item, kind, data)] of the selected mask
        self._drag = None              # the running move / resize / turn

        hatcher.hatch_masks_provider = self.hatch_masks
        for shape, button in gui.cluster_shape_buttons.items():
            button.toggled.connect(lambda on, s=shape: self.set_draw_shape(s if on else None))
        gui.cluster_edit_button.toggled.connect(self.set_edit_mode)
        gui.cluster_preview_button.toggled.connect(lambda *_: self.refresh_view())
        gui.cluster_color_combobox.currentIndexChanged.connect(lambda *_: self.refresh_view())
        gui.cluster_mask_list_widget.itemSelectionChanged.connect(self._on_list_selection)
        gui.cluster_delete_button.clicked.connect(self.delete_selected)
        gui.cluster_delete_all_button.clicked.connect(self.delete_all)
        CustomUiElements.enable_rename(gui.cluster_mask_list_widget, self._rename,
                                       lambda item: self.masks()[gui.cluster_mask_list_widget.row(item)].get("name")
                                       or item.text())
        data_handler.add_image_changed_callback(self.refresh)
        data_handler.image_shape_changed_callback_list.append(self.refresh)
        data_handler.add_image_resized_callback(self.refresh_view)
        event_handler.add_canvas_event_filter(self._canvas_filter)  # while drawing, no other tool sees the mouse
        gui.clustering_frame.visibility_changed.connect(self._on_visibility)  # outlines only while it is shown
        self.refresh()

    # --- data ---
    def document(self):
        return self.data_handler.active_document

    def masks(self):
        document = self.document()
        return document.hatch_masks if document is not None else []

    def hatch_masks(self):
        """For the hatcher: [(colour, bool mask (H, W) in image orientation)] of the active image."""
        image = self.data_handler.image_matrix
        if image is None:
            return []
        colors = set(self.image_colors())
        return [(m["color"], hatch_masks.rasterize(m, image.shape)) for m in self.masks() if m["color"] in colors]

    def image_colors(self):
        image = self.data_handler.image_matrix
        return [] if image is None else hatch_masks.image_colors(image, self.data_handler.color_counts())

    def current_color(self):
        data = self.gui.cluster_color_combobox.currentData()
        return tuple(int(v) for v in data) if data is not None else None

    def color_index(self, color):
        """Index of `color` in the colour drop-down, -1 if the image has no such colour (findData cannot compare
        tuples)."""
        combo = self.gui.cluster_color_combobox
        for i in range(combo.count()):
            if tuple(int(v) for v in combo.itemData(i)) == tuple(color[:3]):
                return i
        return -1

    def select_color(self, color):
        index = self.color_index(color)
        if index >= 0:
            self.gui.cluster_color_combobox.setCurrentIndex(index)
        return index >= 0

    def _change(self, new_masks, description):
        document = self.document()
        if document is None:
            return
        before = list(document.hatch_masks)
        document.hatch_masks = list(new_masks)
        if self.undo_manager is not None:
            self.undo_manager.push_action(HatchMaskAction(self, document, before, document.hatch_masks, description))
        self.refresh()

    def add_mask(self, shape, points, color=None):
        """Add a hatch mask for `color` (default: the chosen colour). Returns it, None without image / colour."""
        color = color or self.current_color()
        if self.document() is None or color is None:
            return None
        mask = hatch_masks.make(color, shape, points)
        if shape == "polygon" and len(mask["points"]) < 3:
            return None
        self._change(self.masks() + [mask], "Add Hatch Mask")
        self.gui.cluster_mask_list_widget.setCurrentRow(len(self.masks()) - 1)
        return mask

    def selected_rows(self):
        return sorted(self.gui.cluster_mask_list_widget.row(i)
                      for i in self.gui.cluster_mask_list_widget.selectedItems())

    def copy_selected(self):
        """Ctrl+C: copies of the selected hatch masks (dicts) as they are now."""
        masks = self.masks()
        return [dict(masks[row], points=list(masks[row]["points"])) for row in self.selected_rows()]

    def paste(self, copies, dx, dy):
        """Ctrl+V: append copies of the hatch masks moved by (dx, dy) image pixels and select them."""
        if not copies or self.document() is None:
            return []
        moved = hatch_masks.map_points(copies, lambda x, y: (x + dx, y + dy))
        for mask, source in zip(moved, copies):
            name = source.get("name")
            mask["name"] = (name if name.endswith(" copy") else f"{name} copy") if name else None
        first = len(self.masks())
        self._change(self.masks() + moved, "Paste Hatch Mask")
        widget = self.gui.cluster_mask_list_widget
        widget.clearSelection()
        for row in range(first, widget.count()):
            widget.item(row).setSelected(True)
        if widget.count() > first:
            widget.setCurrentRow(widget.count() - 1, QtCore.QItemSelectionModel.SelectionFlag.Select)
        return moved

    def delete_selected(self):
        rows = set(self.selected_rows())
        if rows:
            self._change([m for i, m in enumerate(self.masks()) if i not in rows], "Delete Hatch Mask")

    def delete_all(self):
        if not self.masks():
            return
        reply = QtWidgets.QMessageBox.question(self.gui, "Delete Hatch Masks",
                                               "Delete all hatch masks of this image?")
        if reply == QtWidgets.QMessageBox.StandardButton.Yes:
            self._change([], "Delete Hatch Masks")

    def _rename(self, item, name):
        row = self.gui.cluster_mask_list_widget.row(item)
        masks = [dict(m) for m in self.masks()]
        if 0 <= row < len(masks):
            masks[row]["name"] = name
            self._change(masks, "Rename Hatch Mask")

    # --- section ---
    def refresh(self):
        """Colours of the image, the mask list, outlines and preview (the image or its masks changed)."""
        if sip.isdeleted(self.gui.cluster_color_combobox):
            return
        combo = self.gui.cluster_color_combobox
        keep = self.current_color()
        colors = self.image_colors()
        for mask in self.masks():  # colours with masks first: they are what the user works on
            if mask["color"] in colors:
                colors.remove(mask["color"])
                colors.insert(0, mask["color"])
        combo.blockSignals(True)
        combo.clear()
        for color in colors:
            combo.addItem(_swatch(color), color_text(color), color)
        index = colors.index(keep) if keep in colors else 0
        combo.setCurrentIndex(index if colors else -1)
        combo.blockSignals(False)
        self._refresh_list()
        self.refresh_view()

    def _refresh_list(self):
        widget = self.gui.cluster_mask_list_widget
        selected = set(self.selected_rows())
        colors = set(self.image_colors())
        widget.blockSignals(True)
        widget.clear()
        counts = {}
        for i, mask in enumerate(self.masks()):
            counts[mask["shape"]] = counts.get(mask["shape"], 0) + 1
            name = mask.get("name") or f"{mask['shape']} #{counts[mask['shape']]}"
            text = f"{name}  {color_text(mask['color'])}"
            if mask["color"] not in colors:
                text += "  (color not in image)"
            item = QtWidgets.QListWidgetItem(_swatch(mask["color"]), text)
            widget.addItem(item)
            item.setSelected(i in selected)
        widget.blockSignals(False)
        self.gui.cluster_delete_button.setEnabled(bool(selected))
        self.gui.cluster_delete_all_button.setEnabled(bool(self.masks()))

    def _on_list_selection(self):
        if self._drag is not None:
            return
        rows = self.selected_rows()
        self.gui.cluster_delete_button.setEnabled(bool(rows))
        if len(rows) == 1:  # the colour of the chosen mask
            if self.color_index(self.masks()[rows[0]]["color"]) != self.gui.cluster_color_combobox.currentIndex():
                self.select_color(self.masks()[rows[0]]["color"])
        self._draw_outlines()

    def section_visible(self):
        return self.gui.clustering_frame.isVisible()

    def _on_visibility(self, shown):
        if not shown:
            self.set_draw_shape(None)
        self.refresh_view()

    def refresh_view(self):
        """Outlines, cluster preview and cluster count."""
        if sip.isdeleted(self.gui.cluster_count_label):
            return
        self._draw_outlines()
        self._draw_preview()

    def cluster_ids(self, color=None):
        color = color or self.current_color()
        image = self.data_handler.image_matrix
        if image is None or color is None:
            return None
        return hatch_masks.cluster_ids(image, color, self.masks())

    def _clear_items(self, items):
        for item in items:
            try:
                if item.scene() is not None:
                    item.scene().removeItem(item)
            except RuntimeError:  # deleted with the scene
                pass

    def _draw_outlines(self):
        self._clear_items(self._outlines)
        self._outlines = []
        if not self.section_visible() or self.data_handler.image_matrix is None:
            self._draw_handles()
            return
        selected = set(self.selected_rows())
        for i, mask in enumerate(self.masks()):
            item = QtWidgets.QGraphicsPathItem(mask_path(mask), self.gui.image_item)
            pen = QtGui.QPen(OUTLINE_COLOR, 3 if i in selected else 2, QtCore.Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            item.setPen(pen)
            item.setZValue(Z_OUTLINE)
            item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
            self._outlines.append(item)
        self._draw_handles()

    def _draw_preview(self):
        self._clear_items([self._cluster_item] if self._cluster_item is not None else [])
        self._cluster_item = None
        if not self.section_visible():  # (worked out when it is shown: it takes seconds on large images)
            return
        ids = self.cluster_ids()
        count = 0 if ids is None else int(ids.max()) + 1
        self.gui.cluster_count_label.setText(f"{count} cluster{'s' if count != 1 else ''}")
        if ids is None or not self.gui.cluster_preview_button.isChecked():
            return
        lut = np.array(PREVIEW_COLORS, dtype=np.uint8)
        rgba = np.zeros(ids.shape + (4,), dtype=np.uint8)
        inside = ids >= 0
        rgba[inside, :3] = lut[ids[inside] % len(lut)]
        rgba[inside, 3] = 255
        h, w = ids.shape
        image = QtGui.QImage(np.ascontiguousarray(rgba).data, w, h, w * 4, QtGui.QImage.Format.Format_RGBA8888).copy()
        self._cluster_item = QtWidgets.QGraphicsPixmapItem(QtGui.QPixmap.fromImage(image), self.gui.image_item)
        self._cluster_item.setZValue(Z_PREVIEW)
        self._cluster_item.setOpacity(0.85)
        self._cluster_item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)

    # --- drawing ---
    def set_draw_shape(self, shape):
        if sip.isdeleted(self.gui.image_canvas):
            return
        self._cancel_drawing()
        self.draw_shape = shape
        if shape and self.edit_mode:  # drawing ends the edit mode
            self._set_edit_checked(False)
        if shape and self.on_tool_activated is not None:
            self.on_tool_activated()  # Tools.SingleActiveTool: only one canvas tool at a time
        for s, button in self.gui.cluster_shape_buttons.items():
            if button.isChecked() != (s == shape):
                button.blockSignals(True)
                button.setChecked(s == shape)
                button.blockSignals(False)
        cursor = QtCore.Qt.CursorShape.CrossCursor if shape else QtCore.Qt.CursorShape.ArrowCursor
        self.gui.image_canvas.viewport().setCursor(cursor)

    _ending_tools = False

    def end_tools(self):
        """End drawing and the edit mode (Tools.SingleActiveTool: another tool was chosen)."""
        self._ending_tools = True
        try:
            self.set_draw_shape(None)
            self._set_edit_checked(False)
        finally:
            self._ending_tools = False

    def _set_edit_checked(self, on):
        button = self.gui.cluster_edit_button
        if button.isChecked() != on:
            button.blockSignals(True)
            button.setChecked(on)
            button.blockSignals(False)
        if self.edit_mode != on:
            self.edit_mode = on
            self._draw_handles()

    def set_edit_mode(self, on):
        if on:
            self.set_draw_shape(None)
            if self.on_tool_activated is not None:
                self.on_tool_activated()
        self._set_edit_checked(bool(on))

    # --- editing: handles, select, move, resize, turn ---
    def selected_row(self):
        rows = self.selected_rows()
        return rows[0] if len(rows) == 1 and rows[0] < len(self.masks()) else None

    def _scale(self):
        """Screen pixels per image pixel."""
        return abs(self.gui.image_canvas.transform().m11() * self.gui.image_item.scale()) or 1.0

    def handle_positions(self, mask):
        """[(kind, data, point)] of a mask's handles in image coordinates: "resize" (sx, sy) for rectangles /
        ellipses (only in Edit), "vertex" index for polygon corners (only in Edit), "turn" the turn handle."""
        out = []
        gap = 22 / self._scale()  # the turn handle sits 22 screen pixels above the shape
        if mask["shape"] == "polygon":
            if self.edit_mode:
                out += [("vertex", i, QtCore.QPointF(x + 0.5, y + 0.5)) for i, (x, y) in enumerate(mask["points"])]
            pts = np.asarray(mask["points"], dtype=float) + 0.5
            out.append(("turn", None, QtCore.QPointF((pts[:, 0].min() + pts[:, 0].max()) / 2, pts[:, 1].min() - gap)))
            return out
        cx, cy, w, h, rotation = hatch_masks.box(mask)
        a = math.radians(rotation)
        ca, sa = math.cos(a), math.sin(a)

        def at(u, v):
            return QtCore.QPointF(cx + u * ca - v * sa, cy + u * sa + v * ca)
        if self.edit_mode:
            for sx in (-1, 0, 1):
                for sy in (-1, 0, 1):
                    if sx or sy:
                        out.append(("resize", (sx, sy), at(sx * w / 2, sy * h / 2)))
        out.append(("turn", None, at(0, -h / 2 - gap)))
        return out

    def _draw_handles(self):
        self._clear_items([item for item, _, _ in self._handles])
        self._handles = []
        row = self.selected_row()
        if row is None or not self.section_visible() or self.data_handler.image_matrix is None \
                or sip.isdeleted(self.gui.image_item):
            return
        mask = self.masks()[row]
        for kind, data, point in self.handle_positions(mask):
            r = 6 if kind == "turn" else 5
            # in the scene, not a child of the image: constant size on screen, also beyond the image edge
            item = QtWidgets.QGraphicsEllipseItem(-r, -r, 2 * r, 2 * r)
            item.setFlag(QtWidgets.QGraphicsItem.GraphicsItemFlag.ItemIgnoresTransformations, True)  # same size
            item.setPos(self.gui.image_item.mapToScene(point))
            self.gui.image_scene.addItem(item)
            item.setBrush(OUTLINE_COLOR if kind != "turn" else QtGui.QColor("white"))
            item.setPen(QtGui.QPen(QtGui.QColor("white") if kind != "turn" else OUTLINE_COLOR, 1.5))
            item.setZValue(Z_OUTLINE + 2)
            item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
            item.setToolTip("Drag to turn the hatch mask (Shift: 15 degree steps)" if kind == "turn" else "")
            self._handles.append((item, kind, data))

    def _image_point(self, event):
        return self.gui.image_item.mapFromScene(self.gui.image_canvas.mapToScene(event.position().toPoint()))

    def _handle_at(self, event):
        """The handle under the mouse (kind, data) or None (8 screen pixels around a handle)."""
        best = None
        for item, kind, data in self._handles:
            view = self.gui.image_canvas.mapFromScene(item.scenePos())
            d = math.hypot(event.position().x() - view.x(), event.position().y() - view.y())
            if d <= 8 and (best is None or d < best[0]):
                best = (d, kind, data)
        return None if best is None else best[1:]

    def mask_at(self, point):
        """Row of the (last drawn) hatch mask under the image point, None if there is none."""
        for row in range(len(self.masks()) - 1, -1, -1):
            if mask_path(self.masks()[row]).contains(point):
                return row
        return None

    def _select_row(self, row):
        widget = self.gui.cluster_mask_list_widget
        if self.selected_rows() != [row]:
            widget.clearSelection()
            widget.setCurrentRow(row)

    def _edit_event(self, event):
        """Select / move / resize / turn with the mouse while the section is open and no other tool is on."""
        Type = QtCore.QEvent.Type
        kind = event.type()
        if self._drag is not None:
            if kind == Type.MouseMove:
                self._drag_to(event)
                return True
            if kind == Type.MouseButtonRelease and event.button() == QtCore.Qt.MouseButton.LeftButton:
                self._drag_to(event)
                self._finish_drag()
                return True
            return True
        if kind != Type.MouseButtonPress or event.button() != QtCore.Qt.MouseButton.LeftButton:
            return None
        if not self.section_visible() or self.data_handler.image_matrix is None or self.other_tool_active():
            return None
        handle = self._handle_at(event)
        point = self._image_point(event)
        if handle is None:
            row = self.mask_at(point)
            if row is None:
                return None
            self._select_row(row)
            handle = ("move", None)
        row = self.selected_row()
        if row is None:
            return None
        mask = dict(self.masks()[row])
        self._drag = {"kind": handle[0], "data": handle[1], "row": row, "start": mask, "point": point,
                      "before": [dict(m) for m in self.masks()]}
        if handle[0] == "turn":
            center = self._center(mask)
            self._drag["angle"] = math.degrees(math.atan2(point.y() - center.y(), point.x() - center.x()))
        return True

    def _center(self, mask):
        if mask["shape"] == "polygon":
            cx, cy = hatch_masks.polygon_center(mask)
            return QtCore.QPointF(cx + 0.5, cy + 0.5)
        cx, cy = hatch_masks.box(mask)[:2]
        return QtCore.QPointF(cx, cy)

    def _drag_to(self, event):
        drag = self._drag
        start, point = drag["start"], self._image_point(event)
        kind = drag["kind"]
        if kind == "move":
            new = hatch_masks.moved(start, int(round(point.x() - drag["point"].x())),
                                    int(round(point.y() - drag["point"].y())))
        elif kind == "turn":
            center = self._center(start)
            angle = math.degrees(math.atan2(point.y() - center.y(), point.x() - center.x()))
            shift = bool(event.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier)
            if start["shape"] == "polygon":  # turned by the mouse's turn since the press
                delta = angle - drag["angle"]
                new = hatch_masks.turned(start, round(delta / 15) * 15 if shift else delta)
            else:  # the handle points from the middle to the mouse (it sits on top: + 90)
                rotation = angle + 90
                if shift:
                    rotation = round(rotation / 15) * 15
                new = hatch_masks.make(start["color"], start["shape"], start["points"], start.get("name"), rotation)
        elif kind == "vertex":
            points = list(start["points"])
            points[drag["data"]] = (int(math.floor(point.x())), int(math.floor(point.y())))
            new = hatch_masks.make(start["color"], "polygon", points, start.get("name"))
        else:  # resize: the opposite handle stays, in the mask's own (turned) axes
            sx, sy = drag["data"]
            cx, cy, w, h, rotation = hatch_masks.box(start)
            a = math.radians(rotation)
            ca, sa = math.cos(a), math.sin(a)
            dx, dy = point.x() - cx, point.y() - cy
            u, v = dx * ca + dy * sa, -dx * sa + dy * ca
            lo_u, hi_u, lo_v, hi_v = -w / 2, w / 2, -h / 2, h / 2
            if sx:
                lo_u, hi_u = sorted((-sx * w / 2, u))
            if sy:
                lo_v, hi_v = sorted((-sy * h / 2, v))
            mu, mv = (lo_u + hi_u) / 2, (lo_v + hi_v) / 2
            new = hatch_masks.from_box(start, cx + mu * ca - mv * sa, cy + mu * sa + mv * ca,
                                       max(1.0, hi_u - lo_u), max(1.0, hi_v - lo_v), rotation)
        masks = list(self.masks())
        masks[drag["row"]] = new
        self.document().hatch_masks = masks
        self._draw_outlines()  # (the preview and count follow when the drag ends)

    def _finish_drag(self):
        drag, self._drag = self._drag, None
        document = self.document()
        if document is None:
            return
        after = list(document.hatch_masks)
        if after != drag["before"] and self.undo_manager is not None:
            names = {"move": "Move", "turn": "Turn", "vertex": "Edit", "resize": "Resize"}
            self.undo_manager.push_action(HatchMaskAction(self, document, drag["before"], after,
                                                          f"{names[drag['kind']]} Hatch Mask"))
        self.refresh()
        self._select_row(drag["row"])

    def _cancel_drawing(self):
        self._start, self._polygon, self._cursor = None, [], None
        if self._preview is not None:
            self._clear_items([self._preview])
            self._preview = None

    def _pixel(self, event):
        pos = self.gui.image_item.mapFromScene(self.gui.image_canvas.mapToScene(event.position().toPoint()))
        return int(np.floor(pos.x())), int(np.floor(pos.y()))

    def _show_preview(self, path):
        if self._preview is None:
            self._preview = QtWidgets.QGraphicsPathItem(self.gui.image_item)
            pen = QtGui.QPen(OUTLINE_COLOR, 2, QtCore.Qt.PenStyle.DashLine)
            pen.setCosmetic(True)
            self._preview.setPen(pen)
            self._preview.setZValue(Z_OUTLINE + 1)
            self._preview.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        self._preview.setPath(path)

    def _canvas_filter(self, event):
        try:
            return self.on_canvas_event(event)
        except RuntimeError:  # the window was closed
            return None

    def on_canvas_event(self, event):
        if not self.draw_shape:
            return self._edit_event(event)
        if self.data_handler.image_matrix is None:
            return None
        Type = QtCore.QEvent.Type
        kind = event.type()
        if kind not in (Type.MouseButtonPress, Type.MouseMove, Type.MouseButtonRelease, Type.MouseButtonDblClick):
            return None
        if self.draw_shape == "polygon":
            return self._polygon_event(event, kind)
        left = QtCore.Qt.MouseButton.LeftButton
        if kind == Type.MouseButtonPress and event.button() == left:
            self._start = self._pixel(event)
            self._show_preview(mask_path(hatch_masks.make((0, 0, 0), self.draw_shape, [self._start, self._start])))
            return True
        if self._start is None:
            return None
        if kind == Type.MouseMove:
            mask = hatch_masks.make((0, 0, 0), self.draw_shape, [self._start, self._pixel(event)])
            self._show_preview(mask_path(mask))
            return True
        if kind == Type.MouseButtonRelease and event.button() == left:
            points = [self._start, self._pixel(event)]
            shape = self.draw_shape
            self._cancel_drawing()
            self.add_mask(shape, points)
            self.set_draw_shape(None)  # one mask per click on the tool, as the colour masks
            return True
        return True

    def _polygon_event(self, event, kind):
        Type = QtCore.QEvent.Type
        if kind == Type.MouseMove:
            self._cursor = self._pixel(event)
            if self._polygon:
                self._show_preview(_polyline_path(self._polygon + [self._cursor]))
            return bool(self._polygon) or None
        if kind == Type.MouseButtonRelease:
            return True
        if kind == Type.MouseButtonDblClick or event.button() == QtCore.Qt.MouseButton.RightButton:
            self.finish_polygon()
            return True
        if kind == Type.MouseButtonPress and event.button() == QtCore.Qt.MouseButton.LeftButton:
            point = self._pixel(event)
            if len(self._polygon) >= 3 and self._near_first(event):
                self.finish_polygon()
                return True
            if not self._polygon or self._polygon[-1] != point:
                self._polygon.append(point)
            self._show_preview(_polyline_path(self._polygon))
            return True
        return None

    def _near_first(self, event):
        first = self._polygon[0]
        scene = self.gui.image_item.mapToScene(QtCore.QPointF(first[0] + 0.5, first[1] + 0.5))
        view = self.gui.image_canvas.mapFromScene(scene)
        delta = event.position() - QtCore.QPointF(view)
        return (delta.x() ** 2 + delta.y() ** 2) ** 0.5 <= CLOSE_DISTANCE_PX

    def remove_last_point(self):
        """Backspace while drawing a polygon: its last corner is taken back."""
        if not self._polygon:
            return False
        self._polygon.pop()
        if self._polygon:
            self._show_preview(_polyline_path(self._polygon + ([self._cursor] if self._cursor else [])))
        elif self._preview is not None:
            self._clear_items([self._preview])
            self._preview = None
        return True

    def finish_polygon(self):
        points = list(self._polygon)
        self._cancel_drawing()
        if len(points) >= 3:
            self.add_mask("polygon", points)
        self.set_draw_shape(None)


def mask_path(mask):
    """Outline of a hatch mask in image coordinates (pixel edges; polygon through the pixel centres)."""
    path = QtGui.QPainterPath()
    pts = mask["points"]
    if mask["shape"] == "polygon":
        polygon = QtGui.QPolygonF([QtCore.QPointF(x + 0.5, y + 0.5) for x, y in pts])
        path.addPolygon(polygon)
        path.closeSubpath()
        return path
    (x0, y0), (x1, y1) = pts[0], pts[-1]
    rect = QtCore.QRectF(x0, y0, x1 - x0 + 1, y1 - y0 + 1)
    if mask["shape"] == "ellipse":
        path.addEllipse(rect)
    else:
        path.addRect(rect)
    rotation = mask.get("rotation", 0.0)
    if rotation:
        c = rect.center()
        turn = QtGui.QTransform().translate(c.x(), c.y()).rotate(rotation).translate(-c.x(), -c.y())
        path = turn.map(path)
    return path


def _polyline_path(points):
    path = QtGui.QPainterPath()
    path.addPolygon(QtGui.QPolygonF([QtCore.QPointF(x + 0.5, y + 0.5) for x, y in points]))
    return path
