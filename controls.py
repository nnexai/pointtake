"""Non-focusing niri Mark control. Only the recorder owns the other socket end."""
import base64
import json
import sys
import time
from dataclasses import dataclass

import pointer

PADDING = 16
GUIDE_HEIGHT = 72


def fit_picture(frame, width, height):
    """Fit the entire shared frame below the guide, preserving its aspect."""
    w, h = frame
    scale = min((width - 2 * PADDING) / w, (height - 2 * PADDING - GUIDE_HEIGHT) / h)
    if scale <= 0:
        raise pointer.Refused("Display too small. Use Save time.")
    w, h = w * scale, h * scale
    return (width - w) / 2, (height + GUIDE_HEIGHT - h) / 2, w, h


def decode_picture(jpeg, frame):
    data = GLib.Bytes.new(base64.b64decode(jpeg, validate=True))
    image = Gdk.Texture.new_from_bytes(data)
    if [image.get_width(), image.get_height()] != frame:
        raise ValueError
    return image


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


def snapshot(source, frame, anchor):
    """Use verified desktop bounds or show the recording itself on one display."""
    screen = source and isinstance(source[1], str)
    queries = ["Outputs", "OverviewState"]
    if source and not screen:
        queries.extend(["Workspaces", "Windows"])
    if source:
        queries.append("Casts")
    outputs, overview, *rest = pointer.niri(*queries)
    if overview["is_open"]:
        raise pointer.Refused("Close overview and try again.")
    if source and pointer.target(rest.pop()) != source:
        raise pointer.Refused("Sharing changed. Check the preview.")
    if screen:
        name = source[1]
        logical = outputs[name]["logical"]
        w, h = logical["width"], logical["height"]
        # A cropped display can still be marked on a single shared frame.
        fits = abs(w * frame[1] - h * frame[0]) <= 2 * max(w, h)
        return name, Target(logical, bounds=(0, 0, w, h) if fits else None)

    if source:
        spaces, windows = rest
        # The active window on another display need not have keyboard focus.
        window = next((w for w in windows if w["id"] == source[1]), None)
        if not window:
            raise pointer.Refused("Shared window closed.")
        for space in spaces:
            if (space["is_active"] and space["active_window_id"] == window["id"]
                    and space["id"] == window["workspace_id"] and space["output"]):
                name = space["output"]
                output = outputs[name]
                identity = (window["id"], space["id"], window["layout"])
                target = Target(output["logical"], identity)
                try:
                    target.bounds = pointer.window_bounds(window, output, frame)[1:]
                except pointer.UnknownBounds:
                    pass  # Tiled positions are usually absent. Use the actual frame.
                return name, target

    # A tab, hidden window or ambiguous cast can still be marked accurately.
    # No need to inspect titles or guess which app is underneath the bar.
    return anchor, Target(outputs[anchor]["logical"])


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

    def __init__(self, send, source, frame, live, started):
        self.send, self.source, self.frame = send, source, frame
        self.live, self.started = live, started
        self.panels = []
        self.light = self.stopping = False
        self.armed = False
        self.pending = self.feedback = self.timer = None
        self.serial = 0
        self.preview = self.refresh = self.requested = None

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
        self.close("Size changed. Press Mark again.")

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
        self.stop_preview()
        self.pending = name, bool(point)
        self.restart_timer()
        self.send(json.dumps(dict(at=at, frame=self.frame, output=name, **point)).encode())

    def confirm(self, name, reply):
        if not self.pending or name != self.pending[0]:
            return
        _, spatial = self.pending
        self.pending = None
        if reply == "p" and spatial:
            message = "Mark saved"
        elif reply == "t":
            message = "Time saved. Place in replay." if spatial else "Time saved"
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
        self.stop_preview()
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
            self.anchor = anchor
            name, target = snapshot(self.source, self.frame, anchor)
            names = {panel.name for panel in self.panels}
            if None in names or len(names) != len(self.panels) or name not in names:
                raise pointer.Refused("Check displays and press Mark again.")
            self.destination = name
            self.armed = True
            for panel in self.panels:
                panel.show(target if panel.name == name else None)
                if panel.name == name and not target.bounds:
                    self.preview = panel
            self.restart_timer()
            if self.preview:
                self.request_picture()
        except pointer.Refused as exc:
            self.close(str(exc))
        except (OSError, KeyError, TypeError, ValueError, RuntimeError):
            self.close("Check niri and active share")

    def stop_preview(self):
        if self.refresh:
            GLib.source_remove(self.refresh)
        self.preview = self.refresh = self.requested = None

    def request_picture(self):
        self.serial += 1
        self.requested = self.serial
        self.refresh = GLib.timeout_add(2000, self.unavailable)
        self.send(json.dumps({"preview": self.serial}).encode())
        return False

    def unavailable(self):
        self.refresh = None
        self.close("Preview unavailable. Use Save time.")
        return False

    def picture(self, serial, jpeg):
        panel = self.preview
        if not panel or serial != self.requested:
            return  # Cancel, resize, a new Mark or a click beat the frame.
        GLib.source_remove(self.refresh)
        self.requested = self.refresh = None
        logical = panel.target.logical
        try:
            image = decode_picture(jpeg, self.frame)
            panel.rect = fit_picture(self.frame, logical["width"], logical["height"])
        except (ValueError, GLib.Error):
            self.unavailable()
            return
        panel.surface.add_css_class("preview")
        panel.picture.set_paintable(image)
        panel.canvas.queue_draw()
        # One outstanding request. Never repeat a potentially recursive screen.
        if self.live:
            self.refresh = GLib.timeout_add(85, self.request_picture)


class Panel:
    def __init__(self, monitor, controls):
        self.monitor, self.controls = monitor, controls
        self.handlers = [monitor.connect("notify::" + prop, controls.changed)
                         for prop in ("connector", "geometry", "scale-factor", "scale")]
        self.clear = self.surface = None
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
        self.clock()
        self.clock_id = GLib.timeout_add(500, self.clock)
        for text, callback in [("Mark", lambda: controls.arm(self.name)), ("Save time", self.save_time),
                               ("Stop & save", controls.stop), ("↕", self.move)]:
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _, fn=callback: fn())
            if text == "Mark":
                button.add_css_class("mark")
                button.set_tooltip_text("Click a target in the shared picture")
            elif text == "Save time":
                button.set_tooltip_text("Save this moment and place the mark in replay")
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
            self.label.set_text(f"● {seconds // 60:02}:{seconds % 60:02}")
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
            surface, self.surface = self.surface, None
            surface.destroy()
            self.picture = None
            self.win.get_child().set_opacity(1)

    def show(self, target):
        self.target = target
        self.rect = target.bounds if target else None
        self.preview = bool(target and not self.rect)
        self.guide_top = self.preview or self.bottom
        self.error = self.picture = self.flash = None
        self.surface = layer(self.monitor)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.RIGHT, Layer.Edge.BOTTOM):
            Layer.set_anchor(self.surface, edge, True)
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_draw_func(self.draw)
        self.canvas.set_cursor_from_name("crosshair" if target else "default")
        if self.preview:
            self.picture = Gtk.Picture(can_shrink=True, can_target=False)
            self.picture.set_margin_top(PADDING + GUIDE_HEIGHT)
            self.picture.set_margin_start(PADDING)
            self.picture.set_margin_end(PADDING)
            self.picture.set_margin_bottom(PADDING)
            overlay = Gtk.Overlay()
            overlay.set_child(self.picture)
            overlay.add_overlay(self.canvas)
            self.surface.set_child(overlay)
        else:
            self.surface.set_child(self.canvas)
        self.gesture = Gtk.GestureDrag()
        self.gesture.set_button(0)
        self.gesture.connect("drag-begin", self.begin)
        self.gesture.connect("drag-update", self.update)
        self.gesture.connect("drag-end", self.end)
        self.canvas.add_controller(self.gesture)
        self.surface.present()
        # Keep the bar mapped. GTK can skip a fully transparent frame and
        # leave the old buttons visible, so commit one alpha step instead.
        self.win.get_child().set_opacity(1 / 255)

    def active(self, gesture):
        return (self.surface and gesture is self.gesture and self.controls.armed
                and not self.controls.pending and not self.controls.feedback)

    def begin(self, gesture, x, y):
        if not self.active(gesture):
            return
        self.at = time.time() * 1000
        self.button = gesture.get_current_button()
        self.start = (x, y)
        self.action = self.hit(x, y)
        self.initial_rect = self.rect
        self.moved = False

    def update(self, gesture, dx, dy):
        if not self.active(gesture):
            return
        if max(abs(dx), abs(dy)) > 6:
            self.moved = True

    def end(self, gesture, dx, dy):
        if not self.active(gesture):
            return
        controls = self.controls
        x, y = self.start
        if self.button != 1:
            controls.close()
            return
        if self.action:
            if self.hit(x + dx, y + dy) != self.action:
                return
            if self.action == "Cancel":
                controls.close()
                return
            if self.action == "Move guide":
                self.guide_top = not self.guide_top
            controls.restart_timer()
            self.canvas.queue_draw()
            return
        if not self.target or not self.initial_rect or self.initial_rect != self.rect:
            return  # Shield other displays and ignore clicks before a frame arrives.
        try:
            name, current = snapshot(controls.source, controls.frame, controls.anchor)
            width, height = self.canvas.get_width(), self.canvas.get_height()
            if (name != self.name or current != self.target or width != current.logical["width"]
                    or height != current.logical["height"]):
                raise pointer.Refused("Picture changed. Press Mark again.")
            if self.moved or max(abs(dx), abs(dy)) > 6 or time.time() * 1000 - self.at > 1000:
                raise pointer.Refused("Click once inside the border.")
            try:
                position(self.rect, x + dx, y + dy)
                u, v = position(self.rect, x, y)
            except pointer.Refused as exc:
                self.error = str(exc)
                controls.restart_timer()
                self.canvas.queue_draw()
                return
            self.flash = x, y
            controls.submit(self.name, self.at, x=u, y=v)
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
        if self.rect and not self.preview:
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
        if self.preview and not self.rect:
            return "Loading the shared picture…", "Right-click anywhere to cancel"
        if self.preview:
            detail = "Live preview" if self.controls.live else "Snapshot"
        else:
            detail = f"Shared on {self.name}"
        return self.error or "Click the target to save a mark", detail + " · Right-click to cancel"

    def draw(self, area, ctx, width, height):
        saving = self.controls.pending or self.controls.feedback
        ctx.set_source_rgba(0, 0, 0, .004 if saving or self.preview else .15)
        ctx.paint()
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

    # Read chunks on the GLib loop. Image messages span many pipe writes.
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
      /* With an opaque, full-display surface niri can stop delivering
         frame callbacks to the shared app underneath the guide. */
      window.preview { background: rgba(10, 22, 25, .98); }
      .panel { background: #102b30; color: white; padding: 6px 8px; border-radius: 12px; }
      .panel label { font-weight: bold; }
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
                return True  # Don't rescan a partial image on every pipe read.
            while b"\n" in buffer:
                end = buffer.index(b"\n")
                update = json.loads(buffer[:end])
                del buffer[:end + 1]
                if "theme" in update:
                    controls.theme(update["theme"] == "light")
                elif "frame" in update:
                    controls.frame = update["frame"]
                    controls.changed()
                elif "preview" in update:
                    controls.picture(update["preview"], update["jpeg"])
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
    main()
