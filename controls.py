"""Non-focusing niri Mark control. Only the recorder owns the other socket end."""
import json
import socket
import time

import pointer


def rectangle(start, end, frame):
    x, y = start
    u, v = end
    w, h = abs(u - x), abs(v - y)
    fw, fh = frame
    if min(w, h) < 40 or abs(w * fh - h * fw) > 8 * max(fw, fh):
        raise pointer.Refused("Shape differs from recording. Align all edges.")
    return min(x, u), min(y, v), w, h


def position(rect, x, y):
    left, top, w, h = rect
    if not (left <= x < left + w and top <= y < top + h):
        raise pointer.Refused("Outside border. Align again.")
    return (x - left) / w, (y - top) / h


def snapshot(name, source, frame):
    window, output, overview, casts = pointer.niri("FocusedWindow", "FocusedOutput", "OverviewState", "Casts")
    if not output or output["name"] != name or overview["is_open"]:
        raise pointer.Refused("Focus the shared app on this display.")
    if source and pointer.target(casts) != source:
        raise pointer.Refused("Sharing changed. Check the preview.")
    logical = output["logical"]
    if source and isinstance(source[1], str):
        if name != source[1]:
            raise pointer.Refused("Use Mark on the shared display.")
        return logical, rectangle((0, 0), (logical["width"], logical["height"]), frame)
    if not window or (source and window["id"] != source[1]):
        raise pointer.Refused("Focus the shared window first.")
    # Scrolling offsets and tab content bounds are not in niri IPC. Require
    # a visible user alignment for those, and show it again before each click.
    bounds = None
    if source:
        try:
            bounds = pointer.geometry(window, output, frame)[1:]
        except pointer.UnknownBounds:
            pass
    return (window["id"], window["workspace_id"], window["layout"], logical), bounds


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


class Panel:
    def __init__(self, monitor, channel, source, frame, tab):
        self.monitor, self.channel = monitor, channel
        self.source, self.frame, self.tab = source, frame, tab
        self.mapping = self.surface = self.flash = None
        self.timer = self.clear = None
        self.win = layer(monitor)
        Layer.set_anchor(self.win, Layer.Edge.RIGHT, True)
        Layer.set_margin(self.win, Layer.Edge.RIGHT, 14)
        self.bottom = False
        self.move()
        box = Gtk.Box(spacing=5)
        box.add_css_class("panel")
        self.win.set_child(box)
        self.label = Gtk.Label(label="● REC")
        box.append(self.label)
        for text, callback in [("Mark", self.arm), ("Align", lambda: self.arm(True)), ("↕", self.move)]:
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _, fn=callback: fn())
            if text == "Mark":
                button.add_css_class("mark")
            if text == "↕":
                button.set_tooltip_text("Move to opposite corner")
            box.append(button)
        self.win.present()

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
            self.label.set_text("● REC")
            self.clear = None
            return False

        self.clear = GLib.timeout_add(3500, reset)

    def close(self, text="Cancelled"):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.surface:
            self.surface.destroy()
            self.surface = None
        self.win.set_visible(True)
        self.status(text)

    def check(self):
        state, bounds = snapshot(self.monitor.get_connector(), self.source, self.frame)
        if self.mapping and self.mapping[0] != state:
            self.mapping = None
        return state, bounds

    def arm(self, align=False):
        if self.surface:
            self.close()
        try:
            self.state, auto = self.check()
        except pointer.Refused as exc:
            self.status(str(exc))
            return
        except (OSError, KeyError, TypeError, ValueError):
            self.status("Check niri and active share")
            return
        self.rect = None if align else (self.mapping[1] if self.mapping else auto)
        self.drag = self.flash = None
        self.confirmed = False
        self.surface = layer(self.monitor)
        for edge in (Layer.Edge.LEFT, Layer.Edge.TOP, Layer.Edge.RIGHT, Layer.Edge.BOTTOM):
            Layer.set_anchor(self.surface, edge, True)
        self.canvas = Gtk.DrawingArea()
        self.canvas.set_draw_func(self.draw)
        self.canvas.set_cursor_from_name("crosshair")
        self.surface.set_child(self.canvas)
        gesture = Gtk.GestureDrag()
        gesture.set_button(0)
        gesture.connect("drag-begin", self.begin)
        gesture.connect("drag-update", self.update)
        gesture.connect("drag-end", self.end)
        self.canvas.add_controller(gesture)
        self.win.set_visible(False)
        self.surface.present()
        self.timer = GLib.timeout_add_seconds(15, self.expire)

    def expire(self):
        self.timer = None
        self.close("Timed out. Press Mark again.")
        return False

    def begin(self, gesture, x, y):
        self.at = time.time() * 1000
        self.button = gesture.get_current_button()
        self.start = (x, y)

    def update(self, gesture, dx, dy):
        if not self.rect:
            self.drag = (self.start, (self.start[0] + dx, self.start[1] + dy))
            self.canvas.queue_draw()

    def end(self, gesture, dx, dy):
        if not self.surface or self.flash:
            return
        x, y = self.start
        if self.button != 1 or self.cancel_box(x, y):
            self.close()
            return
        try:
            state, _ = self.check()
            if state != self.state:
                raise pointer.Refused("Window changed. Align again.")
            if not self.rect:
                self.rect = rectangle(self.start, (x + dx, y + dy), self.frame)
                self.mapping = state, self.rect
                self.drag = None
                self.canvas.queue_draw()
                return
            if max(abs(dx), abs(dy)) > 6 or time.time() * 1000 - self.at > 1000:
                raise pointer.Refused("Click once inside the border.")
            u, v = position(self.rect, x, y)
            self.flash = x, y
            self.surface.get_surface().set_input_region(cairo.Region())
            self.surface.get_display().flush()
            self.channel.send(json.dumps(dict(at=self.at, x=u, y=v, frame=self.frame,
                                              output=self.monitor.get_connector())).encode())
        except pointer.Refused as exc:
            self.close(str(exc))
        except (OSError, KeyError, TypeError, ValueError):
            self.close("Check recording and shared app")

    def confirm(self, reply):
        if not self.flash or not self.surface:
            return
        if reply != "p":
            self.close("Time saved. Place in replay." if reply == "t" else "Check Marks. Save unconfirmed.")
            return
        self.confirmed = True
        self.canvas.queue_draw()
        GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(500, self.saved)

    def saved(self):
        self.timer = None
        self.close("Mark saved")
        return False

    def cancel_box(self, x, y):
        top = 12 if self.bottom else self.canvas.get_height() - 52
        return self.canvas.get_width() / 2 + 150 <= x <= self.canvas.get_width() / 2 + 225 and top <= y <= top + 40

    def draw(self, area, ctx, width, height):
        ctx.set_source_rgba(0, 0, 0, .004 if self.flash else .15)
        ctx.paint()
        if self.flash:
            if not self.confirmed:
                return
            for stroke, rgb in [(8, (.05, .1, .12)), (4, (1, .8, .15))]:
                ctx.arc(*self.flash, 18, 0, 6.284)
                ctx.set_line_width(stroke)
                ctx.set_source_rgb(*rgb)
                ctx.stroke()
            return
        if self.rect or self.drag:
            if self.rect:
                x, y, w, h = self.rect
            else:
                (x, y), (u, v) = self.drag
                w, h = u - x, v - y
            ctx.set_line_width(3)
            ctx.set_source_rgb(1, .8, .15)
            ctx.rectangle(x, y, w, h)
            ctx.stroke()
        message = ("Check border, then click the target" if self.rect else
                   "Drag around tab content (exclude toolbar)" if self.tab else
                   "Drag around the entire shared picture")
        ctx.set_source_rgb(.05, .15, .16)
        top = 12 if self.bottom else height - 52
        ctx.rectangle(width / 2 - 225, top, 450, 40)
        ctx.fill()
        ctx.set_font_size(15)
        ctx.set_source_rgb(1, 1, 1)
        ctx.move_to(width / 2 - 212, top + 25)
        ctx.show_text(message)
        ctx.set_source_rgb(1, .8, .15)
        ctx.move_to(width / 2 + 158, top + 25)
        ctx.show_text("Cancel")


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

    channel = socket.socket(fileno=0)
    options = json.loads(channel.recv(512))
    display = Gdk.Display.get_default()
    style = Gtk.CssProvider()
    style.load_from_data(b"""
      window { background: transparent; box-shadow: none; }
      .panel { background: #102b30; color: white; padding: 6px 8px; border-radius: 12px; }
      .panel label { font-weight: bold; }
      .panel button { background: #315157; color: white; border: 0; padding: 5px 10px; }
      .light .panel { background: #f5f7f6; color: #172f30; box-shadow: inset 0 0 0 1px #819793; }
      .light .panel button { background: #dcebe7; color: #172f30; }
      .panel button.mark, .light .panel button.mark { background: #ffce42; color: #12282c; }
      .panel button:hover, .light .panel button:hover { background: #217765; color: white; }
    """)
    Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    panels = [Panel(monitor, channel, **options) for monitor in display.get_monitors()]
    if not panels:
        return
    loop = GLib.MainLoop()

    def receive(*_):
        try:
            packet = channel.recv(512)
            if not packet:
                loop.quit()
                return False
            update = json.loads(packet)
            if "theme" in update:
                for panel in panels:
                    if update["theme"] == "light":
                        panel.win.add_css_class("light")
                    else:
                        panel.win.remove_css_class("light")
            elif "frame" in update:
                frame = update["frame"]
                for panel in panels:
                    panel.frame, panel.mapping = frame, None
                    panel.close("Size changed. Align again.")
            else:
                for panel in panels:
                    if panel.monitor.get_connector() == update["output"]:
                        panel.confirm(update["reply"])
            return True
        except OSError:
            loop.quit()
            return False

    GLib.io_add_watch(channel.fileno(), GLib.IO_IN | GLib.IO_HUP, receive)
    channel.send(b"ready")
    loop.run()


if __name__ == "__main__":
    main()
