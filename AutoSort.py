"""Sort section (Image Editing group): Autosort moves the colour clusters of the image together so they need as
little room as possible (core/autosort.py). The result is a new image in the list, the sorted one stays as it is.

The section itself (inputs, tooltips, icon) is in GUI_Files/BildHatcher.ui.
"""
from PyQt6 import QtCore, QtWidgets

from core import autosort, image_doc
from core.image_doc import ImageDocument

TITLE = "Autosort"


class AutoSorter:
    def __init__(self, data_handler, gui, image_controller):
        self.data_handler, self.gui, self.image_controller = data_handler, gui, image_controller
        gui.autosort_button.clicked.connect(lambda: self.autosort())

    def autosort(self):
        """Sort the clusters of the active image. Returns True if there is a sorted image."""
        image, item = self.data_handler.image_matrix, self.image_controller.active_image_item
        if image is None or item is None:
            return self._refuse("Load an image first.")
        colors = len(image_doc.color_counts(image)[0])
        if not colors:
            return self._refuse("The image contains only background pixels.")
        if colors > autosort.MAX_COLORS:
            return self._refuse(f"The image has {colors} colors, at most {autosort.MAX_COLORS} can be sorted.\n\n"
                                "Reduce the colors first (Clean up colors in the Color section).")
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            clusters = autosort.find_clusters(image)
        except autosort.TooSmall as e:
            clusters = e
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if isinstance(clusters, autosort.TooSmall):
            return self._refuse(f"{clusters.count} cluster(s) are smaller than {autosort.MIN_PIXELS} pixels, the "
                                f"smallest one ({clusters.size} px) is at x = {clusters.x}, y = {clusters.y}.\n\n"
                                "Remove them first (Clean up colors in the Color section, or erase them).")

        ppm = self.data_handler.pixel_per_mm
        max_height = self.gui.sort_max_height_spinbox.value()
        height = int(max_height * ppm + 1e-6)  # the usable height, whatever the height of the image is
        try:
            autosort.check_height(clusters, height)
        except autosort.TooHigh as e:
            step = 10 ** self.gui.sort_max_height_spinbox.decimals()
            needed = -(-e.needed * step // ppm) / step  # rounded up
            return self._refuse(f"At least one cluster does not fit into the total max. height of {max_height:g} mm, "
                                f"however it is turned.\n\nSet at least {needed:g} mm.")

        warnings = []
        if colors > autosort.WARN_COLORS:
            warnings.append(f"The image has {colors} colors (more than {autosort.WARN_COLORS}).")
        small = sum(c.size < autosort.WARN_PIXELS for c in clusters)
        if small:
            warnings.append(f"{small} cluster(s) are smaller than {autosort.WARN_PIXELS} pixels.")
        if warnings and not self._ask("\n".join(warnings) + f"\n\nSort the {len(clusters)} clusters anyway?"):
            return False

        placed = self._arrange(clusters, height, self.gui.sort_spacing_spinbox.value() * ppm)
        if placed is None:
            return False  # cancelled

        source = self.image_controller.get_active_img_obj()
        result = autosort.compose(placed, height, image.shape[:2])
        document = ImageDocument(result, result, source.pixel_per_mm, source.pixel_per_mm_original)
        self.image_controller.add_listbox_item(document, item.text() + "_sorted", set_selected=True)
        return True

    def _arrange(self, clusters, height, spacing):
        dialog = QtWidgets.QProgressDialog("Sorting the clusters...", "Cancel", 0, 100, self.gui)
        dialog.setWindowTitle(TITLE)
        dialog.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        dialog.setMinimumDuration(500)  # most images are done before

        def progress(done, total):
            dialog.setValue(min(99, 100 * done // total))  # (handles the events, so Cancel works)
            return not dialog.wasCanceled()

        try:
            return autosort.arrange(clusters, height, spacing, progress)
        finally:
            dialog.close()
            dialog.deleteLater()

    def _refuse(self, text):
        QtWidgets.QMessageBox.warning(self.gui, TITLE, text)
        return False

    def _ask(self, text):
        buttons = QtWidgets.QMessageBox.StandardButton
        return QtWidgets.QMessageBox.question(self.gui, TITLE, text, buttons.Yes | buttons.No,
                                              buttons.No) == buttons.Yes
