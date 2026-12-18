"""Loopback recorder and library. Only the launcher has the URL capability."""
import fcntl
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import annotations
import media
import native
import pointer
import workspace

ROOT = Path(os.environ.get("POINTTAKE_HOME", Path.home() / ".local/share/pointtake")).resolve()
WEB = Path(__file__).resolve().parent / "web"
LOCKS = defaultdict(threading.Lock)
PROCESSING = threading.Lock()
# The process owns server.lock for its lifetime. A restart releases orphaned takes.
ACTIVE = {}
DESKTOP = {}
# One recorder owns the library's shortcut socket. Never let a click or stop
# from a second window be delivered to a different recording.
CAPTURE_LOCK = threading.Lock()
ID = r"[a-f0-9]{32}"


def save(folder, data):
    tmp = folder / "info.tmp"
    tmp.write_text(json.dumps(data))
    tmp.replace(folder / "info.json")


def load(folder):
    return json.loads((folder / "info.json").read_text())


def is_take(folder):
    info = folder / "info.json"
    return not folder.is_symlink() and not info.is_symlink() and info.is_file()


def describe(folder):
    info = load(folder)
    video = media.recording(folder)
    ready = video.is_file() and not video.is_symlink()
    media_file = video if ready else media.unfinished(folder)
    transcript, exported = media.versions(folder)
    return dict(info, id=folder.name, ready=ready, video=video.name, active=folder in ACTIVE,
                location=str(folder), pointer=(folder / 'pointer.jsonl').is_file(),
                size=media_file.stat().st_size if media_file.is_file() else 0,
                transcribed=bool(transcript), exported=bool(exported))


def trash_dir():
    trash = ROOT / "Trash"
    if trash.is_symlink() or (trash.exists() and
                              (not trash.is_dir() or trash.stat().st_mode & 0o077)):
        raise PermissionError
    return trash


def listing(parent):
    rows = []
    for folder in parent.iterdir():
        if re.fullmatch(ID, folder.name) and is_take(folder):
            try:
                rows.append(describe(folder))
            except FileNotFoundError:
                continue  # Concurrent move or finalization.
    return sorted(rows, key=lambda x: -x["created"])


def choices(parent, selected=None):
    """Keep live drawings and other large fields out of menu updates."""
    fields = ("id", "created", "size", "surface", "ready", "active", "transcribed", "exported")
    return [take if take["id"] == selected else
            {**{key: take.get(key) for key in fields}, "mark_count": len(take["marks"])}
            for take in listing(parent)]


def move_take(folder, restore):
    trash = trash_dir()
    trash.mkdir(mode=0o700, exist_ok=True)
    source, target = folder, trash / folder.name
    if restore:
        source, target = target, source
    if not is_take(source):
        raise FileNotFoundError
    with media.exclusive(source):
        media.rename_new(source, target)


def desktop_theme():
    if sys.platform.startswith("linux"):
        try:
            value = subprocess.check_output([
                "gdbus", "call", "--session", "--dest", "org.freedesktop.portal.Desktop",
                "--object-path", "/org/freedesktop/portal/desktop", "--method",
                "org.freedesktop.portal.Settings.ReadOne", "org.freedesktop.appearance",
                "color-scheme"], timeout=2, stderr=subprocess.DEVNULL, text=True)
            return {"(<uint32 1>,)": "dark", "(<uint32 2>,)": "light"}.get(value.strip())
        except (OSError, subprocess.SubprocessError):
            pass
    return None


def open_local(path):
    if path.is_symlink() or not path.exists():
        raise FileNotFoundError
    process = subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", path],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        if process.wait(timeout=1):
            raise OSError
    except subprocess.TimeoutExpired:
        # Some xdg-open implementations wait for the viewer to close.
        threading.Thread(target=process.wait, daemon=True).start()


valid_mark = annotations.valid


def byte_range(header, size):
    match = re.fullmatch(r"bytes=(\d*)-(\d*)", header)
    if not match or not any(match.groups()):
        raise ValueError
    start, end = match.groups()
    if start:
        first = int(start)
        last = min(int(end), size - 1) if end else size - 1
    else:
        first, last = max(0, size - int(end)), size - 1
    if first > last:
        raise ValueError
    return first, last


def finish_recording(folder):
    media.finalize(folder)
    video = media.recording(folder)
    data = load(folder)
    tab = data.get("surface") == "browser"
    if tab:
        media.align_tab(video, data)
    if media.align_end(video, data["marks"]) or tab:
        save(folder, data)


def change(folder, action, body):
    if action == "folder":
        open_local(folder)
    elif media.recording(folder).is_file():
        if action == "annotate":
            data = load(folder)
            message = json.loads(body)
            if (not isinstance(message, dict) or type(message.get("edit")) is not int
                    or message["edit"] != data.get("edit", 0)):
                raise ValueError
            mark = message.get("mark")
            if not valid_mark(mark) or "x" not in mark or mark["ms"] > media.duration(media.recording(folder)):
                raise ValueError
            annotations.limit_overlays([mark], data.get("resizes", []))
            data["marks"].append(mark)
            data["marks"].sort(key=lambda m: m["ms"])
            data["edit"] = message["edit"] + 1
            save(folder, data)
        elif action in ("place", "frame", "skip") and not media.versions(folder)[1]:
            placement = json.loads(body)
            if not isinstance(placement, dict):
                raise ValueError
            index = placement.pop("index", None)
            data = load(folder)
            marks = data["marks"]
            if (type(index) is not int or not 0 <= index < len(marks)
                    or not valid_mark(placement) or ("x" in placement) != (action == "place")
                    or marks[index] != {"ms": placement["ms"]}):
                raise ValueError
            if action == "skip":
                marks.pop(index)
            elif action == "frame":
                marks[index] = dict(placement, kind="frame")
            else:
                marks[index] = placement
            save(folder, data)
        elif action in ("open", "open-export"):
            latest = media.versions(folder)[1]
            if not latest and action == "open-export":
                raise ValueError
            open_local(folder / media.export_name(latest) if latest else folder)
        elif action == "original":
            open_local(media.recording(folder))
        else:
            raise ValueError
    elif action == "chunk" and body:
        with (folder / "stream.part").open("ab") as stream:
            stream.write(body)
        return {}
    elif action == "mark":
        mark = json.loads(body)
        token = mark.pop("token", None) if isinstance(mark, dict) else None
        viewport = mark.pop("viewport", None) if isinstance(mark, dict) else None
        if not valid_mark(mark) or (token is not None and not isinstance(token, str)):
            raise ValueError
        data = load(folder)
        if viewport is not None:
            if data.get("surface") != "browser" or not pointer.valid_frame(viewport) or "x" not in mark:
                raise ValueError
            data.setdefault("viewports", {})[str(len(data["marks"]))] = viewport
        data["marks"].append(mark)
        save(folder, data)
        ack = pointer.pending.get(token)
        if ack:
            ack.put(b"p" if "x" in mark else b"t")
        if viewport is not None:
            pointer.tab_saved(folder.name)
        return {}
    elif action == "finish":
        finish_recording(folder)
    else:
        raise ValueError
    return describe(folder)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # Keep private URLs out of logs.

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
        super().end_headers()

    def reply(self, data, status=200):
        body = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def serve_file(self, path):
        with path.open("rb") as file:
            size = os.fstat(file.fileno()).st_size
            header = self.headers.get("Range")
            start, end = 0, size - 1
            if header:
                try:
                    start, end = byte_range(header, size)
                except ValueError:
                    self.send_response(416)
                    self.send_header("Content-Range", f"bytes */{size}")
                    self.end_headers()
                    return
            self.send_response(206 if header else 200)
            if header:
                self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", mimetypes.guess_type(str(path))[0] or "application/octet-stream")
            remaining = end - start + 1
            self.send_header("Content-Length", str(remaining))
            self.end_headers()
            file.seek(start)
            while remaining:
                chunk = file.read(min(remaining, 65536))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def process_media(self, folder, action, body):
        # Reject overlapping work instead of queuing an obsolete request.
        if not PROCESSING.acquire(blocking=False):
            return self.reply({}, 409)
        try:
            lock = LOCKS[folder]
            if not lock.acquire(blocking=False):
                return self.reply({}, 409)
            try:
                if not is_take(folder) or not media.recording(folder).is_file():
                    return self.reply({}, 404)
                with media.exclusive(folder):
                    version, exported = media.versions(folder)
                    if action == "export" and not body.startswith(b"{"):
                        # Original clients only ever create the first export.
                        if exported:
                            return self.reply(describe(folder))
                        requested = body.decode() or media.engines()["default"]
                    else:
                        options = json.loads(body)
                        if not isinstance(options, dict):
                            raise ValueError
                        if options.get("revision") != media.revision(folder, version, exported):
                            return self.reply({}, 412)
                        requested = options.get("engine")
                    if requested not in ("small", "turbo", "parakeet"):
                        raise ValueError
                    if action == "transcribe":
                        media.recognize(folder, requested)
                    else:
                        media.export(folder, annotations.normalized(load(folder)["marks"]), requested)
                    result = describe(folder)
            finally:
                lock.release()
        finally:
            PROCESSING.release()
        self.reply(result)

    def record_desktop(self, surface, require_panel):
        if not native.command() or not CAPTURE_LOCK.acquire(blocking=False):
            return self.reply({}, 409)
        folder = ROOT / uuid.uuid4().hex

        def send(message):
            if "started" in message:
                message["owner"] = ACTIVE[folder]
            self.wfile.write(json.dumps(message).encode() + b"\n")

        def append(mark):
            with LOCKS[folder]:
                data = load(folder)
                data["marks"].append(mark)
                save(folder, data)

        try:
            if ACTIVE:
                return self.reply({}, 409)
            folder.mkdir(mode=0o700)
            session = native.Session(folder, surface, send, append, self.connection, require_panel=require_panel)
            ACTIVE[folder] = secrets.token_urlsafe(24)
            DESKTOP[folder] = session
            save(folder, dict(created=int(time.time()*1000), marks=[], surface=surface, native=True))
            self.send_response(200)
            self.send_header("Content-Type", "application/x-ndjson")
            self.end_headers()
            try:
                session.run()
            except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
                session.error = "Recording stopped unexpectedly. Check the system recorder."
            with LOCKS[folder]:
                if media.unfinished(folder).is_file():
                    try:
                        # The grouping timer can finish after a later frame
                        # shortcut. Number marks by their press, never arrival.
                        data = load(folder)
                        data["marks"].sort(key=lambda m: m["ms"])
                        if session.track and session.track.resizes:
                            data["resizes"] = session.track.resizes
                            annotations.limit_overlays(data["marks"], data["resizes"])
                        save(folder, data)
                        finish_recording(folder)
                    except (OSError, ValueError, subprocess.SubprocessError):
                        session.error = "Saving interrupted. Try recovering this recording."
                elif not session.started:
                    # Only remove the empty take we just created after a cancelled picker.
                    (folder / "info.json").unlink(missing_ok=True)
                    folder.rmdir()
                else:
                    session.error = session.error or "Recording stopped before video was saved."
                ACTIVE.pop(folder, None)
                DESKTOP.pop(folder, None)
            send(dict(finished=folder.name if is_take(folder) else None,
                      error=session.error, cancelled=session.cancelled))
        finally:
            DESKTOP.pop(folder, None)
            ACTIVE.pop(folder, None)
            CAPTURE_LOCK.release()

    def new_tab_or_share(self, body):
        # Older clients finish with an empty body.
        info = {"created": int(time.time() * 1000), "marks": []}
        if body not in (b"", b"record"):
            if body not in (b"browser", b"window", b"monitor"):
                raise ValueError
            info["surface"] = body.decode()
        if not CAPTURE_LOCK.acquire(blocking=False):
            return self.reply({}, 409)
        try:
            if ACTIVE:
                return self.reply({}, 409)
            folder = ROOT / uuid.uuid4().hex
            folder.mkdir(mode=0o700)
            owner = secrets.token_urlsafe(24) if body else ""
            save(folder, info)
            ACTIVE[folder] = owner
            try:
                self.reply(dict(describe(folder), owner=owner))
            except OSError:
                ACTIVE.pop(folder, None)
                raise
        finally:
            CAPTURE_LOCK.release()

    def handle_request(self):
        post = self.command == "POST"
        if self.headers.get("Host") != self.server.host or (
                post and self.headers.get("Origin") != "http://" + self.server.host):
            return self.reply({}, 403)
        if not post and self.path in ("/", "/style.css", "/app.js", "/tab.js", "/ink.js", "/review.js", "/capture.js", "/icon.svg"):
            return self.serve_file(WEB / ("tab-helper/ink.js" if self.path == "/ink.js" else self.path[1:] or "index.html"))
        if not self.path.startswith(self.server.prefix):
            return self.reply({}, 403)
        path = self.path[len(self.server.prefix):]
        if not post:
            if path == "recording":
                return self.reply(bool(ACTIVE) or CAPTURE_LOCK.locked())
            if path == "desktop":
                status = native.status()
                shortcuts = "macos" if sys.platform == "darwin" else "niri" if os.environ.get("NIRI_SOCKET") else None
                return self.reply({"status": status, "help": native.HELP.get(status),
                                   "helper": str(WEB / "tab-helper"), "shortcuts": shortcuts})
            match = re.fullmatch(f"({ID})/(still|changes)/([0-9]{{1,10}})", path)
            if match:
                folder = ROOT / match[1]
                if folder in ACTIVE or not is_take(folder) or not media.recording(folder).is_file():
                    return self.reply({}, 404)
                if match[2] == "changes":
                    return self.reply(media.nearby_changes(media.recording(folder), int(match[3])))
                frame = media.still(media.recording(folder), int(match[3]))
                if not frame:
                    return self.reply({}, 404)
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Content-Length", str(len(frame)))
                self.end_headers()
                self.wfile.write(frame)
                return
            match = re.fullmatch(f"({ID})/(pointer|frames)", path)
            if match and is_take(ROOT / match[1]):
                folder = ROOT / match[1]
                if match[2] == "pointer":
                    return self.reply(annotations.read_track(folder))
                video = media.recording(folder)
                if video.is_file():
                    return self.reply(media.frame_times(video))
            if path == "engines":
                return self.reply(media.engines())
            if path == "binding":
                return self.reply(pointer.instructions())
            if path == "workspace":
                return self.reply(workspace.supported())
            if path == "theme":
                return self.reply(desktop_theme())
            if path == "takes":
                return self.reply(listing(ROOT))
            match = re.fullmatch(f"choices(?:/({ID}))?", path)
            if match:
                return self.reply(choices(ROOT, match[1]))
            if path == "trash":
                trash = trash_dir()
                return self.reply(listing(trash) if trash.exists() else [])
            match = re.fullmatch(f"({ID})/transcript", path)
            if match and is_take(ROOT / match[1]):
                folder = ROOT / match[1]
                state = media.saved(folder)
                if state["speech"]:
                    # The saved transcript is independent of annotations.
                    # Replay and export derive their links with the same rule.
                    marks = annotations.normalized(load(folder)["marks"])
                    media.link_marks(state["speech"]["segments"], marks)
                return self.reply(state)
            match = re.fullmatch(f"({ID})/(take[.](?:webm|mp4)|export/timeline[.]json)", path)
            if match and is_take(ROOT / match[1]):
                path = ROOT / match[1] / match[2]
                if not path.is_symlink() and not path.parent.is_symlink():
                    return self.serve_file(path)
        else:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 64 * 1024**2:
                return self.reply({}, 413)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            if path == "start-key" and sys.platform == "darwin":
                if ACTIVE:
                    return self.reply({}, 409)
                subprocess.run([str(Path(__file__).resolve().parent / "pointtake-start-key")],
                               check=True, timeout=2, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                return self.reply({})
            if path in ("desktop/window", "desktop/monitor"):
                if body not in (b"", b"require-panel"):
                    raise ValueError
                status = native.status()
                if status != "ready":
                    return self.reply({"error": native.HELP[status]}, 503)
                return self.record_desktop(path.split("/")[1], body == b"require-panel")
            match = re.fullmatch(f"({ID})/desktop/(stop|arm|frame)", path)
            if match:
                session = DESKTOP.get(ROOT / match[1])
                if not session or not session.started:
                    return self.reply({}, 409)
                if match[2] == "stop":
                    session.stopping = True
                elif match[2] == "arm":
                    if not session.arm():
                        return self.reply({}, 409)
                else:
                    # Serialize all saves and socket writes on the recording thread.
                    session.frames.append(time.time() * 1000)
                return self.reply({})
            if path == "new":
                return self.new_tab_or_share(body)
            match = re.fullmatch(f"({ID})/aside", path)
            if match:
                owner, _, marker = body.decode().partition("/")
                if not owner or ACTIVE.get(ROOT / match[1]) != owner:
                    return self.reply({}, 409)
                return self.reply(workspace.move_aside(marker, self.server.host))
            match = re.fullmatch(f"({ID})/points", path)
            if match:
                folder = ROOT / match[1]
                if folder in ACTIVE and folder not in DESKTOP and is_take(folder) and not media.recording(folder).is_file():
                    return pointer.serve(self, ROOT / "pointer.sock", json.loads(body), folder.name)
            match = re.fullmatch(f"({ID})/panel-theme", path)
            if match:
                pointer.set_theme(match[1], body.decode())
                return self.reply({})
            match = re.fullmatch(f"({ID})/(link|cursor)", path)
            if match:
                folder = ROOT / match[1]
                with LOCKS[folder]:
                    if folder not in ACTIVE or folder in DESKTOP or load(folder).get("surface") != "browser":
                        return self.reply({}, 409)
                    data = json.loads(body)
                    if match[2] == "link":
                        pointer.link(match[1], data)
                    else:
                        annotations.append_track(folder, data)
                return self.reply({})
            match = re.fullmatch(
                f"({ID})/(chunk|mark|annotate|place|frame|skip|finish|release|transcribe|export|open|folder|original|open-export|trash|restore)", path)
            if match:
                folder = ROOT / match[1]
                action = match[2]
                if action in ("transcribe", "export"):
                    return self.process_media(folder, action, body)
                lock = LOCKS[folder]
                if action in ("trash", "restore"):
                    if not lock.acquire(blocking=False):
                        return self.reply({}, 409)
                    try:
                        if folder in ACTIVE:
                            return self.reply({}, 409)
                        move_take(folder, action == "restore")
                    except FileExistsError:
                        return self.reply({}, 409)
                    except FileNotFoundError:
                        return self.reply({}, 404)
                    finally:
                        lock.release()
                    return self.reply({})
                with lock:
                    if not is_take(folder):
                        return self.reply({}, 404)
                    if folder in DESKTOP:
                        return self.reply({}, 409)
                    if action in ("finish", "release"):
                        if folder in ACTIVE and body != ACTIVE[folder].encode():
                            return self.reply({}, 409)
                        ACTIVE.pop(folder, None)
                        pointer.linked.discard(folder.name)
                        if action == "release":
                            return self.reply({})
                    if action in ("annotate", "place", "frame", "skip"):
                        with media.exclusive(folder):
                            result = change(folder, action, body)
                    else:
                        result = change(folder, action, body)
                return self.reply(result)
        return self.reply({}, 404)

    def do_GET(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except BlockingIOError:
            self.reply({}, 409)
        except (ValueError, FileNotFoundError):
            self.reply({}, 400)
        except (OSError, subprocess.SubprocessError, IndexError, KeyError):
            self.reply({}, 500)

    do_POST = do_GET


def launch(url):
    if "--no-browser" in sys.argv:
        print(url, flush=True)
        return
    if sys.platform == "darwin":
        # Launch Services only forwards --args to a new instance. Chrome hands
        # the app window off to the existing profile, keeping its tabs shareable.
        command = ["open", "-na", "Google Chrome", "--args"]
    else:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if not chrome:
            webbrowser.open(url)
            return
        command = [chrome]
    subprocess.Popen([*command, "--app=" + url], stdout=subprocess.DEVNULL,
                     stderr=subprocess.DEVNULL)


def serve(options=None):
    pointer.refresh_niri_socket()
    with (ROOT / "server.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            url = lock.read().strip()
            return native.record(url, options) if options else launch(url)
        # Only the lock owner may clear a stale shortcut socket after a crash.
        if (ROOT / "pointer.sock").is_socket():
            (ROOT / "pointer.sock").unlink()
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.host = "127.0.0.1:" + str(server.server_port)
            token = secrets.token_urlsafe(32)
            server.prefix = "/" + token + "/"
            url = "http://" + server.host + "/#" + token
            lock.truncate(0)
            lock.write(url)
            lock.flush()
            if options:
                # The command and the app share one session implementation.
                # A standalone command needs a listener only until save completes.
                thread = threading.Thread(target=server.serve_forever, args=(.05,))
                thread.start()
                try:
                    return native.record(url, options)
                finally:
                    server.shutdown()
                    thread.join()
                    # A dropped client must not interrupt the final remux.
                    with CAPTURE_LOCK:
                        pass
            launch(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


def main():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if sys.argv[1:] and sys.argv[1:] != ["--no-browser"]:
        import explore
        return explore.main(ROOT, listing, serve)
    serve()


if __name__ == "__main__":
    main()
