"""Smart Hatching (core.smart_hatch) and the hatch masks of the Clustering section (core.hatch_masks, Clustering)."""
import numpy as np
import pytest
from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtTest import QTest

import MainLayout
from core import hatch_masks, hatching, smart_hatch
from test_characterization import load_image, run_hatching

PATTERNS = ["FixedMeander", "RandomMeander", "CrossedMeander", "Circular", "Spiral", "Radial"]


def _two_spots(h=120, w=200):
    """One colour (red) in two spots at opposite corners, a blue bar in the middle; white = background."""
    img = np.zeros((h, w, 4), np.uint8)
    img[5:35, 5:45] = (220, 30, 30, 255)
    img[h - 35:h - 5, w - 45:w - 5] = (220, 30, 30, 255)
    img[50:70, 60:140] = (30, 30, 220, 255)
    return img


def _segments(polylines):
    """The burnt pieces as a set, independent of their direction and order."""
    out = set()
    for line in polylines:
        for a, b in zip(line[:-1], line[1:]):
            p, q = tuple(np.round(a[:2], 6)), tuple(np.round(b[:2], 6))
            out.add((min(p, q), max(p, q)))
    return out


def _layers(hatch):
    return [layer for cluster in hatch.blocks for layer in cluster.data]


# --- core ---
def test_cluster_map_and_sections():
    labels = np.full((20, 30), -1, np.int32)
    labels[2:8, 2:8] = 0
    labels[12:18, 20:28] = 0
    labels[2:8, 20:28] = 1
    ids = smart_hatch.cluster_map(labels, [0])
    assert ids.max() == 1 and (ids[labels != 0] == -1).all()
    mask = np.zeros(labels.shape, bool)
    mask[:, 24:] = True  # cuts the lower right spot in two
    sections, targets = smart_hatch.split_sections(labels, 0, [mask])
    assert len(targets) == 2 and (sections[labels == 1] == 1).all()  # other colours untouched
    assert smart_hatch.cluster_map(sections, targets).max() == 2


def test_smart_order_keeps_every_line_and_shortens_travel():
    labels = np.full((200, 200), -1, np.int32)
    labels[5:40, 5:40] = 0
    labels[160:195, 160:195] = 0
    center = (99.5, 99.5)
    lines = hatching.meander(labels, 0, center, 10, 45, 4, 1)
    ordered, end = smart_hatch.smart_order([lines], labels, [0], center, 10)
    assert _segments(ordered) == _segments(lines) and len(ordered) == len(lines)
    assert smart_hatch.travel_length(ordered) < 0.5 * smart_hatch.travel_length(lines)
    ids = smart_hatch.cluster_map(labels, [0])
    clusters = [smart_hatch.cluster_of(line, ids, center, 10) for line in ordered]
    assert clusters == sorted(clusters) or clusters == sorted(clusters, reverse=True)  # one cluster, then the other
    assert np.allclose(end, ordered[-1][-1, :2])


def test_smart_order_never_reverses_a_line():
    """The hatch direction is fixed (approach overshoot, no backlash seams): every ordered line is one of the
    pattern's lines in its own direction, whatever order the clusters get."""
    labels = np.full((200, 200), -1)
    labels[5:40, 5:40] = 0
    labels[160:195, 160:195] = 0
    center = (99.5, 99.5)
    lines = hatching.meander(labels, 0, center, 10, 45, 4, 1)
    originals = {tuple(np.round(line[:, :2], 9).ravel()) for line in lines}
    for start in (None, (0.0, 0.0), (9.0, 9.0), (-9.0, 9.0)):
        ordered, _ = smart_hatch.smart_order([lines], labels, [0], center, 10, start)
        assert all(tuple(np.round(line[:, :2], 9).ravel()) in originals for line in ordered)


# --- in the app ---
@pytest.fixture
def spots(app_components):
    load_image(app_components, _two_spots())
    return app_components


def _side_by_side(h=120, w=200):
    """Red in two spots side by side (every horizontal hatch line runs over both), a blue bar below."""
    img = np.zeros((h, w, 4), np.uint8)
    img[40:80, 5:45] = (220, 30, 30, 255)
    img[40:80, w - 45:w - 5] = (220, 30, 30, 255)
    img[95:110, 60:140] = (30, 30, 220, 255)
    return img


@pytest.mark.parametrize("pattern", PATTERNS)
def test_smart_hatching_same_lines_less_travel(app_components, pattern):
    c, gui = app_components, app_components.gui
    load_image(c, _side_by_side())
    plain = run_hatching(c, pattern, angle=0, dist_mode="Fixed", dist_min=500)
    gui.smart_hatching_checkbox.setChecked(True)
    smart = run_hatching(c, pattern, angle=0, dist_mode="Fixed", dist_min=500)
    assert "smart" in smart.type and "smart" not in plain.type
    plain_layers, smart_layers = _layers(plain), _layers(smart)
    colors = lambda layers: list(dict.fromkeys(l.color for l in layers))
    assert colors(smart_layers) == colors(plain_layers)  # colour order as before, one layer per colour
    for color in colors(plain_layers):
        before = [p for l in plain_layers if l.color == color for p in l.polylines]
        after = [p for l in smart_layers if l.color == color for p in l.polylines]
        assert _segments(after) == _segments(before), color  # exactly the same lines
    travel = lambda layers: smart_hatch.travel_length([p for l in layers for p in l.polylines])
    if pattern in ("Radial", "RandomMeander"):  # rays / a random angle may reach one spot at a time already
        assert travel(smart_layers) <= travel(plain_layers) + 1e-6
    else:
        assert travel(smart_layers) < 0.6 * travel(plain_layers), (travel(smart_layers), travel(plain_layers))


def test_plain_hatching_is_unchanged_without_the_tick(spots):
    c = spots
    assert not c.gui.smart_hatching_checkbox.isChecked()  # off by default
    settings = c.image_hatcher.collect_hatch_settings("manual")
    assert settings["smart_hatching"] is False and settings["hatch_masks"] == []


def test_hatch_masks_cut_a_colour_into_clusters(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    red = (220, 30, 30)
    assert m.cluster_ids(red).max() + 1 == 2
    assert m.select_color(red)
    m.add_mask("rectangle", [(0, 0), (24, 60)])  # the left half of the upper left spot
    assert m.cluster_ids(red).max() + 1 == 3
    assert gui.cluster_mask_list_widget.count() == 1
    # hatched: no burnt piece crosses the mask edge (x = 24.5 px), the pieces are grouped by cluster
    gui.smart_hatching_checkbox.setChecked(True)
    hatch = run_hatching(c, "FixedMeander", angle=0, dist_mode="Fixed", dist_min=500)
    [red_layer] = [l for l in _layers(hatch) if l.color == red]
    ppm, cx = c.image_hatcher.pixel_per_mm, c.image_hatcher.center_for_hatch[0]
    edge = (24.5 - cx) / ppm
    for line in red_layer.polylines:
        xs = line[:, 0]
        assert not (xs.min() < edge - 1e-6 and xs.max() > edge + 1e-6)
    ids = hatch_masks.cluster_ids(np.flipud(c.data_handler.image_matrix), red,
                                  hatch_masks.map_points(m.masks(), lambda x, y: (x, 119 - y)))
    order = [smart_hatch.cluster_of(line, ids, c.image_hatcher.center_for_hatch, ppm) for line in red_layer.polylines]
    changes = sum(1 for a, b in zip(order, order[1:]) if a != b)
    assert changes == 2  # three clusters, each once


def test_masks_belong_to_their_image_and_move_with_it(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("rectangle", [(10, 20), (30, 40)], color=(220, 30, 30))
    load_image(c, _two_spots(), name="other")
    assert m.masks() == [] and gui.cluster_mask_list_widget.count() == 0
    gui.images_ListWidget.clearSelection()
    gui.images_ListWidget.item(0).setSelected(True)
    assert len(m.masks()) == 1
    c.image_controller.rot_image_90_clockwise()  # 120 x 200 -> 200 x 120: (x, y) -> (h - 1 - y, x)
    assert m.masks()[0]["points"] == [(79, 10), (99, 30)]
    c.data_handler.undo_manager.undo()  # (the rotation)
    c.image_controller.add_image()  # a copy keeps the masks
    assert len(m.masks()) == 1


def test_add_delete_undo_and_rename(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("ellipse", [(5, 5), (30, 30)], color=(220, 30, 30))
    m.add_mask("polygon", [(0, 0), (40, 0), (20, 30)], color=(220, 30, 30))
    assert len(m.masks()) == 2
    c.data_handler.undo_manager.undo()
    assert len(m.masks()) == 1
    c.data_handler.undo_manager.redo()
    widget = gui.cluster_mask_list_widget
    widget._rename.rename(widget.item(1), "Ring cut")
    assert m.masks()[1]["name"] == "Ring cut" and widget.item(1).text().startswith("Ring cut")
    widget.clearSelection()
    widget.item(0).setSelected(True)
    gui.cluster_delete_button.click()
    assert [mask["name"] for mask in m.masks()] == ["Ring cut"]
    monkey = QtWidgets.QMessageBox.question
    QtWidgets.QMessageBox.question = lambda *a, **k: QtWidgets.QMessageBox.StandardButton.Yes
    try:
        gui.cluster_delete_all_button.click()
    finally:
        QtWidgets.QMessageBox.question = monkey
    assert m.masks() == []


def _show(c):
    gui = c.gui
    gui.resize(1300, 850)
    gui.show()
    c.panel_buttons.select_group("Hatching")
    c.panel_buttons.section_buttons["Clustering"].setChecked(True)
    QtWidgets.QApplication.processEvents()
    gui.image_canvas.resetTransform()
    gui.image_canvas.scale(4, 4)
    gui.image_canvas.centerOn(gui.image_item.mapToScene(QtCore.QPointF(100, 60)))
    QtWidgets.QApplication.processEvents()


def _at(c, x, y):
    gui = c.gui
    return gui.image_canvas.mapFromScene(gui.image_item.mapToScene(QtCore.QPointF(x + 0.5, y + 0.5)))


def test_draw_masks_with_the_mouse(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    _show(c)
    viewport = gui.image_canvas.viewport()
    left, none = QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier
    gui.cluster_shape_buttons["rectangle"].click()
    QTest.mousePress(viewport, left, none, _at(c, 10, 8))
    QTest.mouseMove(viewport, _at(c, 25, 30))
    QTest.mouseRelease(viewport, left, none, _at(c, 25, 30))
    assert m.masks()[-1]["shape"] == "rectangle" and m.masks()[-1]["points"] == [(10, 8), (25, 30)]
    assert m.draw_shape is None and not gui.cluster_shape_buttons["rectangle"].isChecked()
    gui.cluster_shape_buttons["polygon"].click()
    for point in ((100, 20), (140, 20), (120, 50)):
        QTest.mouseClick(viewport, left, none, _at(c, *point))
    QTest.mouseClick(viewport, left, none, _at(c, 100, 20))  # on the first corner: closed
    assert m.masks()[-1]["shape"] == "polygon" and m.masks()[-1]["points"] == [(100, 20), (140, 20), (120, 50)]
    outlines = [i for i in gui.image_scene.items() if isinstance(i, QtWidgets.QGraphicsPathItem)
                and i.zValue() == 15]
    assert len(outlines) == 2  # shown while the section is open
    c.panel_buttons.select_group("Image Editing")
    QtWidgets.QApplication.processEvents()
    assert not [i for i in gui.image_scene.items() if isinstance(i, QtWidgets.QGraphicsPathItem) and i.zValue() == 15]
    gui.hide()


def test_cluster_preview_and_count(spots):
    c, gui = spots, spots.gui
    _show(c)
    m = c.clustering
    m.select_color((220, 30, 30))
    assert gui.cluster_count_label.text() == "2 clusters"
    gui.cluster_preview_button.click()
    previews = [i for i in gui.image_scene.items() if isinstance(i, QtWidgets.QGraphicsPixmapItem) and i.zValue() == 14]
    assert len(previews) == 1
    m.select_color((30, 30, 220))
    assert gui.cluster_count_label.text() == "1 cluster"
    gui.hide()


def test_hint_when_masks_exist_but_smart_hatching_is_off(spots, monkeypatch):
    c, gui = spots, spots.gui
    hatcher = c.image_hatcher
    c.clustering.add_mask("rectangle", [(0, 0), (20, 20)], color=(220, 30, 30))
    shown = []

    def answer(label):
        def exec_(box):
            shown.append(box.text())
            box_button = next(b for b in box.buttons() if b.text() == label) if label else \
                box.button(QtWidgets.QMessageBox.StandardButton.Cancel)
            box_button.click()
            return 0
        return exec_

    started = []
    monkeypatch.setattr("NCDataGeneration.HatchingWorker.start", lambda self: started.append(self.settings))
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer(None))  # cancel: no hatching
    assert hatcher.create_hatching("manual") is None and not started and "Smart Hatching is off" in shown[0]
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer("Hatch without masks"))
    hatcher.create_hatching("manual")
    assert started[-1]["smart_hatching"] is False and started[-1]["hatch_masks"] == []
    assert not gui.smart_hatching_checkbox.isChecked()
    monkeypatch.setattr(QtWidgets.QMessageBox, "exec", answer("Use Smart Hatching"))
    hatcher.create_hatching("manual")
    assert started[-1]["smart_hatching"] is True and len(started[-1]["hatch_masks"]) == 1
    assert gui.smart_hatching_checkbox.isChecked()
    shown.clear()
    hatcher.create_hatching("manual")  # Smart Hatching on: no hint
    assert not shown
    hatcher.progress_dialog.close()


def test_automate_has_its_own_smart_hatching_tick(spots, monkeypatch):
    c, gui = spots, spots.gui
    hatch_box, auto_box = gui.smart_hatching_checkbox, gui.automatic_smart_hatching_checkbox
    assert auto_box is not hatch_box and auto_box.parentWidget() is gui.inside_jcode_settings_frame
    auto_box.setChecked(True)
    assert not hatch_box.isChecked()
    calls = []
    monkeypatch.setattr(c.image_hatcher, "create_hatching", lambda mode, **kw: calls.append(kw) or False)
    monkeypatch.setattr(c.color_profiles, "require", lambda: object())
    c.automated_processor.automatic_gcode_file()
    assert calls[-1]["smart_hatching"] is True
    auto_box.setChecked(False)
    hatch_box.setChecked(True)
    c.automated_processor.automatic_gcode_file()
    assert calls[-1]["smart_hatching"] is False


def test_smart_hatching_ticks_in_the_config(spots, tmp_path):
    c, gui = spots, spots.gui
    settings = c.settings
    import Settings
    gui.smart_hatching_checkbox.setChecked(True)
    saved = settings.collect_settings(Settings.ALL_SETTINGS)
    assert saved["smart_hatching"] is True and saved["automatic_smart_hatching"] is False
    gui.smart_hatching_checkbox.setChecked(False)
    settings.apply_settings({"smart_hatching": True, "automatic_smart_hatching": True})
    assert gui.smart_hatching_checkbox.isChecked() and gui.automatic_smart_hatching_checkbox.isChecked()


def test_clustering_section_and_tools(spots):
    c, gui = spots, spots.gui
    assert ("Clustering", ) == tuple(e[0] for e in MainLayout.GROUPS["Hatching"][1] if e[2] == "clustering_frame")
    labels = [e[0] for e in MainLayout.GROUPS["Hatching"][1]]
    assert labels.index("Clustering") == labels.index("Hatch") + 1
    gui.cut_shape_buttons["line"].click()
    gui.cluster_shape_buttons["ellipse"].click()  # one tool at a time
    assert c.single_tool.active() == ["clustering"] and c.cutting.draw_shape is None
    gui.toggle_draw_button.click()
    assert c.single_tool.active() == ["color"] and c.clustering.draw_shape is None
    for button in list(gui.cluster_shape_buttons.values()) + [gui.cluster_preview_button, gui.cluster_delete_button,
                                                              gui.cluster_delete_all_button]:
        assert not button.icon().isNull() and button.toolTip()


def test_del_deletes_the_selected_hatch_masks(spots):
    c, gui = spots, spots.gui
    c.clustering.add_mask("rectangle", [(0, 0), (20, 20)], color=(220, 30, 30))
    gui.cluster_mask_list_widget.item(0).setSelected(True)
    gui.cluster_mask_list_widget.setFocus()
    gui.show()
    gui.cluster_mask_list_widget.setFocus()
    QtWidgets.QApplication.processEvents()
    if QtWidgets.QApplication.focusWidget() is gui.cluster_mask_list_widget:
        assert c.delete_key.delete() == "hatch masks" and c.clustering.masks() == []
    gui.hide()


# --- editing hatch masks (as the colour masks) ---
def _editing(c, center=(60, 40), zoom=20):
    gui = c.gui
    gui.resize(1300, 850)
    gui.show()
    c.panel_buttons.select_group("Hatching")
    c.panel_buttons.section_buttons["Clustering"].setChecked(True)
    QtWidgets.QApplication.processEvents()
    gui.image_canvas.resetTransform()
    gui.image_canvas.scale(zoom, zoom)
    gui.image_canvas.centerOn(gui.image_item.mapToScene(QtCore.QPointF(*center)))
    QtWidgets.QApplication.processEvents()


def _view(c, point):
    gui = c.gui
    return gui.image_canvas.mapFromScene(gui.image_item.mapToScene(QtCore.QPointF(point[0], point[1])))


def _drag(c, a, b, shift=False):
    """Drag with the mouse from image point a to b (image coordinates, not pixels)."""
    viewport = c.gui.image_canvas.viewport()
    left = QtCore.Qt.MouseButton.LeftButton
    mods = QtCore.Qt.KeyboardModifier.ShiftModifier if shift else QtCore.Qt.KeyboardModifier.NoModifier
    QTest.mousePress(viewport, left, mods, _view(c, a))
    for t in (0.3, 0.7, 1.0):
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        event = QtGui.QMouseEvent(QtCore.QEvent.Type.MouseMove, QtCore.QPointF(_view(c, p)),
                                  QtCore.QPointF(viewport.mapToGlobal(_view(c, p))), QtCore.Qt.MouseButton.NoButton,
                                  left, mods)
        QtWidgets.QApplication.sendEvent(viewport, event)
    QTest.mouseRelease(viewport, left, mods, _view(c, b))


def _handle(c, kind, data=None):
    for item, k, d in c.clustering._handles:
        if k == kind and d == data:
            return c.gui.image_item.mapFromScene(item.pos())  # (handles live in the scene, not in the image)
    raise AssertionError(f"no {kind} handle {data}")


def test_click_selects_and_drag_moves_a_hatch_mask(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("rectangle", [(40, 30), (59, 39)], color=(220, 30, 30))
    m.add_mask("ellipse", [(70, 30), (89, 49)], color=(220, 30, 30))
    _editing(c)
    gui.cluster_mask_list_widget.clearSelection()
    QTest.mouseClick(gui.image_canvas.viewport(), QtCore.Qt.MouseButton.LeftButton,
                     QtCore.Qt.KeyboardModifier.NoModifier, _view(c, (50.5, 35.5)))
    assert m.selected_rows() == [0]
    assert [k for _, k, _ in m._handles] == ["turn"]  # without Edit: only the turn handle (as a lifted mask)
    _drag(c, (50.5, 35.5), (55.5, 32.5))
    assert m.masks()[0]["points"] == [(45, 27), (64, 36)]
    c.data_handler.undo_manager.undo()
    assert m.masks()[0]["points"] == [(40, 30), (59, 39)]
    gui.hide()


def test_edit_resizes_from_the_opposite_handle(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("rectangle", [(40, 30), (59, 39)], color=(220, 30, 30))  # box: middle (50, 35), 20 x 10
    _editing(c)
    gui.cluster_edit_button.click()
    assert m.edit_mode and c.single_tool.active() == ["clustering"]
    assert len([k for _, k, _ in m._handles if k == "resize"]) == 8
    corner = _handle(c, "resize", (1, 1))  # bottom right corner at (60, 40)
    _drag(c, (corner.x(), corner.y()), (corner.x() + 6, corner.y() + 4))
    assert m.masks()[0]["points"] == [(40, 30), (65, 43)]  # the top left corner stays
    edge = _handle(c, "resize", (-1, 0))  # left edge middle
    _drag(c, (edge.x(), edge.y()), (edge.x() - 10, edge.y() + 7))  # only the width changes
    assert m.masks()[0]["points"] == [(30, 30), (65, 43)]
    gui.toggle_draw_button.click()  # another tool ends the edit mode
    assert not m.edit_mode and not gui.cluster_edit_button.isChecked()
    gui.hide()


def test_turn_with_the_handle_and_shift_steps(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("rectangle", [(40, 30), (59, 39)], color=(220, 30, 30))
    _editing(c)
    m._select_row(0)
    turn = _handle(c, "turn")
    _drag(c, (turn.x(), turn.y()), (50 + 30, 35 + 2), shift=True)  # to the right of the middle: about 90 degrees
    mask = m.masks()[0]
    assert mask["rotation"] == pytest.approx(90) and mask["points"] == [(40, 30), (59, 39)]
    raster = hatch_masks.rasterize(mask, (120, 200))
    ys, xs = np.nonzero(raster)
    assert (xs.min(), xs.max(), ys.min(), ys.max()) == (45, 54, 25, 44)  # standing upright now
    # a turned rectangle keeps its corner when resized in its own axes
    gui.cluster_edit_button.click()
    corner = _handle(c, "resize", (1, 1))  # (turned 90 degrees: at the bottom left on the screen)
    fixed = _handle(c, "resize", (-1, -1))
    _drag(c, (corner.x(), corner.y()), (corner.x(), corner.y() + 6))  # longer along its own x axis
    cx, cy, w, h, rotation = hatch_masks.box(m.masks()[0])
    assert (w, h, rotation) == (26, 10, pytest.approx(90))
    assert (_handle(c, "resize", (-1, -1)).x(), _handle(c, "resize", (-1, -1)).y()) == \
        pytest.approx((fixed.x(), fixed.y()), abs=0.51)
    gui.hide()


def test_polygon_corners_move_and_it_turns(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("polygon", [(40, 30), (60, 30), (50, 50)], color=(220, 30, 30))
    _editing(c)
    m._select_row(0)
    gui.cluster_edit_button.click()
    vertex = _handle(c, "vertex", 2)
    _drag(c, (vertex.x(), vertex.y()), (vertex.x() + 5, vertex.y() + 3))
    assert m.masks()[0]["points"] == [(40, 30), (60, 30), (55, 53)]
    c.data_handler.undo_manager.undo()
    turn = _handle(c, "turn")
    center = QtCore.QPointF(50.5, 40.5)
    # half a turn around the middle: from straight above to straight below
    _drag(c, (turn.x(), turn.y()), (center.x(), center.y() + 30), shift=True)
    assert sorted(m.masks()[0]["points"]) == sorted([(60, 50), (40, 50), (50, 30)])
    gui.hide()


def test_handles_beyond_the_image_edge_stay_visible(spots):
    c, gui = spots, spots.gui
    m = c.clustering
    m.add_mask("rectangle", [(40, 0), (59, 9)], color=(220, 30, 30))  # at the top edge: the turn handle is above
    _editing(c, center=(50, 5))
    m._select_row(0)
    item = next(i for i, k, _ in m._handles if k == "turn")
    assert item.parentItem() is None and item.isVisible()
    assert gui.image_item.mapFromScene(item.pos()).y() < 0  # outside the image
    turn = _handle(c, "turn")
    _drag(c, (turn.x(), turn.y()), (50 - 30, 5), shift=True)  # to the left: -90 degrees
    assert m.masks()[0]["rotation"] == pytest.approx(270)
    gui.hide()


def test_mirroring_the_image_turns_the_masks_the_other_way(spots):
    c = spots
    m = c.clustering
    m.add_mask("rectangle", [(40, 30), (59, 39)], color=(220, 30, 30))
    masks = [hatch_masks.turned(m.masks()[0], 30)]
    c.data_handler.active_document.hatch_masks = masks
    before = hatch_masks.rasterize(masks[0], (120, 200))
    c.image_controller.mirror_image_horizontal()
    after = hatch_masks.rasterize(m.masks()[0], (120, 200))
    assert m.masks()[0]["rotation"] == pytest.approx(330)
    assert np.array_equal(after, before[:, ::-1])


def test_turned_masks_rasterize_like_their_outline():
    mask = hatch_masks.turned(hatch_masks.make((1, 2, 3), "ellipse", [(20, 10), (59, 29)]), 35)
    import Clustering
    path = Clustering.mask_path(mask)
    raster = hatch_masks.rasterize(mask, (60, 80))
    inside = np.array([[path.contains(QtCore.QPointF(x + 0.5, y + 0.5)) for x in range(80)] for y in range(60)])
    # only pixels along the outline may differ (the outline runs on pixel edges, the mask counts pixel centres -
    # as with the colour masks): at most one pixel per pixel of outline length
    assert (raster != inside).sum() <= path.length()
    assert raster.sum() == pytest.approx(inside.sum(), rel=0.1)
