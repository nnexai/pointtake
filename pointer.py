"""Optional niri window marking. The shortcut runs only on explicit invocation."""
import json
import os
import select
import socket
import time

# The shortcut process timestamps the gesture before loading GTK.
PRESSED = time.time() * 1000


def niri(*queries):
    # Batch the small snapshot into one round trip. No event subscription.
    with socket.socket(socket.AF_UNIX) as ipc:
        ipc.settimeout(.5)
        ipc.connect(os.environ["NIRI_SOCKET"])
        ipc.sendall(b"".join(json.dumps(q).encode() + b"\n" for q in queries))
        with ipc.makefile("rb") as replies:
            return [json.loads(replies.readline())["Ok"][q] for q in queries]


def available():
    # Require an idle compositor before opening the chooser. Don't guess which
    # stream belongs to this recording if another cast is already running.
    try:
        return bool(os.environ.get("NIRI_SOCKET")) and not niri("Casts")[0]
    except (OSError, ValueError, TypeError, KeyError):
        return False


def target(casts):
    cast, = casts
    if cast["kind"] != "PipeWire" or cast["is_dynamic_target"] or not cast["is_active"]:
        raise ValueError
    return [cast["stream_id"], cast["target"]["Window"]["id"]]


def geometry(window, output, frame):
    layout = window["layout"]
    w, h = layout["window_size"]
    logical = output["logical"]
    if w <= 0 or h <= 0 or not window["is_focused"]:
        raise ValueError
    if window["is_floating"]:
        x, y = layout["tile_pos_in_workspace_view"]
        dx, dy = layout["window_offset_in_tile"]
        x, y = x + dx, y + dy
    elif (w, h) == (logical["width"], logical["height"]):
        # niri has no viewport-relative position for scrolling tiles.
        x = y = 0
    else:
        raise ValueError
    # Allow encoder rounding, but reject different aspect ratios (popups,
    # client shadows, changed source). Both input and layout use logical px.
    fw, fh = frame
    if abs(fw * h - fh * w) > 2 * max(w, h):
        raise ValueError
    return output["name"], x, y, w, h


def focused(source, frame):
    window, output, overview, casts = niri("FocusedWindow", "FocusedOutput", "OverviewState", "Casts")
    if not window or window["id"] != source[1] or overview["is_open"] or target(casts) != source:
        raise ValueError
    return geometry(window, output, frame)


def serve(handler, path, frame):
    """Relay one-shot gestures to this recording until its fetch disconnects."""
    if (not isinstance(frame, list) or len(frame) != 2
            or not all(type(v) is int and 0 < v <= 16384 for v in frame)):
        raise ValueError
    try:
        source = target(niri("Casts")[0])
    except (KeyError, TypeError, OSError) as exc:
        raise ValueError from exc

    def send(data):
        handler.wfile.write(json.dumps(data).encode() + b"\n")

    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        try:
            listener.listen(1)
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson")
            handler.end_headers()
            send({"ready": True})
            while True:
                ready, _, _ = select.select([listener, handler.connection], [], [])
                if handler.connection in ready:
                    return
                with listener.accept()[0] as client:
                    client.settimeout(1)
                    try:
                        client.sendall(json.dumps([source, frame]).encode() + b"\n")
                        event = json.loads(client.makefile("rb").readline(512))
                        if (not isinstance(event, dict) or set(event) != {"at", "x", "y"}
                                or not all(type(v) in (float, int) for v in event.values())
                                or not 0 <= event["x"] < 1 or not 0 <= event["y"] < 1
                                or not 0 <= time.time() * 1000 - event["at"] < 1000):
                            continue
                        if select.select([handler.connection], [], [], 0)[0]:
                            return
                        send(event)
                        client.sendall(b"ok")
                    except (OSError, ValueError):
                        continue
        finally:
            path.unlink(missing_ok=True)


def mark(path):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(1)
        client.connect(str(path))
        source, frame = json.loads(client.makefile("rb").readline(512))
        bounds = focused(source, frame)

        def submit(x, y):
            if focused(source, frame) != bounds or time.time() * 1000 - PRESSED > 850:
                return False
            event = {"at": PRESSED, "x": x, "y": y}
            client.sendall(json.dumps(event).encode() + b"\n")
            return client.recv(2) == b"ok"

        return overlay(bounds, submit)


def overlay(bounds, submit):
    # Load layer-shell before GTK. Never map a regular (focusable) window.
    import ctypes
    ctypes.CDLL("libgtk4-layer-shell.so.0", ctypes.RTLD_GLOBAL)
    import cairo
    import gi
    gi.require_version("Gtk4LayerShell", "1.0")
    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as Layer

    name, left, top, w, h = bounds
    display = Gdk.Display.get_default()
    monitor, = [m for m in display.get_monitors() if m.get_connector() == name]
    win = Gtk.Window()
    Layer.init_for_window(win)
    if not Layer.is_layer_window(win):
        return False
    Layer.set_namespace(win, "pointtake")
    Layer.set_layer(win, Layer.Layer.OVERLAY)
    Layer.set_keyboard_mode(win, Layer.KeyboardMode.NONE)
    Layer.set_monitor(win, monitor)
    Layer.set_exclusive_zone(win, -1)
    for edge, margin in [(Layer.Edge.TOP, top), (Layer.Edge.LEFT, left)]:
        Layer.set_anchor(win, edge, True)
        Layer.set_margin(win, edge, round(margin))
    win.set_size_request(w, h)
    style = Gtk.CssProvider()
    # GTK can skip committing a completely transparent, empty surface.
    style.load_from_data(b"window {background: rgba(0,0,0,0.004); box-shadow: none;}")
    Gtk.StyleContext.add_provider_for_display(display, style, Gtk.STYLE_PROVIDER_PRIORITY_USER)
    loop = GLib.MainLoop()
    ring = Gtk.DrawingArea()
    win.set_child(ring)
    accepted = False

    def enter(controller, x, y):
        nonlocal accepted
        controller.disconnect(on_enter)
        win.get_surface().set_input_region(cairo.Region())
        display.flush()
        if win.get_width() != w or win.get_height() != h or not (0 <= x < w and 0 <= y < h):
            loop.quit()
            return
        try:
            accepted = submit(x / w, y / h)
        except (OSError, ValueError, KeyError, TypeError):
            pass
        if not accepted:
            loop.quit()
            return

        def draw(area, ctx, width, height):
            for stroke, rgb in [(7, (.08, .11, .13)), (4, (1, .79, .16))]:
                ctx.arc(x, y, 17, 0, 6.284)
                ctx.set_line_width(stroke)
                ctx.set_source_rgb(*rgb)
                ctx.stroke()

        ring.set_draw_func(draw)
        GLib.timeout_add(420, loop.quit)

    motion = Gtk.EventControllerMotion()
    on_enter = motion.connect("enter", enter)
    win.add_controller(motion)
    GLib.timeout_add(900, loop.quit)
    win.present()
    loop.run()
    win.destroy()
    return accepted


if __name__ == "__main__":
    from pathlib import Path
    os.environ["GDK_BACKEND"] = "wayland"
    os.environ["GSK_RENDERER"] = "cairo"
    root = Path(os.environ.get("POINTTAKE_HOME", Path.home() / ".local/share/pointtake"))
    try:
        if mark(root / "pointer.sock"):
            raise SystemExit(0)
    except (OSError, ValueError, KeyError, TypeError, ImportError):
        pass
    raise SystemExit("Cannot mark here. Focus the shared full-screen window or click the preview.")
