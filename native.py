"""Desktop recording session. The source process owns permissions and media time.

All interaction is scoped to this recording. On EOF or loss of the controlling
window we close the source and still try to finalize any complete chunks.
"""
import json
import os
import math
import platform
import select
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


def cast(node):
    """Match the portal node to its compositor cast, never a title or focus guess."""
    try:
        casts, = pointer.niri("Casts")
        matching = [c for c in casts if c.get("pw_node_id") == node]
        return pointer.target(matching)
    except (OSError, KeyError, TypeError, ValueError):
        return None


class Session:
    def __init__(self, folder, surface, send, save, connection):
        self.folder, self.surface = folder, surface
        self.emit, self.save, self.connection = send, save, connection
        self.sock = folder.parent / "pointer.sock"
        self.worker = self.panel = self.track = self.source = None
        self.started = self.last_status = 0
        self.stopping = self.panel_ready = self.cancelled = False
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
        if self.panel:
            try:
                self.panel.send(json.dumps(packet).encode())
                return True
            except OSError:
                self.close_panel()
        return False

    def close_panel(self):
        if self.panel:
            pointer.panels.pop(self.folder.name, None)
            self.panel.close()
            self.panel = None
            self.panel_ready = False

    def begin(self, data):
        if not pointer.valid_frame(data["frame"]):
            raise ValueError
        self.started = data["started"]
        self.track = annotations.Track(self.folder / "pointer.jsonl", data["frame"])
        if "node" in data:
            self.source = cast(data["node"])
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
            self.track.append(ms, size, point)
            # The panel only needs the source's native bounds and the local
            # pointer, never a copy of the user's screen.
            self.latest = dict(sample=ms, size=size, cursor=point, rect=data.get("rect"))
            if self.panel_ready:
                self.panel_send(**self.latest)
            if ms - self.last_status >= 250:
                self.send(dict(elapsed=ms, level=data.get("level", 0), panel=self.panel_ready))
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
        if ms < 0 or not -50 <= now - at <= (123000 if "strokes" in event else 2000):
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
            mark = annotations.transform(mark, size, self.track.frame)
        self.save(mark)
        self.send({"mark": mark})
        return "p" if "x" in mark else "t"

    def panel_event(self):
        packet = self.panel.read()
        if not packet:
            self.close_panel()
        elif packet == b"flushed":
            return True
        elif packet == b"ready":
            self.panel_ready = True
            if self.latest:
                self.panel_send(**self.latest)
            self.send(dict(panel=True))
        elif packet == b"stop":
            self.stopping = True
        else:
            data = json.loads(packet)
            name = data.pop("output")
            data.pop("frame")
            self.panel_send(output=name, reply=self.submit(data))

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
            reply = "s"
        elif msg == {"command": "arm"}:
            reply = "a" if self.panel_ready and self.panel_send(arm=True) else "?"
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
                                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
                while not self.stopping:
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
