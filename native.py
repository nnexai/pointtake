"""Desktop recording session. The source process owns permissions and media time.

All interaction is scoped to this recording. On EOF or loss of the controlling
window we close the source and still try to finalize any complete chunks.
"""
import json
import math
import os
import platform
import select
import shutil
import socket
import subprocess
import sys
import time
from collections import deque
from functools import lru_cache
from pathlib import Path

import annotations
import pointer

APP = Path(__file__).resolve().parent

HELP = {
    "niri": "Check the niri session and install the system recording dependencies in the Linux setup guide.",
    "macos": "Use macOS 15.2 or newer and install with the macOS 15.2 SDK or newer.",
    "chrome": "System recording needs niri on Wayland or macOS 15.2+. Chrome recording is available separately.",
    "portal": "Check the screen sharing portal. System recording needs pointer metadata.",
    "stale": "The screen sharing portal reports no sources. Close any shares and file pickers, then sign out "
             "and back in or restart xdg-desktop-portal.service for your user.",
}


@lru_cache
def command():
    if sys.platform == "darwin":
        helper = APP / "pointtake-capture"
        if tuple(map(int, platform.mac_ver()[0].split(".")[:2])) >= (15, 2) and helper.is_file():
            return [str(helper)]
        return []
    if not (sys.platform.startswith("linux") and os.environ.get("WAYLAND_DISPLAY")
            and os.environ.get("NIRI_SOCKET") and Path(os.environ["NIRI_SOCKET"]).is_socket()):
        return []
    cmd = ["/usr/bin/python3", str(APP / "linux_capture.py")]
    try:
        if subprocess.run([*cmd, "--check"], timeout=8, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL).returncode == 0:
            return cmd
    except (OSError, subprocess.SubprocessError):
        pass
    return []


def status():
    """Probe the desktop at launch, without requesting a stream or microphone."""
    cmd = command()
    if not cmd:
        if sys.platform == "darwin":
            return "macos"
        return "niri" if os.environ.get("NIRI_SOCKET") else "chrome"
    if sys.platform == "darwin":
        return "ready"
    try:
        probe = subprocess.run([*cmd, "--portal"], timeout=6, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
        if probe.returncode == 0:
            return "ready"
        if probe.returncode == 2:
            return "stale"
    except (OSError, subprocess.SubprocessError):
        pass
    return "portal"


def has_panel():
    if sys.platform == "darwin":
        return os.access(APP / "pointtake-mark", os.X_OK)
    if not os.environ.get("WAYLAND_DISPLAY") or not os.environ.get("NIRI_SOCKET"):
        return False
    try:
        return subprocess.run(
            ["/usr/bin/python3", APP / "controls.py", "--check"], timeout=4,
            env=dict(os.environ, GDK_BACKEND="wayland"), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def diagnostics():
    """Local setup check. Never open a picker, recording, mic or browser."""
    pointer.refresh_niri_socket()
    state = status()
    panel = has_panel()
    result = dict(desktop=state, controls=panel, shortcut=pointer.instructions(),
                  ffmpeg=bool(shutil.which("ffmpeg")), ffprobe=bool(shutil.which("ffprobe")),
                  transcription=os.access(APP / "whisper-cli", os.X_OK) and (APP / "ggml-small.bin").is_file(),
                  tab_helper=(APP / "web/tab-helper/manifest.json").is_file())
    if state != "ready":
        result["help"] = HELP[state]
    elif not panel:
        result["help"] = "Floating controls are unavailable. Check the installation and desktop dependencies."
    return result


def cast(node):
    """Match the portal node to its compositor cast, never a title or focus guess."""
    try:
        # The first PipeWire buffer and publication of the node over IPC
        # can race. Retry only an absent node, never an ambiguous match.
        for delay in (0, .04, .08):
            if delay:
                time.sleep(delay)
            casts, = pointer.niri("Casts")
            matching = [c for c in casts if c.get("pw_node_id") == node]
            if matching:
                return pointer.target(matching)
    except (OSError, KeyError, TypeError, ValueError):
        return None


class Session:
    def __init__(self, folder, surface, send, save, connection, *, require_panel=False):
        self.folder, self.surface = folder, surface
        self.emit, self.save, self.connection = send, save, connection
        self.sock = folder.parent / "pointer.sock"
        self.worker = self.panel = self.track = self.source = None
        self.started = self.last_status = self.last_sound = 0
        self.stopping = self.panel_ready = self.cancelled = False
        self.require_panel = require_panel
        self.panel_deadline = None
        self.next_ping = 0
        self.pipewire = False
        self.error = None
        self.frames = deque()
        self.latest = None
        self.buffer = bytearray()

    def send(self, packet):
        try:
            self.emit(packet)
        except OSError:
            self.stopping = True

    def panel_send(self, **packet):
        panel = self.panel
        if panel:
            try:
                panel.send(json.dumps(packet).encode())
                return True
            except OSError:
                if self.panel is panel:
                    self.close_panel()
        return False

    def close_panel(self):
        panel = self.panel
        if panel:
            pointer.panels.pop(self.folder.name, None)
            self.panel = None
            self.panel_ready = False
            panel.close()

    def guide(self):
        if not self.panel_ready:
            return "offline"
        if self.pipewire:
            return "ready" if self.source else "unmatched"
        return "ready" if self.latest and self.latest["rect"] else "hidden"

    def arm(self):
        return self.guide() == "ready" and self.panel_send(arm=True)

    def begin(self, data):
        if not pointer.valid_frame(data["frame"]):
            raise ValueError
        self.started = data["started"]
        self.track = annotations.Track(self.folder / "pointer.jsonl", data["frame"])
        self.pipewire = "node" in data
        if self.pipewire:
            self.source = cast(data["node"])
        self.panel_deadline = time.monotonic() + 5
        try:
            self.panel = pointer.PanelProcess(dict(
                source=self.source, frame=data["frame"], started=self.started,
                monitor=self.surface == "monitor", native=True))
            pointer.panels[self.folder.name] = self.panel
        except OSError:
            pass
        self.send(dict(started=self.started, id=self.folder.name, surface=self.surface,
                       frame=data["frame"]))

    def packet(self, data):
        if "error" in data:
            self.error = data["error"]
            self.stopping = True
        elif data.get("cancelled"):
            self.cancelled = self.stopping = True
        elif "started" in data:
            self.begin(data)
        elif self.track:
            ms, size, point = data["ms"], data["size"], data["cursor"]
            self.track.append(ms, size, point, data.get("content"))
            level = data.get("level", 0)
            if level >= .005:
                self.last_sound = ms
            quiet = ms - self.last_sound >= 8000
            # The panel only needs the source's native bounds and the local
            # pointer, never a copy of the user's screen.
            self.latest = dict(sample=ms, size=size, cursor=point, rect=data.get("rect"),
                               level=level, quiet=quiet)
            if self.panel_ready:
                self.panel_send(**self.latest)
            if ms - self.last_status >= 250:
                self.send(dict(elapsed=ms, level=level, quiet=quiet, panel=self.panel_ready, guide=self.guide()))
                self.last_status = ms

    def ingest(self):
        part = os.read(self.worker.stdout.fileno(), 65536)
        if not part:
            self.stopping = True
            return
        self.buffer.extend(part)
        while b"\n" in self.buffer:
            line, _, self.buffer = self.buffer.partition(b"\n")
            self.packet(json.loads(line))

    def submit(self, event):
        at = event.pop("at", None)
        if not self.track or type(at) not in (int, float) or not math.isfinite(at):
            return "?"
        now = time.time() * 1000
        ms = round(at - self.started)
        if ms < 0 or not -50 <= now - at <= (123000 if "size" in event else 2000):
            return "?"
        if event == {"hover": True}:
            mark = self.track.hover(ms)
            if mark is None:
                self.panel_send(feedback="Point inside the share")
                return "?"
        else:
            size = event.pop("size", None)
            mark = dict(event, ms=ms)
            if not annotations.valid(mark):
                return "?"
            original = self.track.at(ms)
            if "x" in mark and (not original or size != original[1]):
                return "?"
            mark = annotations.transform(mark, size, self.track.frame, original[3] if original else None)
        self.save(mark)
        self.send({"mark": mark})
        return "p" if "x" in mark else "t"

    def panel_event(self):
        for packet in self.panel.packets():
            if self.handle_panel(packet):
                return True
            if not self.panel:
                break

    def handle_panel(self, packet):
        if not packet:
            self.close_panel()
        elif packet == b"flushed":
            return True
        elif packet == b"pong" and self.panel_ready:
            self.panel_deadline = time.monotonic() + 5
        elif packet == b"ready":
            self.panel_ready = True
            self.panel_deadline = time.monotonic() + 5
            if self.latest:
                self.panel_send(**self.latest)
            if self.guide() == "unmatched":
                self.panel_send(feedback="Choose a fixed source to draw")
            self.send(dict(panel=True, guide=self.guide()))
        elif packet == b"stop":
            self.stopping = True
        else:
            data = json.loads(packet)
            name = data.pop("output")
            data.pop("frame")
            self.panel_send(output=name, reply=self.submit(data))

    def controls_available(self):
        # A shortcut may have no terminal or recorder window. Check its
        # only stop control even when the pointer and picture are still.
        if not self.require_panel or not self.started:
            return True
        now = time.monotonic()
        if not self.panel or now >= self.panel_deadline:
            self.close_panel()
            return False
        if self.panel_ready and now >= self.next_ping:
            self.next_ping = now + 1.5
            return self.panel_send(ping=True)
        return True

    def flush_panel(self):
        # A stop can race the short grouping timer after mouse-up. Keep the
        # source alive briefly in case the layer needs a final cursor sample.
        if not self.panel_ready or not self.panel_send(flush=True):
            return
        end = time.monotonic() + 1.4
        while self.panel and time.monotonic() < end:
            watch = [self.panel]
            if self.worker.poll() is None:
                watch.append(self.worker.stdout)
            ready = select.select(watch, [], [], max(0, end - time.monotonic()))[0]
            if self.panel in ready and self.panel_event():
                break
            if self.worker.stdout in ready:
                self.ingest()

    def shortcut(self, client):
        client.settimeout(.75)
        hello = dict(source=None, frame=self.track.frame if self.track else None, native=True)
        client.sendall(json.dumps(hello).encode() + b"\n")
        msg = json.loads(client.makefile("rb").readline(512))
        if msg == {"command": "stop"}:
            self.stopping = True
            self.cancelled = not self.started
            reply = "s"
        elif msg == {"command": "arm"}:
            reply = "a" if self.arm() else "?"
        elif (isinstance(msg, dict) and set(msg) in ({"at"}, {"at", "hover"})
              and type(msg.get("at")) in (float, int)):
            reply = self.submit(msg)
            if reply in ("p", "t"):
                self.panel_send(feedback="Mark saved" if reply == "p" else "Frame saved")
        else:
            reply = "?"
        client.sendall(reply.encode())

    def run(self):
        with socket.socket(socket.AF_UNIX) as listener:
            listener.bind(str(self.sock))
            try:
                listener.listen(4)
                self.worker = subprocess.Popen([*command(), self.surface], cwd=self.folder,
                                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0,
                                               start_new_session=True)
                while not self.stopping:
                    if not self.controls_available():
                        self.error = "Recording stopped because the floating controls were unavailable. Check the library."
                        self.stopping = True
                        break
                    watch = [listener, self.worker.stdout, self.connection]
                    if self.panel:
                        watch.append(self.panel)
                    ready = select.select(watch, [], [], .25)[0]
                    if self.connection in ready:
                        break
                    if self.worker.stdout in ready:
                        self.ingest()
                    while self.frames:
                        self.submit({"at": self.frames.popleft()})
                    if self.panel in ready:
                        try:
                            self.panel_event()
                        except (BrokenPipeError, ValueError, KeyError):
                            self.close_panel()
                    if listener in ready:
                        with listener.accept()[0] as client:
                            try:
                                self.shortcut(client)
                            except (OSError, ValueError, TypeError, KeyError):
                                continue
            finally:
                self.sock.unlink(missing_ok=True)
                try:
                    while self.frames:
                        self.submit({"at": self.frames.popleft()})
                    self.flush_panel()
                except (OSError, KeyError, TypeError, ValueError):
                    self.error = self.error or "Could not confirm the last annotation."
                self.close_panel()
                if self.worker:
                    try:
                        tail, _ = self.worker.communicate(timeout=9)
                    except subprocess.TimeoutExpired:
                        self.worker.kill()
                        self.worker.wait()
                        tail = b""
                    for line in (self.buffer + tail).splitlines():
                        try:
                            msg = json.loads(line)
                            if "error" in msg:
                                self.error = msg["error"]
                        except ValueError:
                            pass
                    if self.worker.returncode and not self.error:
                        self.error = "Recording interrupted. Check screen and microphone permissions."


def record(url, options):
    """Desktop-only recording for a terminal, app menu or shortcut."""
    from http.client import HTTPConnection, HTTPException
    import signal

    port, prefix, origin = pointer.endpoint(url)
    surface = "monitor" if options.surface == "screen" else "window"
    client = HTTPConnection("127.0.0.1", port, timeout=10)
    take = None

    def interrupt(*_):
        if not take:
            raise KeyboardInterrupt
        # Send stop through the same endpoint as the app and continue reading
        # until the media file has been indexed and the last drawing flushed.
        stop = HTTPConnection("127.0.0.1", port, timeout=2)
        try:
            stop.request("POST", prefix + take + "/desktop/stop", b"", {"Origin": origin})
            stop.getresponse().close()
        finally:
            stop.close()

    previous = signal.signal(signal.SIGINT, interrupt)
    try:
        client.connect()
        client.sock.settimeout(None)
        body = b"require-panel" if options.notify else b""
        client.request("POST", prefix + "desktop/" + surface, body, {"Origin": origin})
        with client.getresponse() as response:
            if response.status == 503:
                raise ValueError(json.load(response)["error"])
            if response.status != 200:
                raise ValueError("Check system capture support and stop any other recording first.")
            print("Choose a source in the system picker. Stop with the floating bar or Ctrl+C.",
                  file=sys.stderr, flush=True)
            if sys.platform.startswith("linux") and os.environ.get("NIRI_SOCKET"):
                print("If the picker is hidden, open the niri overview and focus Share Screen.",
                      file=sys.stderr, flush=True)
            warned = False
            for line in response:
                packet = json.loads(line)
                if "started" in packet:
                    take = packet["id"]
                    print("Recording with microphone.", file=sys.stderr, flush=True)
                if packet.get("quiet") and not warned:
                    print("Microphone quiet. If you're speaking, check your input device.",
                          file=sys.stderr, flush=True)
                    warned = True
                if "finished" not in packet:
                    continue
                if packet.get("error"):
                    raise ValueError(packet["error"])
                if packet.get("cancelled"):
                    return {"cancelled": True}
                if take and packet["finished"] == take:
                    break
            else:
                raise ValueError("Recording interrupted. Check the local library.")
    except KeyboardInterrupt:
        return {"cancelled": True}
    except HTTPException as exc:
        raise ValueError("Cannot reach the local recorder. Restart Pointtake.") from exc
    finally:
        signal.signal(signal.SIGINT, previous)
        client.close()
    command = f"pointtake context {take}"
    result = {"take": take, "context": command}
    if options.copy:
        try:
            subprocess.run(["pbcopy" if sys.platform == "darwin" else "wl-copy"], input=command.encode(),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=3)
            result["copied"] = True
        except (OSError, subprocess.SubprocessError):
            result["copied"] = False
            print("Clipboard unavailable. The command is in the result.", file=sys.stderr)
    return result
