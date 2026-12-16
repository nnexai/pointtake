"""Recording-scoped desktop controls and one-shot shortcut helper."""
import base64
import json
import os
import re
import secrets
import select
import subprocess
import shutil
import socket
import sys
import threading
import time
from pathlib import Path
from queue import Empty, Queue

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


def binding(config, layout):
    # Recognize the documented single-line launcher only. Never return config text.
    match = re.search(
        r'(?mi)^\s*((?:(?:Mod|Super|Ctrl|Alt|Shift)\+)+[a-z0-9]+)\s+'
        r'(?:repeat=false\s+)?\{\s*spawn "sh" "-c" "exec ~/\.local/bin/pointtake --mark";\s*\}', config)
    if not match:
        return 'Bind pointtake --mark in niri (see setup)'
    keys = match[1]
    if not re.search(r'(?m)^\s*mod-key\s', config):
        keys = re.sub(r'(?i)^Mod\+', 'Super+', keys)
    if keys.upper().endswith('+M'):
        if layout in ('English (Colemak-DH ISO)', 'English (Colemak-DH)'):
            keys += ' (physical H on Colemak-DH)'
        elif layout == 'English (US)':
            keys += ' (physical M on US)'
    return keys


def instructions():
    if sys.platform == "darwin":
        return 'Run pointtake --mark-time from Shortcuts to place a mark later.'
    if not os.environ.get('NIRI_SOCKET'):
        return ''
    config = Path(os.environ.get('XDG_CONFIG_HOME', Path.home() / '.config')) / 'niri/config.kdl'
    try:
        layouts, = niri('KeyboardLayouts')
        hint = binding(config.read_text(), layouts['names'][layouts['current_idx']])
        if not shutil.which("notify-send"):
            hint += " · Install notify-send for feedback"
        return hint
    except (OSError, KeyError, ValueError, TypeError, IndexError):
        return 'Check your niri binding for pointtake --mark'


class UnknownBounds(ValueError):
    """Direct pointing is unavailable. Use a preview or save only the time."""


class TimeSaved(Exception):
    """The recorder saved a timestamp without a position."""


class Refused(ValueError):
    """The selected target is no longer safe to mark."""


def target(casts):
    cast, = casts
    if cast["kind"] != "PipeWire" or cast["is_dynamic_target"] or not cast["is_active"]:
        raise ValueError
    if "Output" in cast["target"]:
        return [cast["stream_id"], cast["target"]["Output"]["name"]]
    return [cast["stream_id"], cast["target"]["Window"]["id"]]


def geometry(window, output, frame):
    if not window["is_focused"]:
        raise ValueError
    return window_bounds(window, output, frame)


def window_bounds(window, output, frame):
    """Caller verifies focus (shortcut) or workspace visibility (bar)."""
    layout = window["layout"]
    w, h = layout["window_size"]
    logical = output["logical"]
    if w <= 0 or h <= 0:
        raise ValueError
    if layout.get("tile_pos_in_workspace_view") is not None:
        x, y = layout["tile_pos_in_workspace_view"]
        dx, dy = layout["window_offset_in_tile"]
        x, y = x + dx, y + dy
    elif (w, h) == (logical["width"], logical["height"]):
        # A screen-sized window has no room for an offset.
        x = y = 0
    else:
        raise UnknownBounds("Tile position unavailable.")
    if x < 0 or y < 0 or x + w > logical["width"] or y + h > logical["height"]:
        raise UnknownBounds("Window extends beyond the display.")
    # Allow encoder rounding, but reject different aspect ratios (popups,
    # client shadows, changed source). Both input and layout use logical px.
    fw, fh = frame
    if abs(fw * h - fh * w) > 2 * max(w, h):
        raise UnknownBounds("Picture bounds differ.")
    return output["name"], x, y, w, h


def focused(source, frame):
    window, output, overview, casts = niri("FocusedWindow", "FocusedOutput", "OverviewState", "Casts")
    if overview["is_open"] or target(casts) != source:
        raise Refused("Close overview and check the shared source.")
    if isinstance(source[1], str):
        if not output or output["name"] != source[1]:
            raise Refused("Focus the shared display.")
        logical = output["logical"]
        w, h = logical["width"], logical["height"]
        if abs(frame[0] * h - frame[1] * w) > 2 * max(w, h):
            raise UnknownBounds("Display bounds differ.")
        return output["name"], 0, 0, w, h
    if not window or window["id"] != source[1]:
        raise Refused("Focus the window you shared and try again.")
    return geometry(window, output, frame)


# Only acknowledge a shortcut after the recorder has validated and saved it.
pending = {}
panels = {}


def valid_frame(frame):
    return (isinstance(frame, list) and len(frame) == 2
            and all(type(v) is int and 0 < v <= 16384 for v in frame))


def set_theme(take, theme):
    if theme not in ("light", "dark"):
        raise ValueError
    panel = panels.get(take)
    if panel:
        panel.send(json.dumps({"theme": theme}).encode())


def resize(take, frame):
    if not valid_frame(frame):
        raise ValueError
    panel = panels.get(take)
    if panel:
        panel.send(json.dumps({"frame": frame}).encode())


def preview(take, serial, data):
    """Only answer a frame request from the current recording's own bar."""
    panel = panels.get(take)
    if not panel or panel.requested != serial:
        return
    panel.requested = None
    panel.send(json.dumps({"preview": serial, "jpeg": base64.b64encode(data).decode("ascii")}).encode())


class PanelProcess:
    """One line per message on both desktops. No global input or capture hook."""

    def __init__(self, options):
        self.requested = None
        self.writer = threading.Lock()
        if sys.platform == "darwin":
            command = [Path(__file__).with_name("pointtake-mark")]
            env = None
        else:
            command = ["/usr/bin/python3", Path(__file__).with_name("controls.py")]
            env = dict(os.environ, GDK_BACKEND="wayland", GSK_RENDERER="cairo")
        # No read-ahead: select must see a stop queued immediately after a mark.
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, bufsize=0)
        try:
            self.send(json.dumps(options).encode())
        except OSError:
            self.close()
            raise

    def fileno(self):
        return self.process.stdout.fileno()

    def send(self, packet):
        # Preview frames exceed PIPE_BUF. Never interleave a theme, resize or
        # acknowledgement with an in-flight image from a different thread.
        with self.writer:
            data = memoryview(packet + b"\n")
            while data:
                written = self.process.stdin.write(data)
                if not written:
                    raise BrokenPipeError
                data = data[written:]

    def read(self):
        return self.process.stdout.readline(512).rstrip(b"\n")

    def close(self):
        self.process.stdin.close()
        self.process.stdout.close()
        try:
            self.process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def relay(event, send, spatial):
    if (not isinstance(event, dict) or set(event) not in ({"at"}, {"at", "x", "y"})
            or not all(type(v) in (float, int) for v in event.values())
            or ("x" in event and not (spatial and 0 <= event["x"] < 1 and 0 <= event["y"] < 1))
            or not 0 <= time.time() * 1000 - event["at"] < 1200):
        return b"?"
    token = secrets.token_hex(16)
    ack = pending[token] = Queue()
    try:
        send(dict(event, token=token))
        return ack.get(timeout=1.5)
    except Empty:
        return b"?"
    finally:
        pending.pop(token, None)


def serve(handler, path, request, take=None):
    if not isinstance(request, dict) or type(request.get("locate")) is not bool:
        raise ValueError
    frame = request.get("frame")
    started = request.get("started", int(time.time() * 1000))
    if not valid_frame(frame) or type(started) is not int or not 0 <= started < 2**53:
        raise ValueError
    source = None
    if request["locate"]:
        try:
            source = target(niri("Casts")[0])
        except (ValueError, KeyError, TypeError, OSError):
            pass

    def send(data):
        handler.wfile.write(json.dumps(data).encode() + b"\n")

    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        panel = None
        try:
            listener.listen(1)
            handler.send_response(200)
            handler.send_header("Content-Type", "application/x-ndjson")
            handler.end_headers()
            monitor = sys.platform == "darwin" and request.get("monitor") is True
            mode = "screen" if monitor or (source and isinstance(source[1], str)) else (
                "window" if source else "preview")
            send({"ready": mode})
            if take and (sys.platform == "darwin" or
                         (os.environ.get("WAYLAND_DISPLAY") and os.environ.get("NIRI_SOCKET"))):
                try:
                    live = (isinstance(source[1], int) if source else
                            request.get("tab") is True or request.get("window") is True)
                    panel = PanelProcess(dict(source=source, frame=frame, live=live,
                                              monitor=monitor, started=started))
                    panels[take] = panel
                except OSError:
                    send({"panel": False})
            elif take:
                send({"panel": False})
            while True:
                watch = [listener, handler.connection]
                if panel:
                    watch.append(panel)
                ready, _, _ = select.select(watch, [], [])
                if handler.connection in ready:
                    return
                if panel in ready:
                    try:
                        packet = panel.read()
                        if not packet:
                            raise ConnectionError
                        if packet == b"ready":
                            send({"panel": True})
                            continue
                        if packet == b"stop":
                            send({"stop": True})
                            return
                        event = json.loads(packet)
                        if not isinstance(event, dict):
                            raise ValueError
                        if set(event) == {"preview"}:
                            serial = event["preview"]
                            if type(serial) is not int or not 0 < serial < 2**53:
                                raise ValueError
                            panel.requested = serial
                            send(event)
                            continue
                        output = event.pop("output")
                        size = event.pop("frame")
                        if not valid_frame(size):
                            raise ValueError
                        reply = relay(event, lambda data: send(dict(data, aligned=size)), True)
                        panel.send(json.dumps({"output": output, "reply": reply.decode()}).encode())
                    except (OSError, ValueError, KeyError):
                        panels.pop(take, None)
                        panel.close()
                        panel = None
                        send({"panel": False})
                    continue
                with listener.accept()[0] as client:
                    client.settimeout(1.5)
                    try:
                        client.sendall(json.dumps({"source": source, "frame": frame}).encode() + b"\n")
                        event = json.loads(client.makefile("rb").readline(512))
                        if select.select([handler.connection], [], [], 0)[0]:
                            return
                        if sys.platform == "darwin" and event == {"command": "arm"}:
                            if panel:
                                panel.send(b'{"arm":true}')
                            client.sendall(b"a" if panel else b"?")
                        elif sys.platform == "darwin" and event == {"command": "stop"}:
                            send({"stop": True})
                            client.sendall(b"s")
                            return
                        else:
                            client.sendall(relay(event, send, source))
                    except (OSError, ValueError):
                        continue
        finally:
            path.unlink(missing_ok=True)
            panels.pop(take, None)
            if panel:
                panel.close()


def start_recording(root):
    from http.client import HTTPConnection, HTTPException

    # Keep the capability on loopback, even with a system proxy or stale lock.
    try:
        address = (root / "server.lock").read_text().strip()
        match = re.fullmatch(r"http://127[.]0[.]0[.]1:([0-9]{1,5})/#([A-Za-z0-9_-]+)", address)
        if not match or not 0 < int(match[1]) <= 65535:
            raise Refused("Open Pointtake before starting a recording.")
        connection = HTTPConnection("127.0.0.1", int(match[1]), timeout=3)
        try:
            connection.request("POST", f"/{match[2]}/start-key", b"",
                               {"Origin": address.split("/#")[0]})
            with connection.getresponse() as response:
                if response.status == 409:
                    raise Refused("A recording is already active.")
                if response.status != 200:
                    raise Refused("Focus Pointtake and check macOS Accessibility permission.")
        finally:
            connection.close()
    except (OSError, HTTPException) as exc:
        raise Refused("Open Pointtake and focus its Chrome app window first.") from exc


def control(path, command):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect(str(path))
        hello = json.loads(client.makefile("rb").readline(512))
        if not isinstance(hello, dict):
            raise Refused("Old server. Finish recording, restart the server and reload Pointtake.")
        client.sendall(json.dumps({"command": command}).encode() + b"\n")
        return client.recv(1) == (b"a" if command == "arm" else b"s")


def mark(path, time_only=False):
    with socket.socket(socket.AF_UNIX) as client:
        client.settimeout(2)
        client.connect(str(path))
        hello = json.loads(client.makefile("rb").readline(512))
        if not isinstance(hello, dict):
            raise Refused("Old server. Finish recording, restart the server and reload Pointtake.")
        source, frame = hello["source"], hello["frame"]

        def submit(x=None, y=None, reason=""):
            event = {"at": PRESSED}
            if x is not None:
                if focused(source, frame) != bounds:
                    return False
                event.update(x=x, y=y)
            if time.time() * 1000 - PRESSED > 1100:
                return False
            client.sendall(json.dumps(event).encode() + b"\n")
            reply = client.recv(1)
            if reply == b"t":
                raise TimeSaved("Time saved. " + reason + "Choose Place in replay to add the position.")
            return reply == b"p"

        if time_only or not source:
            return submit()
        try:
            bounds = focused(source, frame)
        except UnknownBounds as exc:
            return submit(reason=str(exc) + " ")
        try:
            return overlay(bounds, submit)
        except ImportError:
            return submit(reason="Install GTK4 Layer Shell, PyGObject and Cairo for pointing. ")


def overlay(bounds, submit):
    # Load layer-shell before GTK. Never map a regular (focusable) window.
    import ctypes
    try:
        ctypes.CDLL("libgtk4-layer-shell.so.0", ctypes.RTLD_GLOBAL)
    except OSError as exc:
        raise ImportError from exc
    import cairo
    import gi
    try:
        gi.require_version("Gtk4LayerShell", "1.0")
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
    except ValueError as exc:
        raise ImportError from exc
    from gi.repository import Gdk, GLib, Gtk, Gtk4LayerShell as Layer

    name, left, top, w, h = bounds
    display = Gdk.Display.get_default()
    if not display:
        raise Refused("Wayland unavailable. Use the preview or bind --mark-time.")
    monitor, = [m for m in display.get_monitors() if m.get_connector() == name]
    win = Gtk.Window()
    Layer.init_for_window(win)
    if not Layer.is_layer_window(win):
        raise ImportError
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
    feedback = None

    def enter(controller, x, y):
        nonlocal accepted, feedback
        controller.disconnect(on_enter)
        win.get_surface().set_input_region(cairo.Region())
        display.flush()
        if win.get_width() != w or win.get_height() != h or not (0 <= x < w and 0 <= y < h):
            loop.quit()
            return
        try:
            accepted = submit(x / w, y / h)
        except (TimeSaved, Refused) as exc:
            feedback = exc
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
    if feedback:
        raise feedback
    return accepted


def notify(message):
    if sys.platform == "darwin":
        print(message)
        return
    try:
        subprocess.run(["notify-send", "-a", "Pointtake", "-t", "3200", "Pointtake", message],
                       timeout=2, check=True)
    except (OSError, subprocess.SubprocessError):
        print(message, file=sys.stderr)


def main():
    os.environ["GDK_BACKEND"] = "wayland"
    os.environ["GSK_RENDERER"] = "cairo"
    root = Path(os.environ.get("POINTTAKE_HOME", Path.home() / ".local/share/pointtake"))
    try:
        action = sys.argv[1] if len(sys.argv) > 1 else None
        if action in ("--start-recording", "--mark-mode", "--stop-recording"):
            if sys.platform != "darwin":
                raise Refused(f"{action} is available only on macOS.")
            if action == "--start-recording":
                start_recording(root)
            elif not control(root / "pointer.sock", "arm" if action == "--mark-mode" else "stop"):
                raise Refused("Command unconfirmed. Check the floating controls.")
            return 0
        elif mark(root / "pointer.sock", "--mark-time" in sys.argv):
            return 0
        message = "No confirmation. Check Marks, focus the source and hold still or click the preview."
    except TimeSaved as exc:
        notify(str(exc))
        return 0
    except Refused as exc:
        message = str(exc)
    except (FileNotFoundError, ConnectionRefusedError):
        message = "No shortcut session. Start recording or check Pointtake’s hint and restart after updates."
    except (OSError, ValueError, KeyError, TypeError):
        message = "Check sharing and focus. Use the preview if the source changed."
    notify(message)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
