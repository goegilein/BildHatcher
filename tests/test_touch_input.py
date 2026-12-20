"""Touchscreen mode: fingers only move / zoom the image, pen and mouse edit."""
from types import SimpleNamespace

import pytest
from PyQt6 import QtCore, QtGui, QtWidgets

import Preferences
from test_characterization import load_image, make_test_image

Type, Point, Dev = QtCore.QEvent.Type, QtGui.QEventPoint.State, QtGui.QInputDevice
NO_MOD, LEFT = QtCore.Qt.KeyboardModifier.NoModifier, QtCore.Qt.MouseButton.LeftButton


def _device(kind, pointer, points):
    return QtGui.QPointingDevice("test", 1, kind, pointer, Dev.Capability.Position, points, 1)


@pytest.fixture(autouse=True)
def own_preferences(monkeypatch, tmp_path):
    """The mode is remembered: every test starts without it."""
    monkeypatch.setattr(Preferences, "PREFERENCES_FILE", tmp_path / "preferences.json")


FINGER = _device(Dev.DeviceType.TouchScreen, QtGui.QPointingDevice.PointerType.Finger, 10)
PEN = _device(Dev.DeviceType.Stylus, QtGui.QPointingDevice.PointerType.Pen, 1)
MOUSE = _device(Dev.DeviceType.Mouse, QtGui.QPointingDevice.PointerType.Generic, 1)


@pytest.fixture
def canvas(app_components):
    c = app_components
    c.gui.resize(1000, 700)
    c.gui.show()
    load_image(c, make_test_image(width_px=1200, height_px=800))
    c.gui.actionTouchscreen_Mode.trigger()
    c.image_sizer.set_zoom(400)  # larger than the view: it can be moved
    c.gui.image_canvas.centerOn(c.gui.image_item)
    QtWidgets.QApplication.processEvents()
    yield c
    c.gui.hide()


def _touch(c, kind, *points, state=Point.Updated):
    """A touch event with finger positions (QEventPoint cannot be given a local position, so a stand-in)."""
    points = [SimpleNamespace(id=lambda i=i: i, state=lambda: state, position=lambda p=p: QtCore.QPointF(*p))
              for i, p in enumerate(points)]
    event = SimpleNamespace(type=lambda: kind, points=lambda: points, accept=lambda: None)
    return c.event_handler.eventFilter(c.gui.image_canvas.viewport(), event)


def _mouse(c, kind, device, pos=(200, 150)):
    pos = QtCore.QPointF(*pos)
    event = QtGui.QMouseEvent(kind, pos, pos, LEFT, LEFT, NO_MOD, device)
    return c.event_handler.eventFilter(c.gui.image_canvas.viewport(), event)


def _pen(c, kind):
    pos = QtCore.QPointF(200, 150)
    event = QtGui.QTabletEvent(kind, PEN, pos, pos, 0.5, 0, 0, 0, 0, 0, NO_MOD, LEFT, LEFT)
    c.event_handler.eventFilter(c.gui.image_canvas.viewport(), event)


def _scene(c, x, y):
    return c.gui.image_canvas.viewportTransform().inverted()[0].map(QtCore.QPointF(x, y))


def test_one_finger_moves_the_image(canvas):
    under, zoom = _scene(canvas, 200, 150), canvas.gui.zoom_spinbox.value()
    _touch(canvas, Type.TouchBegin, (200, 150), state=Point.Pressed)
    _touch(canvas, Type.TouchUpdate, (240, 180))
    assert (_scene(canvas, 240, 180) - under).manhattanLength() < 1  # the image point stays under the finger
    assert canvas.gui.zoom_spinbox.value() == zoom


def test_two_fingers_zoom_around_their_middle(canvas):
    under, zoom = _scene(canvas, 250, 150), canvas.gui.zoom_spinbox.value()
    _touch(canvas, Type.TouchBegin, (200, 150), (300, 150), state=Point.Pressed)
    for d in range(1, 51):  # many small steps must not get lost in rounding
        _touch(canvas, Type.TouchUpdate, (200 - d, 150), (300 + d, 150))
    assert canvas.gui.zoom_spinbox.value() == pytest.approx(2 * zoom, abs=1)
    assert (_scene(canvas, 250, 150) - under).manhattanLength() < 1


def test_lifting_one_of_two_fingers_does_not_jump(canvas):
    _touch(canvas, Type.TouchBegin, (200, 150), (300, 150), state=Point.Pressed)
    before = _scene(canvas, 0, 0)
    _touch(canvas, Type.TouchUpdate, (200, 150))
    assert _scene(canvas, 0, 0) == before


def test_fingers_never_edit_but_pen_and_mouse_do(canvas):
    canvas.gui.toggle_draw_button.click()
    overlays = canvas.data_handler.active_color_overlays
    assert _touch(canvas, Type.TouchBegin, (200, 150), state=Point.Pressed) is True  # used up: no mouse event
    assert _mouse(canvas, Type.MouseButtonPress, FINGER) is True and not overlays
    for count, device in enumerate((PEN, MOUSE), start=1):
        _mouse(canvas, Type.MouseButtonPress, device)
        _mouse(canvas, Type.MouseMove, device, (210, 160))
        _mouse(canvas, Type.MouseButtonRelease, device, (210, 160))
        assert len(overlays) == count


def test_the_hand_on_the_screen_is_ignored_while_the_pen_writes(canvas):
    before = _scene(canvas, 0, 0)
    _pen(canvas, Type.TabletPress)
    _touch(canvas, Type.TouchBegin, (200, 150), state=Point.Pressed)
    _pen(canvas, Type.TabletRelease)
    canvas.image_sizer.touch_input._pen_timer.invalidate()  # long after the pen ...
    _touch(canvas, Type.TouchUpdate, (260, 200))            # ... the same hand still does nothing
    assert _scene(canvas, 0, 0) == before
    _touch(canvas, Type.TouchEnd, (260, 200), state=Point.Released)
    _touch(canvas, Type.TouchBegin, (200, 150), state=Point.Pressed)
    _touch(canvas, Type.TouchUpdate, (260, 200))
    assert _scene(canvas, 0, 0) != before                   # a new touch moves again


def test_without_touch_mode_a_finger_still_works_like_the_mouse(canvas):
    canvas.gui.actionTouchscreen_Mode.trigger()  # off
    canvas.gui.toggle_draw_button.click()
    _mouse(canvas, Type.MouseButtonPress, FINGER)
    _mouse(canvas, Type.MouseButtonRelease, FINGER)
    assert len(canvas.data_handler.active_color_overlays) == 1


def test_the_mode_is_remembered(qapp):
    import main

    def start():
        gui = main.create_main_window()
        return gui, main.create_components(gui)
    for expected in (False, True, False):  # every start: as it was left, then switched
        gui, c = start()
        assert gui.actionTouchscreen_Mode.isChecked() == c.image_sizer.touch_input.enabled == expected
        gui.actionTouchscreen_Mode.trigger()
        assert Preferences.get("touchscreen_mode") == c.image_sizer.touch_input.enabled == (not expected)
        gui.deleteLater()
