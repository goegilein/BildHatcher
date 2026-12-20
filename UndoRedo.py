"""
Undo/Redo management system for BildHatcher.
Implements the Command pattern for image matrix operations and overlay manipulations.
"""

from contextlib import contextmanager
import time
import numpy as np
from PyQt6 import QtCore, QtGui, QtWidgets

from core import image_doc


def activate_image(image_controller, image_item):
    """Make image_item the active image again. Returns False if it was removed from the list in the meantime."""
    if image_item is not None and image_controller is not None:
        list_widget = image_controller.images_ListWidget
        if list_widget.row(image_item) < 0:
            return False  # restoring into whatever image is active now would corrupt it
        if list_widget.currentItem() is not image_item:
            list_widget.setCurrentItem(image_item)  # change_image activates its document
    return True


def restore_image(image_controller, data_handler, image_item, matrix, pixel_per_mm=None):
    """Re-activate image_item and put matrix (and pixel size) back into its document.
    Returns False if the image was removed from the list in the meantime (nothing is restored then)."""
    if not activate_image(image_controller, image_item):
        return False
    if pixel_per_mm is not None:
        data_handler.pixel_per_mm = pixel_per_mm
    if isinstance(matrix, image_doc.Runs):
        matrix = matrix.image()
    # no copy (images are never changed in place); a view, so it is another array object than the one before
    data_handler.show_matrix(matrix[:])
    return True


def _flat(actions):
    """The actions and the ones inside them (compound actions)."""
    for action in actions:
        yield action
        for value in vars(action).values():
            if isinstance(value, Action):
                yield from _flat([value])
            elif isinstance(value, list):
                yield from _flat([v for v in value if isinstance(v, Action)])


def _snapshots(actions):
    """The image snapshots of the actions, oldest first: {key: [(action, attribute name, snapshot)]}. An image that
    several steps share (after one step = before the next one) has one key."""
    found = {}
    for action in _flat(actions):
        for name, value in vars(action).items():
            if isinstance(value, np.ndarray):
                key = (value.__array_interface__["data"][0], value.shape)
            elif isinstance(value, image_doc.Runs):
                key = id(value)
            else:
                continue
            found.setdefault(key, []).append((action, name, value))
    return found


def _stack_bytes(actions):
    """Memory held by undo actions."""
    return sum(action.extra_bytes for action in _flat(actions)) + \
        sum(holders[0][2].nbytes for holders in _snapshots(actions).values())


def _compress_oldest(actions, tried):
    """Store the oldest uncompressed image of the actions as runs of one colour if that makes it a lot smaller.
    tried: set of keys that were looked at already (extended). Returns False when nothing is left to try."""
    for key, holders in _snapshots(actions).items():
        image = holders[0][2]
        if key in tried or not isinstance(image, np.ndarray) or image.ndim != 3 or image.shape[2] != 4:
            continue
        tried.add(key)
        runs = image_doc.Runs(image)
        if runs.nbytes < image.nbytes / 4:
            for action, name, _ in holders:
                setattr(action, name, runs)
        return True
    return False


class Action:
    """Base class for all undoable and redoable actions."""

    extra_bytes = 0  # image data an action holds in other ways than as array attributes (see _stack_bytes)

    def __init__(self, description="Action"):
        self.description = description

    def undo(self):
        raise NotImplementedError

    def redo(self):
        raise NotImplementedError


class CompoundAction(Action):
    """Several actions that are one step for the user (e.g. deleting a lifted mask: imprint it, then delete it).
    Undone in reverse order, redone in order."""

    def __init__(self, actions, description="Action"):
        super().__init__(description)
        self.actions = list(actions)

    def undo(self):
        for action in reversed(self.actions):
            action.undo()

    def redo(self):
        for action in self.actions:
            action.redo()


class ImageMatrixAction(Action):
    """
    Action that tracks modifications to the active image matrix and physical resolution.
    Handles rotations, flips, resizing, color adjustments, and cleanup operations.
    """

    def __init__(self, data_handler, gui, image_controller,
                 before_matrix, after_matrix,
                 before_pixel_per_mm, after_pixel_per_mm,
                 image_item=None, description="Image Edit"):
        """The matrices are kept without a copy: images are never changed in place."""
        super().__init__(description)
        self.data_handler = data_handler
        self.gui = gui
        self.image_controller = image_controller
        self.before_matrix = before_matrix
        self.after_matrix = after_matrix
        self.before_pixel_per_mm = before_pixel_per_mm
        self.after_pixel_per_mm = after_pixel_per_mm
        self.image_item = image_item

    def _sync_to_image_item(self, matrix, pixel_per_mm):
        if matrix is None or not restore_image(self.image_controller, self.data_handler, self.image_item, matrix, pixel_per_mm):
            return

        # Update dimension spinboxes and canvas view if available
        if self.image_controller and hasattr(self.image_controller, "update_dimension_fields"):
            try:
                self.image_controller.update_dimension_fields()
            except Exception:
                pass

    def undo(self):
        self._sync_to_image_item(self.before_matrix, self.before_pixel_per_mm)

    def redo(self):
        self._sync_to_image_item(self.after_matrix, self.after_pixel_per_mm)


class ColorOverlayAction(Action):
    """
    Action that tracks drawing or manipulation of color overlay items (brush strokes,
    flood fills, moving mask cutouts, etc.) before they are imprinted.
    """

    def __init__(self, items, scene, active_color_overlays_list,
                 description="Color Step",
                 extra_undo=None, extra_redo=None):
        super().__init__(description)
        self.items = list(items) if isinstance(items, (list, tuple)) else [items]
        self.scene = scene
        self.active_color_overlays_list = active_color_overlays_list
        self.parent_items = [item.parentItem() for item in self.items]
        self.extra_undo = extra_undo
        self.extra_redo = extra_redo

    def undo(self):
        for item in reversed(self.items):
            if item in self.active_color_overlays_list:
                self.active_color_overlays_list.remove(item)
            if item.scene() is not None:
                self.scene.removeItem(item)
        if callable(self.extra_undo):
            self.extra_undo()

    def redo(self):
        for item, parent in zip(self.items, self.parent_items):
            if parent is not None:
                item.setParentItem(parent)
            elif item.scene() is None:
                self.scene.addItem(item)
            if item not in self.active_color_overlays_list:
                self.active_color_overlays_list.append(item)
        if callable(self.extra_redo):
            self.extra_redo()


class EraseOverlaysAction(Action):
    """Pixels of pending colour overlays were erased; overlays without any pixel left are taken out of the list."""

    def __init__(self, scene, overlays, removed, description="Erase Overlays"):
        """overlays: the list of pending overlays; removed: [(overlay, what its clear_pixels returned)]."""
        super().__init__(description)
        self.scene, self.overlays, self.removed = scene, overlays, removed
        self.emptied = []  # [(index, overlay, parent)], the last one first
        self.take_out_empty()

    def take_out_empty(self):
        changed = {overlay for overlay, _ in self.removed}
        self.emptied = []
        for index in range(len(self.overlays) - 1, -1, -1):
            overlay = self.overlays[index]
            if overlay in changed and overlay.is_empty():
                self.emptied.append((index, overlay, overlay.parentItem()))
                self.overlays.pop(index)
                self.scene.removeItem(overlay)

    def undo(self):
        for index, overlay, parent in reversed(self.emptied):
            overlay.setParentItem(parent)
            if index < len(self.overlays):
                overlay.stackBefore(self.overlays[index])  # back to its place between the others
            self.overlays.insert(index, overlay)
        for overlay, pixels in self.removed:
            overlay.put_back(pixels)

    def redo(self):
        for overlay, pixels in self.removed:
            overlay.remove_again(pixels)
        self.take_out_empty()


class ImagePatchAction(Action):
    """A change of some parts of the image. Holds only these parts - on large images a small part of what two copies
    of the image take."""

    def __init__(self, data_handler, image_controller, image_shape, patches, image_item=None, description="Image Edit"):
        """patches: [(x, y, RGBA block before, after)]. image_shape: (H, W) of the image they belong to."""
        super().__init__(description)
        self.data_handler = data_handler
        self.image_controller = image_controller
        self.image_shape = tuple(image_shape[:2])
        self.patches = patches
        self.extra_bytes = sum(before.nbytes + after.nbytes for _, _, before, after in patches)
        self.image_item = image_item

    def _put(self, which):
        """Put the blocks before (2) / after (3) the change into the image."""
        if activate_image(self.image_controller, self.image_item) and self.data_handler.image_matrix is not None \
                and self.data_handler.image_matrix.shape[:2] == self.image_shape:
            self.data_handler.patch_image([(patch[0], patch[1], patch[which]) for patch in self.patches])

    def undo(self):
        self._put(2)

    def redo(self):
        self._put(3)


class ImprintColorOverlaysAction(ImagePatchAction):
    """
    Action that tracks imprinting color overlay items into the background pixel matrix.
    Undo restores the previous image matrix and resurrects the overlays on the scene.
    """

    def __init__(self, data_handler, gui, image_controller,
                 image_shape, patches, imprinted_items,
                 scene, active_color_overlays_list,
                 image_item=None, description="Imprint Color Overlays", parent_items=None):
        """image_shape, patches: see ImagePatchAction.
        parent_items: the parents of the overlays before they were imprinted. Pass them when the items were
        taken out of the scene already: QGraphicsScene.removeItem drops the parent, and an overlay put back
        without it lands in the scene unscaled (it showed up hugely enlarged after undoing an imprint)."""
        super().__init__(data_handler, image_controller, image_shape, patches, image_item, description)
        self.imprinted_items = list(imprinted_items)
        self.parent_items = list(parent_items) if parent_items is not None else \
            [item.parentItem() for item in self.imprinted_items]
        self.scene = scene
        self.active_color_overlays_list = active_color_overlays_list

    def undo(self):
        # 1. Restore the previous pixels
        self._put(2)
        # 2. Re-add the overlay items to scene and active list
        for item, parent in zip(self.imprinted_items, self.parent_items):
            if parent is not None:
                item.setParentItem(parent)
            elif item.scene() is None:
                self.scene.addItem(item)
            if item not in self.active_color_overlays_list:
                self.active_color_overlays_list.append(item)

    def redo(self):
        # 1. Remove overlay items from scene and list
        for item in self.imprinted_items:
            if item in self.active_color_overlays_list:
                self.active_color_overlays_list.remove(item)
            if item.scene() is not None:
                self.scene.removeItem(item)
        # 2. Re-apply the imprinted pixels
        self._put(3)


class TGAddOverlayAction(Action):
    """Action for adding a Text or Geometry overlay."""

    def __init__(self, overlay_manager, overlay_store, item, description="Add Overlay"):
        super().__init__(description)
        self.overlay_manager = overlay_manager
        self.overlay_store = overlay_store
        self.item = item

    def undo(self):
        self.overlay_store.remove_item(self.item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()

    def redo(self):
        self.overlay_store.add_item(self.item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()


class TGDeleteOverlayAction(Action):
    """Action for deleting one or multiple Text / Geometry overlays."""

    def __init__(self, overlay_manager, overlay_store, items, description="Delete Overlay"):
        super().__init__(description)
        self.overlay_manager = overlay_manager
        self.overlay_store = overlay_store
        self.items = list(items)

    def undo(self):
        for item in self.items:
            self.overlay_store.add_item(item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()

    def redo(self):
        for item in self.items:
            self.overlay_store.remove_item(item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()


class TGAddOverlaysAction(TGDeleteOverlayAction):
    """Adding several Text / Geometry / Cut overlays in one step (paste): the reverse of deleting them."""

    def __init__(self, overlay_manager, overlay_store, items, description="Paste Overlay"):
        super().__init__(overlay_manager, overlay_store, items, description)

    def undo(self):
        super().redo()

    def redo(self):
        super().undo()


class TGTransformOverlayAction(Action):
    """Action for moving, resizing, or altering properties of an overlay."""

    def __init__(self, overlay_manager, item, before_state, after_state, description="Modify Overlay"):
        super().__init__(description)
        self.overlay_manager = overlay_manager
        self.item = item
        self.before_state = before_state
        self.after_state = after_state

    def _apply_state(self, state):
        self.overlay_manager._apply_item_state(self.item, state)
        self.overlay_manager._update_ui_from_selected()
        if hasattr(self.item, "update"):
            self.item.update()

    def undo(self):
        self._apply_state(self.before_state)

    def redo(self):
        self._apply_state(self.after_state)


class TGImprintOverlaysAction(ImagePatchAction):
    """Action for imprinting selected Text / Geometry overlays."""

    def __init__(self, data_handler, image_controller,
                 overlay_manager, overlay_store,
                 image_shape, patches, imprinted_items,
                 image_item=None, description="Imprint Text & Geometries"):
        super().__init__(data_handler, image_controller, image_shape, patches, image_item, description)
        self.overlay_manager = overlay_manager
        self.overlay_store = overlay_store
        self.imprinted_items = list(imprinted_items)

    def undo(self):
        self._put(2)
        for item in self.imprinted_items:
            self.overlay_store.add_item(item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()

    def redo(self):
        for item in self.imprinted_items:
            self.overlay_store.remove_item(item)
        self.overlay_manager._sync_data_handler_lists()
        self.overlay_manager._update_overlay_list()
        self.overlay_manager._update_ui_from_selected()
        self._put(3)


class UndoRedoManager(QtCore.QObject):
    """
    Central manager controlling the Undo and Redo stacks.
    Coordinates between ImageControlling, ImageEditing, and TextandGeometries.
    """

    stack_changed = QtCore.pyqtSignal()

    def __init__(self, gui=None, data_handler=None, max_stack_size=50, max_stack_bytes=512 * 1024**2):
        super().__init__()
        self.gui = gui
        self.data_handler = data_handler
        self.image_controller = None
        self.max_stack_size = max_stack_size
        self.max_stack_bytes = max_stack_bytes  # P6.9: image snapshots dominate; keep the newest within this budget

        self.undo_stack = []
        self.redo_stack = []
        self.is_undoing_or_redoing = False
        self._group = None        # actions collected by group(): one undo step
        self._group_depth = 0

        self.menu_undo = None
        self.menu_redo = None
        self.action_undo = None
        self.action_redo = None

    def set_image_controller(self, image_controller):
        self.image_controller = image_controller

    @contextmanager
    def group(self, description):
        """Everything pushed inside becomes one undo step (nested groups join the outer one)."""
        if self._group_depth == 0:
            self._group = []
        self._group_depth += 1
        try:
            yield
        finally:
            self._group_depth -= 1
            if self._group_depth == 0:
                actions, self._group = self._group, None
                if len(actions) == 1:
                    self.push_action(actions[0])
                elif actions:
                    self.push_action(CompoundAction(actions, description))

    def push_action(self, action: Action):
        """Push a newly executed action onto the undo stack and clear the redo stack."""
        if self.is_undoing_or_redoing:
            return
        if self._group is not None:
            self._group.append(action)
            return

        self.undo_stack.append(action)
        tried = set()
        while _stack_bytes(self.undo_stack) > self.max_stack_bytes and _compress_oldest(self.undo_stack, tried):
            pass
        while len(self.undo_stack) > 1 and (len(self.undo_stack) > self.max_stack_size
                                             or _stack_bytes(self.undo_stack) > self.max_stack_bytes):
            self.undo_stack.pop(0)

        self.redo_stack.clear()
        self.update_ui()
        self.stack_changed.emit()

    def undo(self):
        """Revert the most recent action."""
        # Let focused text edit widgets handle their own undo
        focus_widget = QtWidgets.QApplication.focusWidget()
        if isinstance(focus_widget, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            focus_widget.undo()
            return True

        if not self.undo_stack or self.is_undoing_or_redoing:
            return False

        action = self.undo_stack.pop()
        self.is_undoing_or_redoing = True
        try:
            action.undo()
        finally:
            self.is_undoing_or_redoing = False

        self.redo_stack.append(action)
        self._refresh_canvas()
        self.update_ui()
        self.stack_changed.emit()
        return True

    def redo(self):
        """Re-apply the most recently undone action."""
        # Let focused text edit widgets handle their own redo
        focus_widget = QtWidgets.QApplication.focusWidget()
        if isinstance(focus_widget, (QtWidgets.QLineEdit, QtWidgets.QTextEdit, QtWidgets.QPlainTextEdit)):
            focus_widget.redo()
            return True

        if not self.redo_stack or self.is_undoing_or_redoing:
            return False

        action = self.redo_stack.pop()
        self.is_undoing_or_redoing = True
        try:
            action.redo()
        finally:
            self.is_undoing_or_redoing = False

        self.undo_stack.append(action)
        self._refresh_canvas()
        self.update_ui()
        self.stack_changed.emit()
        return True

    def _refresh_canvas(self):
        """Ensure canvas and overlay buttons are refreshed after undo or redo."""
        if self.gui is not None:
            if hasattr(self.gui, "image_canvas") and self.gui.image_canvas is not None:
                self.gui.image_canvas.viewport().update()
            if hasattr(self.gui, "image_scene") and self.gui.image_scene is not None:
                self.gui.image_scene.update()
        if self.data_handler is not None:
            if hasattr(self.data_handler, "update_color_ovleray_imprint_button"):
                try:
                    self.data_handler.update_color_ovleray_imprint_button()
                except Exception:
                    pass
            if hasattr(self.data_handler, "update_tg_ovleray_imprint_button"):
                try:
                    self.data_handler.update_tg_ovleray_imprint_button()
                except Exception:
                    pass

    def clear(self):
        """Clear both undo and redo stacks."""
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.update_ui()
        self.stack_changed.emit()

    @contextmanager
    def record_image_matrix(self, description="Image Edit", target_item=None):
        """
        Convenience context manager that records changes to the active image matrix.
        Usage:
            with undo_manager.record_image_matrix("Rotate 90°"):
                # operations changing data_handler.image_matrix
        """
        if self.is_undoing_or_redoing or self.data_handler is None:
            yield
            return

        before_matrix = self.data_handler.image_matrix  # no copy: images are never changed in place
        before_ppm = self.data_handler.pixel_per_mm
        active_item = target_item
        if active_item is None and self.image_controller is not None:
            active_item = getattr(self.image_controller, "active_image_item", None)

        yield

        after_matrix = self.data_handler.image_matrix
        after_ppm = self.data_handler.pixel_per_mm

        if before_matrix is not None and after_matrix is not None:
            # Check if matrix shape or content changed or pixel_per_mm changed
            changed = False
            if before_matrix.shape != after_matrix.shape or before_ppm != after_ppm:
                changed = True
            elif before_matrix is not after_matrix and \
                    not np.array_equal(image_doc.packed(before_matrix), image_doc.packed(after_matrix)):
                changed = True

            if changed:
                action = ImageMatrixAction(
                    self.data_handler, self.gui, self.image_controller,
                    before_matrix, after_matrix,
                    before_ppm, after_ppm,
                    image_item=active_item,
                    description=description
                )
                self.push_action(action)

    def setup_menubar(self, menubar: QtWidgets.QMenuBar):
        """
        Configure direct QActions on the QMenuBar for Undo and Redo,
        and install application-level shortcuts for Ctrl+Z and Ctrl+Y.
        """
        self.menubar = menubar

        # 1. Create QAction for Undo directly on the menubar
        self.action_undo = QtGui.QAction("Undo", self.menubar)
        self.action_undo.setShortcut(QtGui.QKeySequence("Ctrl+Z"))
        self.action_undo.setShortcutContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
        self.action_undo.triggered.connect(self.undo)
        self.menubar.addAction(self.action_undo)

        # 2. Create QAction for Redo directly on the menubar
        self.action_redo = QtGui.QAction("Redo", self.menubar)
        self.action_redo.setShortcuts([QtGui.QKeySequence("Ctrl+Y"), QtGui.QKeySequence("Ctrl+Shift+Z")])
        self.action_redo.setShortcutContext(QtCore.Qt.ShortcutContext.ApplicationShortcut)
        self.action_redo.triggered.connect(self.redo)
        self.menubar.addAction(self.action_redo)

        # 3. Add actions to the QMainWindow itself so shortcuts trigger reliably anywhere in the window
        if self.gui is not None:
            self.gui.addAction(self.action_undo)
            self.gui.addAction(self.action_redo)

        self.update_ui()

    def setup_menus(self, menu_undo, menu_redo):
        """Backwards compatibility for when QMenus were used."""
        self.menu_undo = menu_undo
        self.menu_redo = menu_redo
        mb = getattr(self.gui, "menubar", None) if self.gui else None
        if mb is None and self.gui and hasattr(self.gui, "menuBar"):
            mb = self.gui.menuBar()
        if mb is not None:
            self.setup_menubar(mb)
        else:
            self.update_ui()

    def update_ui(self):
        """Update enabled states, titles, and action descriptions."""
        can_undo = len(self.undo_stack) > 0
        can_redo = len(self.redo_stack) > 0

        last_undo_desc = self.undo_stack[-1].description if can_undo else ""
        last_redo_desc = self.redo_stack[-1].description if can_redo else ""

        if self.action_undo is not None:
            self.action_undo.setEnabled(can_undo)
            if can_undo and last_undo_desc:
                short_desc = last_undo_desc if len(last_undo_desc) <= 20 else last_undo_desc[:17] + "..."
                self.action_undo.setText(f"Undo ({short_desc})")
                self.action_undo.setToolTip(f"Undo: {last_undo_desc} (Ctrl+Z)")
                self.action_undo.setStatusTip(f"Undo: {last_undo_desc} (Ctrl+Z)")
            else:
                self.action_undo.setText("Undo")
                self.action_undo.setToolTip("Nothing to undo (Ctrl+Z)")
                self.action_undo.setStatusTip("Nothing to undo (Ctrl+Z)")

        if self.action_redo is not None:
            self.action_redo.setEnabled(can_redo)
            if can_redo and last_redo_desc:
                short_desc = last_redo_desc if len(last_redo_desc) <= 20 else last_redo_desc[:17] + "..."
                self.action_redo.setText(f"Redo ({short_desc})")
                self.action_redo.setToolTip(f"Redo: {last_redo_desc} (Ctrl+Y)")
                self.action_redo.setStatusTip(f"Redo: {last_redo_desc} (Ctrl+Y)")
            else:
                self.action_redo.setText("Redo")
                self.action_redo.setToolTip("Nothing to redo (Ctrl+Y)")
                self.action_redo.setStatusTip("Nothing to redo (Ctrl+Y)")

        if self.menu_undo is not None:
            self.menu_undo.setEnabled(can_undo)
            self.menu_undo.setTitle(f"Undo: {last_undo_desc}" if can_undo else "Undo")
        if self.menu_redo is not None:
            self.menu_redo.setEnabled(can_redo)
            self.menu_redo.setTitle(f"Redo: {last_redo_desc}" if can_redo else "Redo")
