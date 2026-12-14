"""Non-focusing niri Mark control. Only the recorder owns the other socket end."""
import json
import sys
import time

import pointer


def rectangle(start, end, frame):
    x, y = start
    u, v = end
    w, h = abs(u - x), abs(v - y)
    fw, fh = frame
    if min(w, h) < 40 or abs(w * fh - h * fw) > 8 * max(fw, fh):
        raise pointer.Refused("Shape differs. Drag the full area again.")
    return min(x, u), min(y, v), w, h


def position(rect, x, y):
    left, top, w, h = rect
    if not (left <= x < left + w and top <= y < top + h):
        raise pointer.Refused("Click inside the border or redraw.")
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
    def __init__(self, monitor, send, source, frame, tab, started):
        self.monitor, self.send = monitor, send
        self.source, self.frame, self.tab = source, frame, tab
        self.started = started
        self.saving_time = False
        self.mapping = self.surface = self.flash = None
        self.timer = self.clear = None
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
        GLib.timeout_add(500, self.clock)
        for text, callback in [("Mark", self.arm), ("Save time", self.save_time),
                               ("Stop & save", self.stop), ("↕", self.move)]:
            button = Gtk.Button(label=text)
            button.connect("clicked", lambda _, fn=callback: fn())
            if text == "Mark":
                button.add_css_class("mark")
            elif text == "Save time":
                button.set_tooltip_text("Save this moment and place the mark in replay")
            elif text == "Stop & save":
                button.add_css_class("stop")
            elif text == "↕":
                button.set_tooltip_text("Move to opposite corner")
            box.append(button)
        self.win.present()

    def clock(self):
        if not self.clear:
            seconds = max(0, int(time.time() - self.started / 1000))
            self.label.set_text(f"● {seconds // 60:02}:{seconds % 60:02}")
        return True

    def stop(self):
        self.win.set_sensitive(False)
        self.status("Stopping…")
        self.send(b"stop")

    def save_time(self):
        if not self.saving_time:
            self.saving_time = True
            self.status("Saving…")
            self.submit(time.time() * 1000)

    def submit(self, at, **point):
        self.send(json.dumps(dict(at=at, frame=self.frame, output=self.monitor.get_connector(),
                                  **point)).encode())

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

    def arm(self):
        if self.saving_time:
            return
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
        self.rect = self.mapping[1] if self.mapping else auto
        self.guide_top = self.bottom
        self.error = None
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
        self.restart_timer()

    def restart_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add_seconds(15, self.expire)

    def expire(self):
        self.timer = None
        self.close("Check Marks. Save unconfirmed." if self.flash else "Timed out. Press Mark again.")
        return False

    def begin(self, gesture, x, y):
        self.at = time.time() * 1000
        self.button = gesture.get_current_button()
        self.start = (x, y)
        self.action = self.hit(x, y)

    def update(self, gesture, dx, dy):
        if not self.rect and not self.action and self.button == 1:
            self.drag = (self.start, (self.start[0] + dx, self.start[1] + dy))
            self.canvas.queue_draw()

    def end(self, gesture, dx, dy):
        if not self.surface or self.flash:
            return
        x, y = self.start
        if self.button != 1:
            self.close()
            return
        if self.action:
            if self.hit(x + dx, y + dy) != self.action:
                return
            if self.action == "Cancel":
                self.close()
                return
            if self.action == "Move guide":
                self.guide_top = not self.guide_top
            elif self.action == "Redraw area":
                self.rect = self.mapping = self.error = None
            self.restart_timer()
            self.canvas.queue_draw()
            return
        try:
            state, _ = self.check()
            if state != self.state:
                raise pointer.Refused("Window changed. Press Mark again.")
            if not self.rect:
                self.drag = None
                try:
                    self.rect = rectangle(self.start, (x + dx, y + dy), self.frame)
                except pointer.Refused as exc:
                    self.error = str(exc)
                else:
                    self.mapping = state, self.rect
                    self.error = None
                self.restart_timer()
                self.canvas.queue_draw()
                return
            if max(abs(dx), abs(dy)) > 6 or time.time() * 1000 - self.at > 1000:
                raise pointer.Refused("Click once inside the border.")
            try:
                u, v = position(self.rect, x, y)
            except pointer.Refused as exc:
                self.error = str(exc)
                self.restart_timer()
                self.canvas.queue_draw()
                return
            self.flash = x, y
            # Swallow a second click while waiting for the recorder and showing the ring.
            self.restart_timer()
            self.canvas.queue_draw()
            self.submit(self.at, x=u, y=v)
        except pointer.Refused as exc:
            self.close(str(exc))
        except (OSError, KeyError, TypeError, ValueError):
            self.close("Check recording and shared app")

    def confirm(self, reply):
        if self.saving_time:
            self.saving_time = False
            self.status("Time saved" if reply == "t" else "Check Marks")
            return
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

    def guide(self, width, height):
        left = (width - 640) / 2
        top = 12 if self.guide_top else height - 76
        buttons = [("Cancel", 82), ("Move guide", 106)]
        if self.rect:
            buttons.append(("Redraw area", 118))
        right = left + 636
        boxes = {}
        for label, size in buttons:
            right -= size + 6
            boxes[label] = (right, top + 12, size, 40)
        return (left, top, 640, 64), boxes

    def hit(self, x, y):
        banner, buttons = self.guide(self.canvas.get_width(), self.canvas.get_height())
        for label, (left, top, w, h) in [*buttons.items(), ("guide", banner)]:
            if left <= x < left + w and top <= y < top + h:
                return label
        return None

    def guidance(self):
        if self.rect:
            return self.error or "Click the target to save a mark", "Wrong border? Choose Redraw area."
        instruction = ("Drag around the page, excluding the toolbar" if self.tab
                       else "Drag around the entire shared picture")
        return self.error or instruction, "These edges help place marks in the recording."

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
        if self.drag:
            return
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
        for i, line in enumerate(self.guidance()):
            ctx.select_font_face("sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_NORMAL if i
                                 else cairo.FONT_WEIGHT_BOLD)
            ctx.set_font_size(14 if i else 16)
            accent = (.05, .34, .31) if light else (1, .81, .26)
            ctx.set_source_rgb(*(ink if i else accent))
            ctx.move_to(left + 14, top + 26 + i * 22)
            ctx.show_text(line)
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

    # Read unbuffered lines so GLib sees each pending message.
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
      .panel button { background: #315157; color: white; border: 0; padding: 5px 10px; }
      .light .panel { background: #f5f7f6; color: #172f30; box-shadow: inset 0 0 0 1px #819793; }
      .light .panel button { background: #dcebe7; color: #172f30; }
      .panel button.mark, .light .panel button.mark { background: #ffce42; color: #12282c; }
      .panel button.stop, .light .panel button.stop { background: #ad2525; color: white; }
      .panel button:hover, .light .panel button:hover { background: #217765; color: white; }
    """)
    Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    panels = [Panel(monitor, send, **options) for monitor in display.get_monitors()]
    if not panels:
        return
    loop = GLib.MainLoop()

    def receive(*_):
        try:
            packet = channel.readline(512)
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
                    panel.close("Size changed. Press Mark again.")
            else:
                for panel in panels:
                    if panel.monitor.get_connector() == update["output"]:
                        panel.confirm(update["reply"])
            return True
        except OSError:
            loop.quit()
            return False

    GLib.io_add_watch(channel.fileno(), GLib.IO_IN | GLib.IO_HUP, receive)
    send(b"ready")
    loop.run()


if __name__ == "__main__":
    main()
