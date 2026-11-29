"""Only one canvas tool at a time: choosing a tool ends the active one (Tools.SingleActiveTool)."""
import numpy as np
import pytest
from PyQt6 import QtCore

from test_characterization import load_image

# how to switch each tool on, as the user does (buttons, the cutting shapes)
SWITCH_ON = {
    "color": lambda c: c.gui.toggle_draw_button.click(),
    "mask": lambda c: c.gui.rectangle_mask_button.click(),
    "text": lambda c: c.gui.add_text_button.click(),
    "geometry": lambda c: c.gui.add_geometry_button.click(),
    "center": lambda c: c.gui.set_image_center_button.click(),
    "cutting": lambda c: c.gui.cut_shape_buttons["ellipse"].click(),
}
GROUP = {"mask": "color"}  # mask tools belong to the colour tools (one state machine)


@pytest.fixture
def tools(app_components):
    load_image(app_components, np.full((50, 80, 4), (200, 40, 40, 255), np.uint8))
    return app_components


@pytest.mark.parametrize("first", list(SWITCH_ON))
@pytest.mark.parametrize("second", list(SWITCH_ON))
def test_a_new_tool_ends_the_old_one(tools, first, second):
    if first == second:
        return
    c = tools
    SWITCH_ON[first](c)
    assert c.single_tool.active() == [GROUP.get(first, first)]
    SWITCH_ON[second](c)
    assert c.single_tool.active() == [GROUP.get(second, second)]


def test_the_ended_tool_is_really_off(tools):
    c, gui = tools, tools.gui
    gui.toggle_draw_button.click()
    gui.cut_shape_buttons["line"].click()
    assert not gui.toggle_draw_button.isChecked() and not c.image_colorer.color_drawing_on
    assert gui.cut_shape_buttons["line"].isChecked() and c.cutting.draw_shape == "line"
    assert gui.image_canvas.viewport().cursor().shape() == QtCore.Qt.CursorShape.CrossCursor
    gui.add_text_button.click()
    assert c.cutting.draw_shape is None and not gui.cut_shape_buttons["line"].isChecked()
    assert c.overlay_manager.mode == c.overlay_manager.MODE_ADD_TEXT
    gui.set_image_center_button.click()
    assert c.overlay_manager.mode == c.overlay_manager.MODE_IDLE and not gui.add_text_button.isChecked()
    assert c.image_sizer.setting_image_center
    gui.polygon_mask_button.click()
    assert not c.image_sizer.setting_image_center and not gui.set_image_center_button.isChecked()
    assert c.image_colorer.mask_drawing_on


def test_hotkey_tool_ends_a_drawing_tool(tools):
    c, gui = tools, tools.gui
    c.cutting.set_draw_shape("rectangle")  # (also when switched on in code)
    assert c.single_tool.active() == ["cutting"]
    c.tools.trigger("flood_fill_button")  # hotkey F
    assert c.single_tool.active() == ["color"] and not gui.cut_shape_buttons["rectangle"].isChecked()


def _press_escape(c):
    from PyQt6 import QtWidgets
    from PyQt6.QtTest import QTest
    gui = c.gui
    gui.show()
    gui.activateWindow()
    gui.image_canvas.viewport().setFocus()
    QtWidgets.QApplication.processEvents()
    QTest.keyClick(gui.image_canvas.viewport(), QtCore.Qt.Key.Key_Escape)
    QtWidgets.QApplication.processEvents()


SWITCH_ON_ALL = dict(SWITCH_ON, polygon=lambda c: c.gui.polygon_mask_button.click(),
                     fill=lambda c: c.gui.flood_fill_button.click(),
                     hatch_mask=lambda c: c.gui.cluster_shape_buttons["polygon"].click(),
                     hatch_edit=lambda c: c.gui.cluster_edit_button.click())


@pytest.mark.parametrize("tool", list(SWITCH_ON_ALL))
def test_escape_ends_the_active_tool(tools, tool):
    c, gui = tools, tools.gui
    SWITCH_ON_ALL[tool](c)
    assert c.single_tool.active()
    _press_escape(c)
    assert c.single_tool.active() == []
    colorer = c.image_colorer
    assert not (colorer.color_drawing_on or colorer.flood_fill_color_on or colorer.mask_drawing_on)
    assert gui.image_canvas.viewport().cursor().shape() == QtCore.Qt.CursorShape.ArrowCursor
    gui.hide()


def test_escape_drops_a_polygon_being_drawn(tools):
    c, gui = tools, tools.gui
    colorer = c.image_colorer
    gui.polygon_mask_button.click()
    colorer.polygon_points = [(5, 5), (30, 5), (20, 30)]  # three corners clicked
    _press_escape(c)
    assert not c.data_handler.mask_info and not colorer.mask_drawing_on and colorer.polygon_points == []
    gui.cluster_shape_buttons["polygon"].click()
    c.clustering._polygon = [(5, 5), (30, 5), (20, 30)]
    _press_escape(c)
    assert not c.clustering.masks() and c.clustering.draw_shape is None
    gui.hide()


def test_escape_closes_the_tool_wheel_first(tools):
    c, gui = tools, tools.gui
    gui.toggle_draw_button.click()
    gui.show()
    c.tool_wheel.open_at(QtCore.QPointF(200, 200))
    _press_escape(c)
    assert not c.tool_wheel.isVisible() and c.single_tool.active() == ["color"]  # the tool stays
    _press_escape(c)
    assert c.single_tool.active() == []
    gui.hide()
