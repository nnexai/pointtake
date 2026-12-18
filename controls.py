"""Non-focusing niri Mark control. Only the recorder owns the other socket end."""
import json
import sys
import time
from dataclasses import dataclass

import pointer

INK_DELAY = 650  # ms after the last stroke, independent of the mark timestamp.
CLICK_DELAY = 420  # Keep a double-click on the shield through its final release.


def event_time(gesture):
    """Translate a Wayland input timestamp to the same epoch as the recording."""
    now = time.time() * 1000
    stamp = gesture.get_current_event_time()
    if type(stamp) is int and stamp:
        # Wayland timestamps wrap every 2^32 ms and can use a different clock.
        delay = (round(time.monotonic() * 1000) - stamp) & 0xFFFFFFFF
        if delay < 1500:
            return now - delay
    return now


def window_at_pointer(at, hotspot, size, logical):
    """Two measurements of the same cursor, on the layer and in the portal."""
    x, y = at
    w, h = logical
    return (x - hotspot[0] * w / size[0], y - hotspot[1] * h / size[1], w, h)


def position(rect, x, y):
    left, top, w, h = rect
    if not (left <= x < left + w and top <= y < top + h):
        raise pointer.Refused("Click inside the yellow border.")
    return (x - left) / w, (y - top) / h


@dataclass
class Target:
    logical: dict
    window: tuple = ()
    bounds: tuple | None = None
    extent: tuple | None = None


def snapshot(source, frame):
    """Only the actual captured output may accept ink."""
    if not source:
        raise pointer.Refused("Share a window or screen for in-place marks.")
    screen = isinstance(source[1], str)
    queries = ["Outputs", "OverviewState"]
    if not screen:
        queries.extend(["Workspaces", "Windows"])
    queries.append("Casts")
    outputs, overview, *rest = pointer.niri(*queries)
    if overview["is_open"]:
        raise pointer.Refused("Close overview and try again.")
    if pointer.target([c for c in rest.pop() if c["stream_id"] == source[0]]) != source:
        raise pointer.Refused("Sharing changed. Check the source.")
    if screen:
        name = source[1]
        logical = outputs[name]["logical"]
        w, h = logical["width"], logical["height"]
        if abs(w * frame[1] - h * frame[0]) > 2 * max(w, h):
            raise pointer.Refused("Waiting for display resize")
        return name, Target(logical, bounds=(0, 0, w, h))

    spaces, windows = rest
    window = next((w for w in windows if w["id"] == source[1]), None)
    if not window:
        raise pointer.Refused("Shared window closed.")
    for space in spaces:
        if space["is_active"] and space["id"] == window["workspace_id"] and space["output"]:
            name = space["output"]
            output = outputs[name]
            identity = (window["id"], space["id"], window["layout"])
            logical = output["logical"]
            w, h = window["layout"]["window_size"]
            if not (w and h):
                raise pointer.Refused("Waiting for window resize")
            # niri casts the surface bounding box, including client shadows
            # and popups. Its IPC window_size is only the layout rectangle.
            # Measure the actual stream origin from the pointer in that case.
            # Margins need not be symmetric, even on a floating window.
            scale = logical["scale"]
            dw, dh = frame[0] - w * scale, frame[1] - h * scale
            if min(dw, dh) >= -1 and max(dw, dh) > 1:
                extent = (frame[0] / scale, frame[1] / scale)
                return name, Target(logical, identity, extent=extent)
            if abs(w * frame[1] - h * frame[0]) > 2 * max(w, h):
                raise pointer.Refused("Waiting for window resize")
            target = Target(logical, identity, extent=(w, h))
            try:
                target.bounds = pointer.window_bounds(window, output, frame)[1:]
            except pointer.UnknownBounds:
                pass  # Use compositor pointer metadata on scrolling tiles.
            return name, target
    raise pointer.Refused("Bring the shared window into view")


def layer(monitor):
    win = Gtk.Window()
    Layer.init_for_window(win)
    if not Layer.is_layer_window(win):
        raise RuntimeError("Layer shell unavailable")
    Layer.set_namespace(win, "pointtake")
    Layer.set_layer(win, Layer.Layer.OVERLAY)
    Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
    Layer.set_exclusive_zone(win, -1)
    Layer.set_monitor(win, monitor)
    return win


class Controls:
    """One armed gesture and outstanding save across all outputs."""

    def __init__(self, send, source, frame, started, native=False, linked=False):
        self.send, self.source, self.frame = send, source, frame
        self.native, self.linked, self.started = native, linked, started
        self.panels = []
        self.light = self.stopping = False
        self.armed = False
        self.pending = self.feedback = self.timer = None
        self.size = frame
        self.over_source = False
        self.flushing = False

    def sample(self, size, cursor, ms=None):
        if self.size != size and self.armed:
            self.changed()
        self.size = size
        self.over_source = cursor is not None
        if self.armed:
            for panel in self.panels:
                # Ignore a sample already in the pipe before input passed
                # through to the source, including the hover before arming.
                if cursor and panel.calibrating and (ms is None or ms >= panel.measure_from):
                    panel.measure(cursor)
                elif not cursor and panel.preparing and panel.location and panel.pair_at is None:
                    panel.start_probe()

    def notify(self, text):
        for panel in self.panels:
            panel.status(text)

    def microphone(self, level, quiet):
        for panel in self.panels:
            panel.level.set_value(level)
            if quiet != panel.quiet:
                panel.quiet = quiet
                panel.level.set_tooltip_text("Microphone quiet. Check your input." if quiet else
                                             "Microphone level")
                panel.clock()

    def rebuild(self, monitors, *_):
        self.close("Displays changed. Press Mark again.")
        for panel in self.panels:
            panel.destroy()
        self.panels = [Panel(monitor, self) for monitor in monitors]
        self.theme(self.light)

    def theme(self, light):
        self.light = light
        for panel in self.panels:
            if light:
                panel.win.add_css_class("light")
            else:
                panel.win.remove_css_class("light")
            if panel.surface:
                panel.canvas.queue_draw()

    def changed(self, *_):
        if self.armed and not self.pending and not self.feedback:
            for panel in self.panels:
                if panel.rect and (panel.lines or panel.line):
                    if panel.line:
                        panel.lines.append(panel.line)
                        panel.line = None
                    panel.clear_delay()
                    panel.commit()
        self.close("Size changed")

    def flush(self):
        self.flushing = True
        if self.armed and not self.pending and not self.feedback:
            for panel in self.panels:
                if panel.target and (panel.lines or panel.line):
                    if panel.line:
                        panel.lines.append(panel.line)
                        panel.line = None
                    if not panel.finishing or (panel.waiting and panel.pair_at is None):
                        panel.clear_delay()
                        panel.finish()
                    if panel.calibrating or (panel.finishing and not panel.rect):
                        return  # The cursor pair will finish the flush.
        self.flushed()

    def flushed(self):
        if self.flushing:
            self.flushing = False
            self.send(b"flushed")

    def stop(self):
        if self.stopping or self.armed:
            return
        self.stopping = True
        for panel in self.panels:
            panel.win.set_sensitive(False)
            panel.status("Stopping…")
        self.send(b"stop")

    def submit(self, name, at, **point):
        if self.pending or self.stopping:
            return
        self.pending = name, bool(point)
        if self.native and point:
            point["size"] = self.size
        self.restart_timer()
        self.send(json.dumps(dict(at=at, frame=self.frame, output=name, **point)).encode())
        self.flushed()

    def confirm(self, name, reply):
        if not self.pending or name != self.pending[0]:
            return
        _, spatial = self.pending
        self.pending = None
        if reply == "p" and spatial:
            message = "Mark saved"
        elif reply == "t":
            message = "Frame saved"
        else:
            message = "Check Marks. Save unconfirmed."
        if self.armed:
            # Even a fast refusal must absorb a second click on either screen.
            self.feedback = message
            for panel in self.panels:
                if reply != "p":
                    panel.flash = None
                panel.canvas.queue_draw()
            self.restart_timer(500)
        else:
            self.close(message)

    def restart_timer(self, delay=15000):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(delay, self.expire)

    def expire(self):
        self.timer = None
        if self.pending:
            self.close("Check Marks. Save unconfirmed.")
        else:
            self.close(self.feedback or "Timed out. Press Mark again.")
        return False

    def close(self, text="Cancelled"):
        self.armed = False
        self.feedback = None
        # The pipe replies once per event (or disconnects), keyed only by
        # output. A timeout or hotplug mustn't let a late reply confirm a
        # subsequent click on that connector.
        if self.timer and not self.pending:
            GLib.source_remove(self.timer)
            self.timer = None
        for panel in self.panels:
            panel.dismiss()
            panel.status(text)

    def arm(self, anchor):
        if self.armed or self.pending or self.stopping:
            return
        try:
            if self.linked:
                self.send(b'{"command":"arm"}')
                return
            name, target = snapshot(self.source, self.size)
            if not target.bounds and not self.native:
                raise pointer.Refused("Use system capture for this tile")
            names = {panel.name for panel in self.panels}
            if None in names or len(names) != len(self.panels) or name not in names:
                raise pointer.Refused("Check displays and press Mark again.")
            self.destination = name
            self.armed = True
            for panel in self.panels:
                panel.show(target if panel.name == name else None)
            self.restart_timer()
        except pointer.Refused as exc:
            self.close(str(exc))
        except (OSError, KeyError, TypeError, ValueError, RuntimeError):
            self.close("Check niri and active share")

class Panel:
    def __init__(self, monitor, controls):
        self.monitor, self.controls = monitor, controls
        self.handlers = [monitor.connect("notify::" + prop, controls.changed)
                         for prop in ("connector", "geometry", "scale-factor", "scale")]
        self.clear = self.surface = None
        self.quiet = False
        self.win = layer(monitor)
        self.win.set_resizable(False)
        Layer.set_anchor(self.win, Layer.Edge.RIGHT, True)
        Layer.set_margin(self.win, Layer.Edge.RIGHT, 14)
        self.bottom = False
        self.move()
        box = Gtk.Box(spacing=5)
        box.add_css_class("panel")
        self.win.set_child(box)
        self.label = Gtk.Label(hexpand=True, xalign=.5, width_chars=11)
        box.append(self.label)
        self.level = Gtk.LevelBar()
        self.level.set_size_request(32, -1)
        self.level.set_valign(Gtk.Align.CENTER)
        self.level.set_tooltip_text("Microphone level")
        self.level.set_visible(controls.native)
        box.append(self.level)
        self.clock()
        self.clock_id = GLib.timeout_add(500, self.clock)
        for text, callback in [("Mark", lambda: controls.arm(self.name)), ("Save frame", self.save_time),
                               ("Stop & save", controls.stop), ("↕", self.move)]:
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _, fn=callback: fn())
            if text == "Mark":
                self.mark_button = button
                button.add_css_class("mark")
                button.set_visible(bool(controls.source or controls.linked))
                button.set_tooltip_text("Click or draw on the shared window")
            elif text == "Save frame":
                button.set_tooltip_text("Keep this moment without highlighting a target")
            elif text == "Stop & save":
                button.add_css_class("stop")
            elif text == "↕":
                button.set_tooltip_text("Move to opposite corner")
            box.append(button)
        self.win.present()

    @property
    def name(self):
        # A newly plugged GdkMonitor can appear before its connector is set.
        return self.monitor.get_connector()

    def clock(self):
        if not self.clear:
            seconds = max(0, int(time.time() - self.controls.started / 1000))
            self.label.set_text("Mic quiet" if self.quiet and seconds % 4 >= 2 else
                                f"● {seconds // 60:02}:{seconds % 60:02}")
        return True

    def save_time(self):
        if not (self.controls.armed or self.controls.pending or self.controls.stopping):
            self.status("Saving…")
            self.controls.submit(self.name, time.time() * 1000)

    def move(self):
        self.bottom = not self.bottom
        for edge, active in [(Layer.Edge.TOP, not self.bottom), (Layer.Edge.BOTTOM, self.bottom)]:
            Layer.set_anchor(self.win, edge, active)
            Layer.set_margin(self.win, edge, 14)

    def status(self, text):
        if self.clear:
            GLib.source_remove(self.clear)
        self.label.set_text("● " + text)

        def reset():
            self.clear = None
            self.clock()
            return False

        self.clear = GLib.timeout_add(3500, reset)

    def destroy(self):
        for handler in self.handlers:
            self.monitor.disconnect(handler)
        GLib.source_remove(self.clock_id)
        if self.clear:
            GLib.source_remove(self.clear)
        self.win.destroy()

    def dismiss(self):
        if self.surface:
            self.clear_delay()
            self.stop_probe()
            surface, self.surface = self.surface, None
            surface.destroy()
            self.win.get_child().set_opacity(1)

    def show(self, target):
        self.target = target
        self.rect = target.bounds if target else None
        # A keyboard shortcut often arrives while the pointer is already
        # inside the window. Get a fresh pair *before* showing the crosshair.
        # A cursor that was in flight at activation is not a measurement.
        self.preparing = bool(target and not self.rect and self.controls.over_source)
        self.guide_top = self.bottom
        self.error = self.flash = self.delay = self.probe = None
        self.calibrating = self.finishing = self.clicked = self.waiting = False
        self.lines = []
        self.line = None
        self.hint_cursor = None
        self.pair_at = self.location = None
        self.surface = layer(self.monitor)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.RIGHT, Layer.Edge.BOTTOM):
            Layer.set_anchor(self.surface, edge, True)
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_draw_func(self.draw)
        self.canvas.set_cursor_from_name("crosshair" if target and not self.preparing else "default")
        self.surface.set_child(self.canvas)
        motion = Gtk.EventControllerMotion()
        motion.connect("enter", self.enter)
        motion.connect("motion", self.motion)
        self.canvas.add_controller(motion)
        self.gesture = Gtk.GestureDrag()
        self.gesture.set_button(0)
        self.gesture.connect("drag-begin", self.begin)
        self.gesture.connect("drag-update", self.update)
        self.gesture.connect("drag-end", self.end)
        self.canvas.add_controller(self.gesture)
        self.surface.present()
        if self.preparing:
            self.probe = GLib.timeout_add(160, self.expire_probe)
        # Keep the bar mapped. GTK can skip a fully transparent frame and
        # leave the old buttons visible, so commit one alpha step instead.
        self.win.get_child().set_opacity(1 / 255)

    def clear_delay(self):
        if self.delay:
            GLib.source_remove(self.delay)
            self.delay = None

    def motion(self, controller, x, y):
        moved = self.location != (x, y)
        self.location = x, y
        if moved and self.waiting and self.pair_at is None and self.surface:
            # The pointer may have left the window during the grouping delay.
            # Use its next resting place to locate the *original* gesture.
            self.clear_delay()
            self.delay = GLib.timeout_add(90, self.finish)

    def enter(self, controller, x, y):
        self.motion(controller, x, y)
        if not self.surface or self.rect or not self.target:
            return
        if self.preparing and self.pair_at is None:
            # First wait for the pending hover to disappear under the layer.
            if not self.controls.over_source:
                self.start_probe()
            return
        if self.pair_at is None:
            return
        cursor, at = self.hint_cursor, self.pair_at
        self.stop_probe()
        if not cursor or any(abs(a - b) > 2 for a, b in zip(at, (x, y))):
            # The pointer moved between the two observations. Keep the
            # original gesture and pair again when the pointer comes to rest.
            if self.finishing:
                self.clear_delay()
                self.delay = GLib.timeout_add(90, self.finish)
            return
        try:
            self.verify()
        except (pointer.Refused, OSError, KeyError, TypeError, ValueError):
            self.controls.close("Source moved")
            self.controls.flushed()
            return
        self.rect = window_at_pointer((x, y), cursor, self.controls.size, self.target.extent)
        self.canvas.queue_draw()
        if self.finishing:
            self.commit()

    def active(self, gesture):
        return (self.surface and gesture is self.gesture and self.controls.armed
                and not self.finishing and not self.clicked
                and not self.controls.pending and not self.controls.feedback)

    def begin(self, gesture, x, y):
        if self.surface and gesture is self.gesture and self.clicked and not self.finishing:
            # Keep the second press on our layer. Measuring during a button
            # grab would also hide the pointer from the window cast.
            self.clear_delay()
            return
        if (self.surface and gesture is self.gesture and self.waiting
                and (gesture.get_current_button() != 1 or self.hit(x, y) == "Cancel")):
            self.controls.close()
            self.controls.flushed()
            return
        if not self.active(gesture):
            return
        self.button = gesture.get_current_button()
        self.start = (x, y)
        self.action = self.hit(x, y)
        if self.preparing:
            self.stop_probe()
        if self.action or self.button != 1 or not self.target:
            return
        if sum(map(len, self.lines)) >= 4096:
            return
        self.location = x, y
        self.clear_delay()
        self.controls.restart_timer()
        if not self.lines:
            self.at = event_time(gesture)
            try:
                self.verify()
                if self.rect:
                    position(self.rect, x, y)
            except pointer.Refused as exc:
                self.error = str(exc)
                self.canvas.queue_draw()
                return
            except (OSError, KeyError, TypeError, ValueError):
                self.controls.close("Check recording and shared app")
                return
        self.line = [(x, y, max(self.elapsed(), self.lines[-1][-1][2]) if self.lines else 0)]
        self.error = None

    def elapsed(self):
        return min(120000, max(0, round(event_time(self.gesture) - self.at)))

    def update(self, gesture, dx, dy):
        if not self.active(gesture) or not self.line:
            return
        x, y = self.location = self.start[0] + dx, self.start[1] + dy
        px, py, previous = self.line[-1]
        if max(abs(x - px), abs(y - py)) < (4 if len(self.line) == 1 else 1):
            return
        if sum(map(len, self.lines)) + len(self.line) < 4096:
            elapsed = max(previous, self.elapsed())
            if elapsed // 1000 > previous // 1000:
                self.controls.restart_timer()
            self.line.append((x, y, elapsed))
        self.canvas.queue_draw()

    def end(self, gesture, dx, dy):
        if self.surface and gesture is self.gesture and self.clicked and not self.finishing:
            self.clear_delay()
            self.delay = GLib.timeout_add(CLICK_DELAY, self.finish)
            return
        if not self.active(gesture):
            return
        controls = self.controls
        x, y = self.start
        if self.button != 1:
            controls.close()
            return
        if self.action:
            if self.hit(x + dx, y + dy) == self.action:
                if self.action == "Cancel":
                    controls.close()
                elif self.action == "Move guide":
                    self.guide_top = not self.guide_top
                    self.canvas.queue_draw()
            return
        if not self.line or not self.target:
            return
        self.update(gesture, dx, dy)
        self.lines.append(self.line)
        self.line = None
        self.canvas.queue_draw()
        if (len(self.lines) > 1 or len(self.lines[0]) > 1) and len(self.lines) < 64 and sum(map(len, self.lines)) < 4096:
            # Keep the entire input shield in place between strokes. A
            # second stroke often starts at precisely the end of the first.
            self.delay = GLib.timeout_add(INK_DELAY, self.finish)
        elif not self.rect:
            self.clicked = True
            self.delay = GLib.timeout_add(CLICK_DELAY, self.finish)
        else:
            self.finish()

    def finish(self):
        self.delay = None
        if not self.surface or not self.lines:
            return False
        self.finishing = True
        if self.rect:
            self.commit()
        else:
            if self.pair_at is None:
                self.start_probe()
            self.delay = GLib.timeout_add(180, self.await_pointer)
        return False

    def await_pointer(self):
        self.delay = None
        if not self.surface or self.rect:
            return False
        if self.controls.flushing:
            return self.missing()
        # Never leave the input region open while waiting. A motion back
        # over the source is enough, without a second click or a new time.
        if not self.waiting:
            self.controls.restart_timer(5500)
        self.waiting = True
        self.stop_probe()
        self.canvas.queue_draw()
        return False

    def start_probe(self):
        # A scrolling tile has no IPC origin. Pair one source-local hover
        # from the cast with our layer's enter event at the same location.
        self.calibrating = True
        self.measure_from = time.time() * 1000 - self.controls.started
        self.pair_at = self.location
        region = cairo.Region(cairo.RectangleInt(0, 0, self.canvas.get_width(), self.canvas.get_height()))
        x, y = self.location
        region.subtract(cairo.RectangleInt(int(x), int(y), 1, 1))
        self.surface.get_surface().set_input_region(region)
        self.canvas.queue_draw()

    def expire_probe(self):
        self.probe = None
        if not self.finishing:
            self.stop_probe()
        return False

    def stop_probe(self):
        if self.probe:
            GLib.source_remove(self.probe)
            self.probe = None
        if self.calibrating:
            self.surface.get_surface().set_input_region(None)
            self.canvas.queue_draw()
        self.calibrating = False
        self.pair_at = self.hint_cursor = None
        if self.preparing:
            self.preparing = False
            self.canvas.set_cursor_from_name("crosshair")
            self.canvas.queue_draw()

    def missing(self):
        self.delay = None
        self.controls.close("Point inside the shared window")
        self.controls.flushed()
        return False

    def measure(self, cursor):
        self.calibrating = False
        self.hint_cursor = cursor
        self.surface.get_surface().set_input_region(None)
        self.canvas.queue_draw()

    def verify(self):
        name, current = snapshot(self.controls.source, self.controls.size)
        if (name != self.name or current != self.target
                or self.canvas.get_width() != current.logical["width"]
                or self.canvas.get_height() != current.logical["height"]):
            raise pointer.Refused("Source moved")

    def commit(self):
        self.clear_delay()
        self.waiting = False
        controls = self.controls
        try:
            # Bounds known at first press remain valid for that video frame,
            # even if the source moved while waiting for another stroke.
            position(self.rect, *self.lines[0][0][:2])
            left, top, w, h = self.rect

            def point(x, y, dt):
                return [round(max(0, min(1, (x - left) / w)), 6),
                        round(max(0, min(1, (y - top) / h)), 6), dt]

            points = [[point(*p) for p in line] for line in self.lines]
            self.flash = self.lines[0][0][:2]
            extra = {"strokes": points} if len(points) > 1 or len(points[0]) > 1 else {}
            controls.submit(self.name, self.at, x=points[0][0][0], y=points[0][0][1], **extra)
            for panel in controls.panels:
                panel.canvas.queue_draw()
        except pointer.Refused as exc:
            controls.close(str(exc))
        except (OSError, KeyError, TypeError, ValueError):
            controls.close("Check recording and shared app")

    def guide(self, width, height):
        size = min(640, width - 8)
        left = (width - size) / 2
        top = 12 if self.guide_top else height - 76
        buttons = [("Cancel", 82)]
        if self.target:
            buttons.append(("Move guide", 106))
        right = left + size - 4
        boxes = {}
        for label, button_width in buttons:
            right -= button_width + 6
            boxes[label] = (right, top + 12, button_width, 40)
        return (left, top, size, 64), boxes

    def hit(self, x, y):
        banner, buttons = self.guide(self.canvas.get_width(), self.canvas.get_height())
        for label, (left, top, w, h) in [*buttons.items(), ("guide", banner)]:
            if left <= x < left + w and top <= y < top + h:
                return label
        return None

    def guidance(self):
        if not self.target:
            return f"Mark on {self.controls.destination}", "Right-click anywhere to cancel"
        if self.waiting:
            return "Move back over the shared window", "Your original gesture is kept · No need to click again"
        detail = "Right-click to cancel · Strokes save together after a short pause"
        return self.error or "Click to mark or drag to draw", detail

    def draw_ink(self, ctx):
        if not self.lines and not self.line:
            return
        ctx.set_line_cap(1)
        ctx.set_line_join(1)
        for pen, rgb in [(7, (.05, .1, .12)), (4, (1, .8, .15))]:
            ctx.set_source_rgb(*rgb)
            ctx.set_line_width(pen)
            for line in self.lines + ([self.line] if self.line else []):
                ctx.move_to(*line[0][:2])
                for x, y, _ in line:
                    ctx.line_to(x, y)
                ctx.stroke()

    def draw(self, area, ctx, width, height):
        saving = self.controls.pending or self.controls.feedback
        ctx.set_source_rgba(0, 0, 0, .004)
        ctx.paint()
        if self.preparing:
            return
        self.draw_ink(ctx)
        if saving:
            if not self.controls.feedback or not self.flash:
                return
            for stroke, rgb in [(8, (.05, .1, .12)), (4, (1, .8, .15))]:
                ctx.arc(*self.flash, 18, 0, 6.284)
                ctx.set_line_width(stroke)
                ctx.set_source_rgb(*rgb)
                ctx.stroke()
            return
        if self.rect:
            ctx.set_line_width(3)
            ctx.set_source_rgb(1, .8, .15)
            ctx.rectangle(*self.rect)
            ctx.stroke()
        banner, buttons = self.guide(width, height)
        light = self.win.has_css_class("light")
        dark, pale = (.06, .17, .19), (.96, .97, .96)
        ink, paper = (dark, pale) if light else (pale, dark)
        ctx.set_source_rgb(*paper)
        ctx.rectangle(*banner)
        ctx.fill_preserve()
        ctx.set_line_width(1)
        ctx.set_source_rgb(*ink)
        ctx.stroke()
        left, top, _, _ = banner
        space = min(box[0] for box in buttons.values()) - left - 22
        for i, line in enumerate(self.guidance()):
            ctx.select_font_face("sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL if i
                                 else cairo.FONT_WEIGHT_BOLD)
            size = 14 if i else 16
            ctx.set_font_size(size)
            extent = ctx.text_extents(line).x_advance
            if extent > space:
                ctx.set_font_size(max(1, size * space / extent))
            accent = (.05, .34, .31) if light else (1, .81, .26)
            ctx.set_source_rgb(*(ink if i else accent))
            ctx.move_to(left + 14, top + 26 + i * 22)
            ctx.show_text(line)
        ctx.set_font_size(14)
        for label, box in buttons.items():
            x, y, w, h = box
            ctx.set_source_rgb(*ink)
            ctx.rectangle(*box)
            ctx.stroke()
            ctx.move_to(x + (w - ctx.text_extents(label).x_advance) / 2, y + 25)
            ctx.show_text(label)


def main():
    global Gtk, Layer, Gdk, GLib, cairo
    import ctypes
    ctypes.CDLL("libgtk4-layer-shell.so.0", ctypes.RTLD_GLOBAL)
    import cairo
    import gi
    gi.require_version("Gtk4LayerShell", "1.0")
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as Layer

    if sys.argv[1:] == ["--check"]:
        # Check the display and bindings without creating any controls.
        return int(not Gdk.Display.get_default() or not Layer.is_supported())

    # Read commands and samples on the GLib loop.
    channel = sys.stdin.buffer.raw

    def send(packet):
        sys.stdout.buffer.write(packet + b"\n")
        sys.stdout.buffer.flush()

    options = json.loads(channel.readline(512))
    options.pop("monitor")  # On niri the verified cast identifies the display.
    display = Gdk.Display.get_default()
    style = Gtk.CssProvider()
    style.load_from_data(b"""
      window { background: transparent; box-shadow: none; }
      .panel { background: #102b30; color: white; padding: 6px 8px; border-radius: 12px; }
      .panel label { font-weight: bold; }
      .panel levelbar block.filled { background: #44bd96; }
      .panel levelbar block.empty { background: #698386; }
      .panel button { background: #315157; color: white; border: 0; padding: 5px 10px; }
      .light .panel { background: #f5f7f6; color: #172f30; box-shadow: inset 0 0 0 1px #819793; }
      .light .panel button { background: #dcebe7; color: #172f30; }
      .panel button.mark, .light .panel button.mark { background: #ffce42; color: #12282c; }
      .panel button.stop, .light .panel button.stop { background: #ad2525; color: white; }
      .panel button:hover, .light .panel button:hover { background: #217765; color: white; }
    """)
    Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    controls = Controls(send, **options)
    monitors = display.get_monitors()
    monitors.connect("items-changed", controls.rebuild)
    controls.rebuild(monitors)
    if not controls.panels:
        return
    loop = GLib.MainLoop()

    buffer = bytearray()

    def receive(*_):
        try:
            chunk = channel.read(65536)
            if not chunk:
                loop.quit()
                return False
            buffer.extend(chunk)
            if b"\n" not in chunk:
                return True
            while b"\n" in buffer:
                end = buffer.index(b"\n")
                update = json.loads(buffer[:end])
                del buffer[:end + 1]
                if "ping" in update:
                    if controls.panels:
                        send(b"pong")
                elif "theme" in update:
                    controls.theme(update["theme"] == "light")
                elif "linked" in update:
                    controls.linked = update["linked"]
                    for panel in controls.panels:
                        panel.mark_button.set_visible(controls.linked)
                elif "flush" in update:
                    controls.flush()
                elif "arm" in update:
                    controls.arm(None)
                elif "feedback" in update:
                    controls.notify(update["feedback"])
                elif "sample" in update:
                    controls.sample(update["size"], update["cursor"], update["sample"])
                    controls.microphone(update["level"], update["quiet"])
                else:
                    controls.confirm(update["output"], update["reply"])
            return True
        except (OSError, ValueError, KeyError):
            loop.quit()
            return False

    GLib.io_add_watch(channel.fileno(), GLib.IO_IN | GLib.IO_HUP, receive)
    send(b"ready")
    loop.run()


if __name__ == "__main__":
    sys.exit(main())
