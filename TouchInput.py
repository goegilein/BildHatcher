"""Touchscreen mode: fingers move and zoom the image, the pen (and the mouse) edits it.

Qt tells the devices apart: fingers arrive as touch events, a pen as tablet events. Both become mouse events when
nobody accepts them - that is how buttons, menus and drop-downs work with either. Only the canvas is strict: this
filter sees its events before every tool, uses up the touch events (so they never become mouse events) and lets
those of the pen pass, which then reach the tools as mouse events.
Resting the hand: while the pen is in use (and PEN_REST_MS after that) new touches are ignored until they are lifted.
"""
from PyQt6 import QtCore, QtGui

_Type = QtCore.QEvent.Type
TOUCH_EVENTS = (_Type.TouchBegin, _Type.TouchUpdate, _Type.TouchEnd, _Type.TouchCancel)
PEN_EVENTS = (_Type.TabletPress, _Type.TabletMove, _Type.TabletRelease)
MOUSE_EVENTS = (_Type.MouseButtonPress, _Type.MouseButtonRelease, _Type.MouseMove, _Type.MouseButtonDblClick)
PEN_REST_MS = 500


class TouchInput:
    def __init__(self, view, event_handler, get_zoom, set_zoom):
        """get_zoom() / set_zoom(percent): the zoom of the canvas `view`."""
        self.view = view
        self.get_zoom, self.set_zoom = get_zoom, set_zoom
        self.enabled = False
        self._pen_down = False
        self._pen_timer = QtCore.QElapsedTimer()  # since the last pen event
        self._reset()
        event_handler.add_canvas_event_filter(self.on_canvas_event, first=True)

    def _reset(self):
        self._fingers = None   # ids of the fingers of the running gesture
        self._anchor = None    # scene point that stays under the fingers
        self._start = None     # (distance of the two fingers, zoom) at the start of the gesture
        self._palm = False     # this touch began while the pen was in use: ignored until all fingers are lifted

    def set_enabled(self, enabled):
        self.enabled = bool(enabled)
        self.view.viewport().setAttribute(QtCore.Qt.WidgetAttribute.WA_AcceptTouchEvents, self.enabled)
        self._pen_down = False
        self._pen_timer.invalidate()
        self._reset()

    def pen_in_use(self):
        return self._pen_down or (self._pen_timer.isValid() and self._pen_timer.elapsed() < PEN_REST_MS)

    def on_canvas_event(self, event):
        if not self.enabled:
            return None
        kind = event.type()
        if kind in TOUCH_EVENTS:
            self._touch(event)
            event.accept()
            return True
        if kind in PEN_EVENTS:  # not accepted: Qt sends the mouse event for the tools
            self._pen_down = kind == _Type.TabletPress or (self._pen_down and kind == _Type.TabletMove)
            self._pen_timer.start()
        elif kind in MOUSE_EVENTS:
            return event.device() is not None and event.device().type() == QtGui.QInputDevice.DeviceType.TouchScreen
        return None

    # --- gesture: the scene point under the fingers stays there, two fingers also zoom ---
    def _touch(self, event):
        fingers = [p for p in event.points() if p.state() != QtGui.QEventPoint.State.Released]
        if event.type() in (_Type.TouchEnd, _Type.TouchCancel) or not fingers:
            self._reset()
            return
        self._palm = self._palm or self.pen_in_use()
        if self._palm or len(fingers) > 2:
            self._fingers = None
            return
        positions = [p.position() for p in fingers]
        centre = sum(positions, QtCore.QPointF()) / len(positions)
        distance = QtCore.QLineF(positions[0], positions[-1]).length()
        ids = {p.id() for p in fingers}
        if ids != self._fingers:  # a finger was put down or lifted: go on from here without a jump
            self._fingers = ids
            self._anchor = self._to_scene(centre)
            self._start = (distance, self.get_zoom())
            return
        start_distance, start_zoom = self._start
        if len(fingers) == 2 and start_distance > 1:
            self.set_zoom(start_zoom * distance / start_distance)
        delta = self.view.viewportTransform().map(self._anchor) - centre
        for bar, value in ((self.view.horizontalScrollBar(), delta.x()), (self.view.verticalScrollBar(), delta.y())):
            bar.setValue(bar.value() + round(value))

    def _to_scene(self, position):
        return self.view.viewportTransform().inverted()[0].map(position)
