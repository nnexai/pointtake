"""Recording-scoped desktop controls and one-shot shortcut helper."""
import time

# Capture shortcut time before importing the control and IPC libraries.
PRESSED = time.time() * 1000

import json
import math
import os
import re
import secrets
import select
import subprocess
import shutil
import socket
import sys
import threading
from pathlib import Path
from queue import Empty, Queue


def refresh_niri_socket():
    """A long-lived launcher can inherit a dead socket after a desktop restart."""
    previous = os.environ.get("NIRI_SOCKET")
    display = os.environ.get("WAYLAND_DISPLAY", "")
    runtime = os.environ.get("XDG_RUNTIME_DIR", "")
    if not (previous and runtime and re.fullmatch(r"[\w.-]+", display)):
        return
    directory = Path(runtime)
    if (not directory.is_absolute() or Path(previous).is_socket()
            or Path(previous).parent != directory):
        return
    try:
        candidates = [p for p in directory.glob(f"niri.{display}.*.sock")
                      if p.is_socket() and not p.is_symlink() and p.stat().st_uid == os.getuid()]
    except OSError:
        return
    if len(candidates) == 1:
        os.environ["NIRI_SOCKET"] = str(candidates[0])


def niri(*queries):
    # Batch the small snapshot into one round trip. No event subscription.
    with socket.socket(socket.AF_UNIX) as ipc:
        ipc.settimeout(.5)
        ipc.connect(os.environ["NIRI_SOCKET"])
        ipc.sendall(b"".join(json.dumps(q).encode() + b"\n" for q in queries))
        with ipc.makefile("rb") as replies:
            return [json.loads(replies.readline())["Ok"][q] for q in queries]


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
        return 'Bind pointtake --mark to point or --mark-mode to click and draw.'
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
    """The compositor must supply a source-local cursor sample."""


class Refused(ValueError):
    """The selected target is no longer safe to mark."""


def target(casts):
    cast, = casts
    if cast["kind"] != "PipeWire" or cast["is_dynamic_target"] or not cast["is_active"]:
        raise ValueError
    if "Output" in cast["target"]:
        return [cast["stream_id"], cast["target"]["Output"]["name"]]
    return [cast["stream_id"], cast["target"]["Window"]["id"]]


def window_bounds(window, output, frame):
    """The caller verifies workspace visibility on the captured display."""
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


# Only acknowledge a shortcut after the recorder has validated and saved it.
pending = {}
panels = {}
linked = set()


def valid_frame(frame):
    return (isinstance(frame, list) and len(frame) == 2
            and all(type(v) is int and 0 < v <= 16384 for v in frame))


def set_theme(take, theme):
    if theme not in ("light", "dark"):
        raise ValueError
    panel = panels.get(take)
    if panel:
        panel.send(json.dumps({"theme": theme}).encode())


def link(take, active):
    if type(active) is not bool:
        raise ValueError
    if active:
        linked.add(take)
    else:
        linked.discard(take)
    if panel := panels.get(take):
        panel.send(json.dumps(dict(linked=active)).encode())


def tab_saved(take):
    # Keep acknowledgement outside the recorded page. Losing an optional
    # panel after the file was written must not fail the save or stop video.
    if panel := panels.get(take):
        try:
            panel.send(b'{"feedback":"Mark saved"}')
        except (OSError, ValueError):
            pass


class PanelProcess:
    """One line per message on both desktops. No global input or capture hook."""

    def __init__(self, options):
        self.writer = threading.Lock()
        self.partial = b""
        if sys.platform == "darwin":
            command = [Path(__file__).with_name("pointtake-mark")]
            env = None
        else:
            command = ["/usr/bin/python3", Path(__file__).with_name("controls.py")]
            env = dict(os.environ, GDK_BACKEND="wayland", GSK_RENDERER="cairo")
        self.process = subprocess.Popen(command, env=env, stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, bufsize=0, start_new_session=True)
        try:
            os.set_blocking(self.process.stdin.fileno(), False)
            self.send(json.dumps(options).encode())
        except OSError:
            self.close()
            raise

    def fileno(self):
        return self.process.stdout.fileno()

    def send(self, packet):
        # Theme and status messages can come from different threads.
        with self.writer:
            stream = self.process.stdin
            if stream.closed:
                raise BrokenPipeError
            data = memoryview(packet + b"\n")
            while data:
                written = stream.write(data)
                if written is None:
                    # A stuck overlay must never block Stop or prevent the
                    # recorder from seeing that its controlling window closed.
                    if not select.select([], [stream], [], .5)[1]:
                        raise TimeoutError("Floating controls stopped responding.")
                    continue
                if not written:
                    raise BrokenPipeError
                data = data[written:]

    def packets(self):
        # A large drawing can span several pipe buffers. Never wait here
        # for a missing newline if the helper stalls halfway through writing.
        chunk = os.read(self.fileno(), 65536)
        if not chunk:
            return [b""]
        lines = (self.partial + chunk).split(b"\n")
        if any(len(line) > 262144 for line in lines):
            raise ValueError("Invalid annotation packet")
        self.partial = lines.pop()
        return lines

    def close(self):
        with self.writer:
            self.process.stdin.close()
        self.process.stdout.close()
        try:
            self.process.wait(timeout=.5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def relay(event, send, spatial):
    """The tab helper and recorder interpret hover in video time."""
    if (not isinstance(event, dict) or set(event) not in ({"at"}, {"at", "hover"})
            or type(event["at"]) not in (float, int) or not math.isfinite(event["at"])
            or ("hover" in event and (not spatial or event["hover"] is not True))
            or not -50 <= time.time() * 1000 - event["at"] < 1500):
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
    if not isinstance(request, dict):
        raise ValueError
    frame = request.get("frame")
    started = request.get("started", int(time.time() * 1000))
    if not valid_frame(frame) or type(started) is not int or not 0 <= started < 2**53:
        raise ValueError
    tab = request.get("tab") is True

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
            send({"ready": "tab" if tab else "frame"})
            if take and (sys.platform == "darwin" or
                         (os.environ.get("WAYLAND_DISPLAY") and os.environ.get("NIRI_SOCKET"))):
                try:
                    panel = PanelProcess(dict(source=None, frame=frame, native=False, linked=take in linked,
                                              started=started, monitor=False))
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
                        for packet in panel.packets():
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
                            if event == {"command": "arm"}:
                                if tab and take in linked:
                                    send({"arm": True})
                                continue
                            output = event.pop("output")
                            event.pop("frame")
                            reply = relay(event, send, False)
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
                        client.sendall(json.dumps({"tab": tab and take in linked}).encode() + b"\n")
                        event = json.loads(client.makefile("rb").readline(512))
                        if select.select([handler.connection], [], [], 0)[0]:
                            return
                        if event == {"command": "arm"}:
                            if tab and take in linked:
                                send({"arm": True})
                                client.sendall(b"a")
                            else:
                                client.sendall(b"?")
                        elif event == {"command": "stop"}:
                            send({"stop": True})
                            client.sendall(b"s")
                            return
                        else:
                            client.sendall(relay(event, send, tab and take in linked))
                    except (OSError, ValueError):
                        continue
        finally:
            path.unlink(missing_ok=True)
            linked.discard(take)
            panels.pop(take, None)
            if panel:
                panel.close()


def endpoint(address):
    # Keep the capability on loopback, even with a system proxy or stale lock.
    match = re.fullmatch(r"http://127[.]0[.]0[.]1:([0-9]{1,5})/#([A-Za-z0-9_-]+)", address)
    if not match or not 0 < int(match[1]) <= 65535:
        raise Refused("Open Pointtake before starting a recording.")
    return int(match[1]), "/" + match[2] + "/", address.split("/#")[0]


def start_recording(root):
    from http.client import HTTPConnection, HTTPException

    try:
        port, prefix, origin = endpoint((root / "server.lock").read_text().strip())
        connection = HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            connection.request("POST", prefix + "start-key", b"", {"Origin": origin})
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
        event = {"at": PRESSED}
        if not time_only:
            if not (hello.get("native") or hello.get("tab")):
                raise Refused("Use system capture or link the shared tab with the Pointtake extension.")
            event["hover"] = True
        client.sendall(json.dumps(event).encode() + b"\n")
        if client.recv(1) == (b"t" if time_only else b"p"):
            return True
        raise Refused("Frame not confirmed." if time_only else
                      "Move the pointer inside the shared picture, then mark.")


def notify(message):
    if sys.platform == "darwin":
        command = ["osascript", "-e", "on run argv", "-e",
                   'display notification (item 1 of argv) with title "Pointtake"', "-e", "end run", message]
    else:
        command = ["notify-send", "-a", "Pointtake", "-t", "3200", "Pointtake", message]
    try:
        subprocess.run(command, timeout=2, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        print(message, file=sys.stderr)


def main():
    os.environ["GDK_BACKEND"] = "wayland"
    os.environ["GSK_RENDERER"] = "cairo"
    root = Path(os.environ.get("POINTTAKE_HOME", Path.home() / ".local/share/pointtake"))
    try:
        action = sys.argv[1] if len(sys.argv) > 1 else None
        if action in ("--start-recording", "--mark-mode", "--stop-recording"):
            if action == "--start-recording" and sys.platform != "darwin":
                raise Refused(f"{action} is available only on macOS.")
            if action == "--start-recording":
                start_recording(root)
            elif not control(root / "pointer.sock", "arm" if action == "--mark-mode" else "stop"):
                raise Refused("Command unconfirmed. Check the floating controls.")
            return 0
        elif mark(root / "pointer.sock", "--mark-time" in sys.argv):
            return 0
        message = "No confirmation. Check the recording."
    except Refused as exc:
        message = str(exc)
    except (FileNotFoundError, ConnectionRefusedError):
        message = "No shortcut session. Start recording or check Pointtake’s hint and restart after updates."
    except (OSError, ValueError, KeyError, TypeError):
        message = "Check the active recording and shared source."
    notify(message)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
