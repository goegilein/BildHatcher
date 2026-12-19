"""P9.10 / P9.11: the colour tools from anywhere – hotkeys, active-tool indicator, tool wheel.

Every entry does exactly what its button in the Color section does (the button is clicked), so the panel
section does not have to be visible. Hotkeys are single letters; they are ignored while a text or number
field has the keyboard focus (typing a text overlay must not switch tools).
"""
import math

from PyQt6 import QtCore, QtGui, QtWidgets

import Brush
import icons
import theme

# key, label, icon, object name of the Color-section button
TOOLS = (
    ("D", "Draw", "draw", "toggle_draw_button"),
    ("F", "Fill", "fill", "flood_fill_button"),
    ("R", "Replace", "replace", "replace_color_button"),
    ("P", "Pick from image", "pick", "pick_color_from_image_button"),
    ("C", "More colors", "more-colors", "select_color_color_button"),
    ("T", "Transparent", "transparent", "transparent_color_button"),
    ("E", "Erase", "eraser", "eraser_color_button"),
)
TOOL_ICONS = {"Draw": "draw", "Fill": "fill", "Replace": "replace", "Pick": "pick", "Mask": "mask-rect",
              "": "tool-none"}
_TYPING_WIDGETS = (QtWidgets.QLineEdit, QtWidgets.QAbstractSpinBox, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)


def typing_focus():
    """True while a text / number field has the keyboard focus."""
    widget = QtWidgets.QApplication.focusWidget()
    if isinstance(widget, QtWidgets.QComboBox):
        return widget.isEditable()
    return isinstance(widget, _TYPING_WIDGETS)


class ToolController:
    """Hotkeys for TOOLS and the indicator of the active tool and colour (toolbar)."""

    def __init__(self, gui, colorer):
        self.gui = gui
        self.colorer = colorer
        self.shortcuts = {}
        for key, label, icon_name, button_name in TOOLS:
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(key), gui)
            shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)  # main window only, not in dialogs
            shortcut.activated.connect(lambda name=button_name: self.trigger(name))
            self.shortcuts[key] = shortcut
            button = self.button(button_name)
            base = button.toolTip() or label
            if f"({key})" not in base:
                button.setToolTip(f"{base} ({key})")
        self.indicator = None

    def button(self, name):
        found = getattr(self.gui, name, None) or self.gui.findChild(QtWidgets.QAbstractButton, name)
        if found is None:
            raise LookupError(name)
        return found

    def trigger(self, button_name, from_key=True):
        """Do what the button does (also while its section is hidden)."""
        if from_key and typing_focus():
            return False
        button = self.button(button_name)
        if not button.isEnabled():
            return False
        button.click()
        return True

    # --- toolbar indicator ---
    def add_indicator(self, toolbar, before=None):
        self.indicator = QtWidgets.QLabel(objectName="active_tool_indicator")  # (a tool button gets the toolbar's icon size)
        self.indicator.setContentsMargins(4, 0, 4, 0)
        if before is not None:
            toolbar.insertWidget(before, self.indicator)
        else:
            toolbar.addWidget(self.indicator)
        self.colorer.state_callbacks.append(self.update_indicator)
        theme.on_change(self.update_indicator)  # P11.3: bright / dark
        self.update_indicator()
        return self.indicator

    def update_indicator(self):
        if self.indicator is None:
            return
        tool = self.colorer.active_tool
        rgba = self.colorer.active_color
        size = 24
        ratio = self.indicator.devicePixelRatioF()
        pixmap = QtGui.QPixmap(int(size * 2 * ratio), int(size * ratio))
        pixmap.setDevicePixelRatio(ratio)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pixmap)
        painter.setRenderHint(QtGui.QPainter.RenderHint.SmoothPixmapTransform)
        painter.drawPixmap(QtCore.QRect(0, 0, size, size), icons.icon(TOOL_ICONS.get(tool, "tool-none")).pixmap(48, 48))
        swatch = QtCore.QRect(size + 4, 4, size - 8, size - 8)
        if self.colorer.eraser_on:
            painter.drawPixmap(swatch, icons.icon("eraser").pixmap(48, 48))
        elif rgba[3] == 0:  # transparent: checkerboard
            painter.fillRect(swatch, QtGui.QColor("white"))
            half = swatch.width() // 2
            painter.fillRect(swatch.x(), swatch.y(), half, half, QtGui.QColor("#BBBBBB"))
            painter.fillRect(swatch.x() + half, swatch.y() + half, swatch.width() - half, swatch.height() - half,
                             QtGui.QColor("#BBBBBB"))
        else:
            painter.fillRect(swatch, QtGui.QColor(*rgba[:3]))
        if not self.colorer.eraser_on:
            painter.setPen(theme.color("muted"))
            painter.drawRect(swatch)
        painter.end()
        self.indicator.setPixmap(pixmap)
        keys = ", ".join(f"{key} {label.lower()}" for key, label, *_ in TOOLS)
        colour = "eraser" if self.colorer.eraser_on else "transparent" if rgba[3] == 0 else f"R{rgba[0]} G{rgba[1]} B{rgba[2]}"
        self.indicator.setToolTip(f"Active tool: {tool or 'none'} · color: {colour}\nHotkeys: {keys}")


# P11: canvas cursors – (cursor picture in GUI_Files/icons, hot spot = the pixel the tip points at)
CURSORS = {"Draw": ("cursor-draw", (1, 30)), "Fill": ("cursor-fill", (5, 26)),
           "Replace": ("cursor-replace", (1, 1)), "Pick": ("cursor-pick", (1, 30))}
CURSOR_SIZE = 32
ERASER_CURSOR = ("cursor-erase", (1, 24))  # instead of the pencil while the eraser is on
ERASER_PAINT = "F48FB1"  # paint colour of the fill / replace cursor while the eraser is on
TRANSPARENT_PAINT = "E0E0E0"  # paint colour shown for the transparent "colour"


def pen_footprint(x, y, width):
    """Bounding box (left, top, size) of the round pen tip (Brush.disc) on image pixel (x, y)."""
    width = max(int(width), 1)
    offset = Brush.offset(width)
    return x - offset, y - offset, width


def make_cursor(name, hot, paint_hex="000000", ratio=1.0):
    """QCursor from GUI_Files/icons/<name>.svg (currentColor = paint), with a white halo so it shows on any image."""
    from PyQt6.QtSvg import QSvgRenderer
    source = (icons.ICON_DIR / f"{name}.svg").read_text(encoding="utf-8").replace("currentColor", f"#{paint_hex}")
    renderer = QSvgRenderer(QtCore.QByteArray(source.encode("utf-8")))
    side = int(round(CURSOR_SIZE * ratio))

    def blank():
        pixmap = QtGui.QPixmap(side, side)
        pixmap.fill(QtCore.Qt.GlobalColor.transparent)
        return pixmap
    shape = blank()
    painter = QtGui.QPainter(shape)
    renderer.render(painter, QtCore.QRectF(0, 0, side, side))
    painter.end()
    halo = shape.copy()
    painter = QtGui.QPainter(halo)
    painter.setCompositionMode(QtGui.QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(halo.rect(), QtGui.QColor("white"))
    painter.end()
    result = blank()
    painter = QtGui.QPainter(result)
    step = max(1, int(round(ratio)))
    for dx in (-step, 0, step):
        for dy in (-step, 0, step):
            if dx or dy:
                painter.drawPixmap(dx, dy, halo)
    painter.drawPixmap(0, 0, shape)
    painter.end()
    result.setDevicePixelRatio(ratio)
    return QtGui.QCursor(result, hot[0], hot[1])


class CanvasCursors:
    """P11: the mouse over the image shows the active colour tool (draw / fill / replace / pick) with its tip
    exactly on the pixel that gets used; drawing also shows the outline of the pixels the pen will cover
    (an outline in image pixels, so it scales with the zoom)."""

    def __init__(self, gui, colorer, event_handler):
        self.gui = gui
        self.colorer = colorer
        self.viewport = gui.image_canvas.viewport()
        self.tool = None
        self.footprint = None   # (outer white, inner dark) outline items, children of the image item
        self.last_pos = None
        colorer.state_callbacks.append(self.update)
        gui.pen_width_spinbox.valueChanged.connect(lambda *_: self.move_footprint(self.last_pos))
        event_handler.add_canvas_event_filter(self.on_canvas_event)
        self.update()

    # --- cursor ---
    def paint_hex(self):
        if self.colorer.eraser_on:
            return ERASER_PAINT
        rgba = self.colorer.active_color
        return TRANSPARENT_PAINT if rgba[3] == 0 else "{:02X}{:02X}{:02X}".format(*rgba[:3])

    def update(self):
        tool = "Pick" if self.colorer.limit_color_choose_on else self.colorer.active_tool
        if tool in CURSORS:
            name, hot = ERASER_CURSOR if tool == "Draw" and self.colorer.eraser_on else CURSORS[tool]
            self.viewport.setCursor(make_cursor(name, hot, self.paint_hex(), self.viewport.devicePixelRatioF()))
        elif self.tool in CURSORS:  # tool switched off: back to the arrow (masks set their own cursor)
            if tool == "":
                self.viewport.setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        self.tool = tool
        self.move_footprint(self.last_pos)

    # --- pen outline ---
    def _footprint_items(self):
        alive = self.footprint is not None
        if alive:
            try:
                alive = self.footprint[0].scene() is not None and self.footprint[0].parentItem() is self.gui.image_item
            except RuntimeError:  # deleted with the scene
                alive = False
        if not alive:
            items = []
            for color, width in (("white", 3), ("#263238", 1)):
                item = QtWidgets.QGraphicsPathItem(self.gui.image_item)
                pen = QtGui.QPen(QtGui.QColor(color), width)
                pen.setCosmetic(True)  # always thin on screen; the outlined square itself is in image pixels
                pen.setJoinStyle(QtCore.Qt.PenJoinStyle.MiterJoin)
                item.setPen(pen)
                item.setZValue(1000)
                item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
                items.append(item)
            self.footprint = tuple(items)
        return self.footprint

    def move_footprint(self, viewport_pos):
        """Outline the pixels the pen covers under `viewport_pos` (None: hide)."""
        show = viewport_pos is not None and self.tool == "Draw" and self.gui.image_item.pixmap() is not None \
            and not self.gui.image_item.pixmap().isNull()
        if not show:
            if self.footprint is not None:
                try:
                    for item in self.footprint:
                        item.hide()
                except RuntimeError:
                    self.footprint = None
            return
        scene_pos = self.gui.image_canvas.mapToScene(viewport_pos)
        pos = self.gui.image_item.mapFromScene(scene_pos)
        path = Brush.footprint_outline(math.floor(pos.x()), math.floor(pos.y()), self.gui.pen_width_spinbox.value())
        for item in self._footprint_items():
            item.setPath(path)
            item.show()

    def on_canvas_event(self, event):
        kind = event.type()
        if kind in (QtCore.QEvent.Type.MouseMove, QtCore.QEvent.Type.MouseButtonPress):
            self.last_pos = event.position().toPoint()
            self.move_footprint(self.last_pos)
        elif kind == QtCore.QEvent.Type.Leave:
            self.last_pos = None
            self.move_footprint(None)
        return False


class ToolWheel(QtWidgets.QWidget):
    """P9.11: radial menu of TOOLS over the canvas.

    Hold the right mouse button over the image: the wheel opens around the pointer, moving highlights a tool,
    releasing selects it (releasing in the centre cancels). A short right click opens it to stay: then move
    and click to select, click in the centre / press Esc to close.
    """

    RADIUS = 104
    INNER = 30
    CLICK_MS = 350

    def __init__(self, controller, viewport, event_handler):
        super().__init__(viewport)
        self.controller = controller
        self.viewport = viewport
        self.setObjectName("tool_wheel")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # the viewport keeps the mouse
        size = 2 * self.RADIUS + 8
        self.resize(size, size)
        self.hide()
        self.highlight = None
        self.sticky = False  # opened by a short click
        self.opened = QtCore.QElapsedTimer()
        event_handler.add_canvas_event_filter(self.on_canvas_event)

    # --- geometry ---
    @property
    def centre(self):
        return QtCore.QPointF(self.width() / 2, self.height() / 2)

    def sector_at(self, pos_in_viewport):
        """Index of the tool under a viewport position, None in the centre or outside."""
        vec = QtCore.QPointF(pos_in_viewport) - QtCore.QPointF(self.pos()) - self.centre
        dist = (vec.x() ** 2 + vec.y() ** 2) ** 0.5
        if dist < self.INNER or dist > self.RADIUS + 40:
            return None
        angle = (math.degrees(math.atan2(vec.y(), vec.x())) + 90) % 360  # 0 = up, clockwise
        step = 360 / len(TOOLS)
        return int(((angle + step / 2) % 360) // step)

    def open_at(self, pos):
        half = self.width() // 2
        x = min(max(int(pos.x()) - half, 0), max(self.viewport.width() - self.width(), 0))
        y = min(max(int(pos.y()) - half, 0), max(self.viewport.height() - self.height(), 0))
        self.move(x, y)
        self.highlight = None
        self.sticky = False
        self.opened.start()
        self.show()
        self.raise_()

    def close_wheel(self, select):
        index = self.highlight if select else None
        self.hide()
        self.highlight = None
        self.sticky = False
        if index is not None:
            self.controller.trigger(TOOLS[index][3], from_key=False)
        return index

    # --- events (from the canvas viewport) ---
    def on_canvas_event(self, event):
        kind = event.type()
        Type, Button = QtCore.QEvent.Type, QtCore.Qt.MouseButton
        if kind == Type.ContextMenu:
            return True
        if not self.isVisible():
            if kind == Type.MouseButtonPress and event.button() == Button.RightButton:
                self.open_at(event.position())
                return True
            return False
        if kind == Type.MouseMove:
            index = self.sector_at(event.position())
            if index != self.highlight:
                self.highlight = index
                self.update()
            return True
        if kind == Type.MouseButtonRelease and event.button() == Button.RightButton and not self.sticky:
            self.highlight = self.sector_at(event.position())
            if self.highlight is None and self.opened.elapsed() < self.CLICK_MS:
                self.sticky = True  # short click: keep it open
                return True
            self.close_wheel(select=True)
            return True
        if kind == Type.MouseButtonPress and self.sticky:
            self.highlight = self.sector_at(event.position())
            self.close_wheel(select=True)
            return True
        if kind == Type.KeyPress and event.key() == QtCore.Qt.Key.Key_Escape:
            self.close_wheel(select=False)
            return True
        return kind in (Type.MouseButtonRelease, Type.MouseButtonDblClick)

    # --- painting ---
    def paintEvent(self, event):
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        gold = theme.color("accent")  # Atelier look (dark or bright): surface, gold accents
        c = self.centre
        outer = QtCore.QRectF(c.x() - self.RADIUS, c.y() - self.RADIUS, 2 * self.RADIUS, 2 * self.RADIUS)
        painter.setPen(QtGui.QPen(theme.color("accentLine"), 1.5))
        surface = theme.color("surface")
        surface.setAlpha(240)
        painter.setBrush(surface)
        painter.drawEllipse(outer)
        step = 360 / len(TOOLS)
        if self.highlight is not None:  # highlighted sector (Qt angles: 0 = 3 o'clock, counter-clockwise)
            start = 90 - (self.highlight * step) - step / 2
            path = QtGui.QPainterPath(c)
            path.arcTo(outer, start, step)
            path.closeSubpath()
            painter.setPen(QtGui.QPen(gold, 1.5))
            painter.setBrush(theme.color("accentPress"))
            painter.drawPath(path)
        painter.setPen(QtGui.QPen(theme.color("hairline"), 1))
        for i in range(len(TOOLS)):  # sector borders
            a = math.radians(i * step - step / 2 - 90)
            painter.drawLine(QtCore.QPointF(c.x() + self.INNER * math.cos(a), c.y() + self.INNER * math.sin(a)),
                             QtCore.QPointF(c.x() + self.RADIUS * math.cos(a), c.y() + self.RADIUS * math.sin(a)))
        font = painter.font()
        font.setPointSizeF(max(font.pointSizeF() * 0.8, 7))
        painter.setFont(font)
        for i, (key, label, icon_name, _) in enumerate(TOOLS):
            a = math.radians(i * step - 90)
            r = (self.RADIUS + self.INNER) / 2 + 4
            p = QtCore.QPointF(c.x() + r * math.cos(a), c.y() + r * math.sin(a))
            on = i == self.highlight
            pix = icons.icon(icon_name).pixmap(48, 48)
            painter.drawPixmap(QtCore.QRectF(p.x() - 12, p.y() - 18, 24, 24), pix, QtCore.QRectF(pix.rect()))
            painter.setPen(theme.color("accentText") if on else theme.color("text"))
            text = f"{label.split()[0]} ({key})"
            # long names at the sides move inwards, so that they stay inside the circle
            room = max(math.sqrt(self.RADIUS ** 2 - (abs(p.y() + 14 - c.y()) + 8) ** 2)
                       - painter.fontMetrics().horizontalAdvance(text) / 2 - 4, 0)
            x = c.x() + min(max(p.x() - c.x(), -room), room)
            painter.drawText(QtCore.QRectF(x - 45, p.y() + 6, 90, 16), QtCore.Qt.AlignmentFlag.AlignCenter, text)
        inner = QtCore.QRectF(c.x() - self.INNER, c.y() - self.INNER, 2 * self.INNER, 2 * self.INNER)
        painter.setPen(QtGui.QPen(theme.color("accentLine"), 1.5))
        painter.setBrush(theme.color("bg"))
        painter.drawEllipse(inner)
        x = icons.icon("close").pixmap(48, 48)
        painter.drawPixmap(QtCore.QRectF(c.x() - 10, c.y() - 10, 20, 20), x, QtCore.QRectF(x.rect()))
        painter.end()


class DeleteHotkey:
    """Del deletes the selected overlays: text / geometry and cutting overlays selected on the canvas, else the
    selected mask. Typing in a field keeps Del for the text; the mask list with the focus means the mask."""

    def __init__(self, gui, c):
        self.gui, self.c = gui, c
        self.shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_Delete), gui)
        self.shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)  # main window only, not in dialogs
        self.shortcut.activated.connect(self.delete)
        for button in (gui.delete_mask_button, gui.delete_tg_overlay_button, gui.cut_delete_button):
            if "(Del)" not in button.toolTip():
                button.setToolTip(f"{button.toolTip()} (Del)".strip())

    def delete(self):
        """Returns what was deleted: "overlays", "mask" or None."""
        if typing_focus():
            return None
        c = self.c
        mask_list = self.gui.masks_list_widget
        if QtWidgets.QApplication.focusWidget() is self.gui.cluster_mask_list_widget:  # hatch masks (Clustering)
            if c.clustering.selected_rows():
                c.clustering.delete_selected()
                return "hatch masks"
            return None
        if QtWidgets.QApplication.focusWidget() is not mask_list:
            selected = self.gui.image_scene.selectedItems()
            text_and_shapes = [i for i in selected if i in c.overlay_store.all_items()]
            cuts = [i for i in selected if i in c.cutting.store.items]
            if text_and_shapes or cuts:
                if text_and_shapes:
                    c.overlay_manager.delete_active_overlay()
                if cuts:
                    c.cutting.delete_selected()
                return "overlays"
        if mask_list.selectedItems() and self.c.data_handler.active_mask_index >= 0:
            c.image_colorer.delete_selected_mask()
            return "mask"
        return None


class CopyPasteHotkeys:
    """Ctrl+C copies the selected overlays, Ctrl+V puts a copy of them into their list, selected and slightly
    moved (every further paste of the same copy a step further). For every selectable overlay: text / geometry,
    cutting overlays, colour masks (a lifted mask with its floating pixels) and hatch masks (Clustering).

    What is copied follows Del: a focused mask list means its masks; else the overlays selected on the canvas;
    else the selected hatch masks (Clustering shown) or the selected colour mask. The copy is taken when copying:
    later changes of the original do not change it. Typing in a field keeps Ctrl+C / Ctrl+V for the text."""

    STEP_FRACTION = 0.02  # paste offset: 2 % of the smaller image side ...
    MIN_STEP_PX = 2       # ... at least 2 pixels

    def __init__(self, gui, c):
        self.gui, self.c = gui, c
        self.clipboard = None  # (kind, data): kind "overlays" | "mask" | "hatch masks"
        self.pastes = 0        # pastes of the current clipboard: the n-th copy lies n steps away
        self.copy_shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Copy), gui)
        self.paste_shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtGui.QKeySequence.StandardKey.Paste), gui)
        for shortcut, slot in ((self.copy_shortcut, self.copy), (self.paste_shortcut, self.paste)):
            shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)  # main window only, not in dialogs
            shortcut.activated.connect(slot)

    def copy(self):
        """Returns what was copied: "overlays", "mask", "hatch masks" or None (then the clipboard is kept)."""
        if typing_focus():
            return None
        c, gui = self.c, self.gui
        focus = QtWidgets.QApplication.focusWidget()
        found = None
        if focus is gui.cluster_mask_list_widget:
            found = ("hatch masks", c.clustering.copy_selected())
        elif focus is gui.masks_list_widget:
            found = ("mask", c.image_colorer.copy_selected_mask())
        else:
            overlays = {"text": c.overlay_manager.copy_selected(), "cut": c.cutting.copy_selected()}
            if overlays["text"] or overlays["cut"]:
                found = ("overlays", overlays)
            elif c.clustering.section_visible() and c.clustering.selected_rows():
                found = ("hatch masks", c.clustering.copy_selected())
            else:
                found = ("mask", c.image_colorer.copy_selected_mask())
        if not found[1]:
            return None
        self.clipboard, self.pastes = found, 0
        return found[0]

    def step(self):
        image = self.c.data_handler.image_matrix
        side = min(image.shape[:2]) if image is not None else 0
        return max(self.MIN_STEP_PX, int(round(self.STEP_FRACTION * side)))

    def paste(self):
        """Returns what was pasted (the kind) or None."""
        if typing_focus() or self.clipboard is None:
            return None
        kind, data = self.clipboard
        self.pastes += 1
        d = self.step() * self.pastes
        c = self.c
        if kind == "overlays":
            self.gui.image_scene.clearSelection()  # only the new copies are selected
            pasted = c.overlay_manager.paste(data["text"], d, d, clear_selection=False) + \
                c.cutting.paste(data["cut"], d, d, clear_selection=False)
        elif kind == "mask":
            pasted = c.image_colorer.paste_mask(data, d, d)
        else:
            pasted = c.clustering.paste(data, d, d)
        if not pasted:
            self.pastes -= 1
            return None
        return kind


class PolygonBackspace:
    """Backspace while a polygon is drawn (colour mask or hatch mask): its last corner is taken back.
    Typing in a field keeps Backspace for the text."""

    def __init__(self, gui, c):
        self.gui, self.c = gui, c
        self.shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_Backspace), gui)
        self.shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)  # main window only, not in dialogs
        self.shortcut.activated.connect(self.remove_last_point)

    def remove_last_point(self):
        """Returns which polygon lost a corner: "mask", "hatch mask" or None."""
        if typing_focus():
            return None
        colorer = self.c.image_colorer
        if colorer.mask_drawing_on and colorer.mask_shape_mode == "polygon":
            return "mask" if colorer.remove_last_polygon_point() else None
        clustering = getattr(self.c, "clustering", None)
        if clustering is not None and clustering.draw_shape == "polygon":
            return "hatch mask" if clustering.remove_last_point() else None
        return None


class SingleActiveTool:
    """Only one canvas tool at a time. Choosing a tool ends the active one of another kind:
    colour and mask tools (they already exclude each other), add text, add geometry, cutting shapes, hatch masks
    (Clustering), set the hatch centre in the image. Esc ends the active tool (a shape being drawn is dropped)."""

    COLOR_TOOL_BUTTONS = ("toggle_draw_button", "flood_fill_button", "replace_color_button",
                          "pick_color_from_image_button", "rectangle_mask_button", "ellipse_mask_button",
                          "polygon_mask_button", "edit_mask_button")

    def __init__(self, gui, c):
        self.gui, self.c = gui, c
        self._switching = False
        colorer, tg, mover = c.image_colorer, c.overlay_manager, c.image_sizer
        self.groups = {
            "color": ([getattr(gui, name) for name in self.COLOR_TOOL_BUTTONS],
                      lambda: colorer.set_single_toggle_state('')),
            "text": ([gui.add_text_button], lambda: self._uncheck(gui.add_text_button, tg.set_add_text_mode)),
            "geometry": ([gui.add_geometry_button],
                         lambda: self._uncheck(gui.add_geometry_button, tg.set_add_geometry_mode)),
            "center": ([gui.set_image_center_button],
                       lambda: self._uncheck(gui.set_image_center_button, lambda on: mover.toggle_set_image_center())),
            "cutting": (list(gui.cut_shape_buttons.values()), lambda: c.cutting.set_draw_shape(None)),
            "clustering": (list(gui.cluster_shape_buttons.values()), lambda: c.clustering.end_tools()),
        }
        for name, (buttons, _) in self.groups.items():
            if name in ("cutting", "clustering"):
                continue  # (their buttons change with blocked signals: they report themselves)
            for button in buttons:
                button.toggled.connect(lambda on, n=name: on and self.activated(n))
        c.cutting.on_tool_activated = lambda: self.activated("cutting")
        c.clustering.on_tool_activated = lambda: self.activated("clustering")
        c.clustering.other_tool_active = lambda: any(g != "clustering" for g in self.active())
        self.escape_shortcut = QtGui.QShortcut(QtGui.QKeySequence(QtCore.Qt.Key.Key_Escape), gui)
        self.escape_shortcut.setContext(QtCore.Qt.ShortcutContext.WindowShortcut)  # main window only, not dialogs
        self.escape_shortcut.activated.connect(self.escape)

    def escape(self):
        """Esc: the open tool wheel closes; otherwise the active tool ends - a mask, cut or hatch mask being drawn
        is dropped, not finished. Returns the ended tool groups."""
        wheel = getattr(self.c, "tool_wheel", None)
        if wheel is not None and wheel.isVisible():
            wheel.close_wheel(select=False)
            return ["tool wheel"]
        colorer = self.c.image_colorer
        colorer.cancel_mask_drawing()  # before the polygon tool is unchecked (unchecking finishes the polygon)
        ended = self.active()
        if colorer.limit_color_choose_on:  # picking the limit colour of draw / fill
            colorer.end_limit_color_pick()
            ended.append("limit color")
        self._switching = True
        try:
            for name in self.active():
                self.groups[name][1]()
        finally:
            self._switching = False
        self.gui.image_canvas.viewport().setCursor(QtCore.Qt.CursorShape.ArrowCursor)
        return ended

    @staticmethod
    def _uncheck(button, set_mode):
        if button.isChecked():
            button.setChecked(False)
        set_mode(False)

    def activated(self, name):
        """Tool group `name` became active: end every other one."""
        if self._switching:
            return
        self._switching = True
        try:
            for other in self.active():  # only what is active (ending a tool resets the cursor)
                if other != name:
                    self.groups[other][1]()
        finally:
            self._switching = False

    def active(self):
        """The names of the active tool groups (at most one)."""
        colorer, tg, c = self.c.image_colorer, self.c.overlay_manager, self.c
        found = []
        if any(getattr(self.gui, b).isChecked() for b in self.COLOR_TOOL_BUTTONS):
            found.append("color")
        if tg.mode == tg.MODE_ADD_TEXT:
            found.append("text")
        if tg.mode == tg.MODE_ADD_GEOMETRY:
            found.append("geometry")
        if c.image_sizer.setting_image_center:
            found.append("center")
        if c.cutting.draw_shape:
            found.append("cutting")
        if c.clustering.draw_shape or c.clustering.edit_mode:
            found.append("clustering")
        return found
