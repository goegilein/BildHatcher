"""Settings > Layout: the settings panel at the right or the left window edge."""
import pytest
from PyQt6 import QtCore, QtWidgets

import MainLayout
import Preferences


@pytest.fixture(autouse=True)
def own_preferences(monkeypatch, tmp_path):
    monkeypatch.setattr(Preferences, "PREFERENCES_FILE", tmp_path / "preferences.json")


def _show(c, size=(1500, 900)):
    c.gui.resize(*size)
    c.gui.show()
    for _ in range(5):
        QtWidgets.QApplication.processEvents()


def _rect(gui, widget):
    return QtCore.QRect(widget.mapTo(gui, QtCore.QPoint(0, 0)), widget.size())


def _assert_side(c, side):
    """Everything where it belongs; x is mirrored for the left side."""
    gui, panel = c.gui, c.panel_buttons
    canvas, content, sections, groups = (_rect(gui, w) for w in (
        gui.visualization_tabWidget, panel.scroll, panel.sub_strip, panel.group_strip))
    row = [canvas, content, sections, groups]
    row = row if side == "right" else row[::-1]
    assert all(a.right() < b.left() for a, b in zip(row, row[1:]))
    assert canvas.width() > 900  # the canvas has the free width
    tabs = gui.visualization_tabWidget.tabBar()
    first, last = tabs.tabRect(0), tabs.tabRect(tabs.count() - 1)
    left = tabs.mapTo(gui, first.topLeft()).x() - canvas.left()
    right = canvas.right() - tabs.mapTo(gui, last.topRight()).x()
    button, label = _rect(gui, c.image_bar.images_button), _rect(gui, gui.toolbar_center_label)
    if side == "right":
        assert left < 20 < right and button.left() < 60
    else:
        assert right < 20 < left and gui.width() - label.right() < 60
    assert gui.actionMenu_Band_Right.isChecked() == (side == "right")
    assert gui.actionMenu_Band_Left.isChecked() == (side == "left")


def test_switch_to_the_left_and_back(app_components):
    c, gui = app_components, app_components.gui
    _show(c)
    _assert_side(c, "right")
    assert gui.layout_menu.menuAction() in gui.settings_menu.actions()
    for side, action in (("left", gui.actionMenu_Band_Left), ("right", gui.actionMenu_Band_Right)) * 2:
        action.trigger()
        _show(c)
        _assert_side(c, side)
        assert Preferences.get("menu_band") == side
    gui.hide()


def test_panel_opens_and_closes_on_the_left(app_components):
    c = app_components
    c.gui.actionMenu_Band_Left.trigger()
    _show(c)
    panel, canvas = c.panel_buttons, c.gui.visualization_tabWidget
    open_x = _rect(c.gui, canvas).left()
    panel.select_group(None)
    _show(c)
    assert _rect(c.gui, panel.group_strip).left() < 20 and _rect(c.gui, canvas).left() < open_x - 200
    panel.select_group("Hatching")
    _show(c)
    _assert_side(c, "left")
    c.gui.hide()


@pytest.mark.parametrize("saved, side", [("left", "left"), ("right", "right"), ("nonsense", "right"), (None, "right")])
def test_the_side_is_remembered(qapp, saved, side):
    import main
    if saved:
        Preferences.put("menu_band", saved)
    gui = main.create_main_window()
    c = main.create_components(gui)
    c.gui, c.panel_buttons = gui, MainLayout.build(gui, c)
    _show(c)
    _assert_side(c, side)
    gui.hide()
    gui.deleteLater()


@pytest.mark.parametrize("width", [1100, 1500])
def test_dropdowns_at_the_right_do_not_cover_each_other(app_components, width):
    c, gui, bar = app_components, app_components.gui, app_components.image_bar
    gui.actionMenu_Band_Left.trigger()
    _show(c, (width, 900))
    for button in (bar.images_button, bar.size_button, bar.center_button):
        button.click()
    _show(c, (width, 900))
    rects = [d.holder.geometry() for d in bar.dropdowns]
    assert rects[0].left() >= 0 and rects[2].right() < gui.width()
    assert rects[0].right() < rects[1].left() and rects[1].right() < rects[2].left()
    gui.hide()


def test_theme_switch_keeps_the_side(app_components):
    c, gui = app_components, app_components.gui
    gui.actionMenu_Band_Left.trigger()
    _show(c)
    gui.actionBright_Mode.trigger()
    _show(c)
    _assert_side(c, "left")
    gui.actionBright_Mode.trigger()
    gui.hide()
