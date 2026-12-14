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

import media
import pointer

ROOT = Path(os.environ.get("POINTTAKE_HOME", Path.home() / ".local/share/pointtake")).resolve()
WEB = Path(__file__).resolve().parent / "web"
LOCKS = defaultdict(threading.Lock)
EXPORT = threading.Lock()
ID = r"[a-f0-9]{32}"


def save(folder, data):
    tmp = folder / "info.tmp"
    tmp.write_text(json.dumps(data))
    tmp.replace(folder / "info.json")


def load(folder):
    return json.loads((folder / "info.json").read_text())


def describe(folder):
    info = load(folder)
    video = folder / "take.webm"
    return dict(info, id=folder.name, ready=video.exists(),
                size=video.stat().st_size if video.exists() else 0,
                exported=(folder / "export").is_dir())


def valid_mark(m):
    return (isinstance(m, dict) and set(m) == {"ms", "x", "y"}
            and type(m["ms"]) is int and 0 <= m["ms"] < 2**53
            and all(type(m[k]) in (int, float) and 0 <= m[k] <= 1 for k in ("x", "y")))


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


def change(folder, action, body):
    if (folder / "take.webm").exists():
        if action == "export":
            requested = body.decode() if body else media.engines()["default"]
            if requested not in ("small", "turbo", "parakeet"):
                raise ValueError
            with EXPORT:
                if not (folder / "export").exists():
                    media.export(folder, load(folder)["marks"], requested)
        elif action == "open":
            dest = folder / "export" if (folder / "export").exists() else folder
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", dest])
        else:
            raise ValueError
    elif action == "chunk" and body:
        with (folder / "stream.part").open("ab") as stream:
            stream.write(body)
        return {}
    elif action == "mark":
        mark = json.loads(body)
        if not valid_mark(mark):
            raise ValueError
        data = load(folder)
        data["marks"].append(mark)
        save(folder, data)
        return {}
    elif action == "finish":
        media.finalize(folder)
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

    def handle_request(self):
        post = self.command == "POST"
        if self.headers.get("Host") != self.server.host or (
                post and self.headers.get("Origin") != "http://" + self.server.host):
            return self.reply({}, 403)
        if not post and self.path in ("/", "/style.css", "/app.js", "/icon.svg"):
            return self.serve_file(WEB / (self.path[1:] or "index.html"))
        if not self.path.startswith(self.server.prefix):
            return self.reply({}, 403)
        path = self.path[len(self.server.prefix):]
        if not post:
            if path == "engines":
                return self.reply(media.engines())
            if path == "shortcut":
                return self.reply(pointer.available())
            if path == "takes":
                listing = [describe(p) for p in ROOT.iterdir()
                           if re.fullmatch(ID, p.name) and (p / "info.json").is_file()]
                return self.reply(sorted(listing, key=lambda x: -x["created"]))
            match = re.fullmatch(f"({ID})/(take[.]webm|export/timeline[.]json)", path)
            if match:
                return self.serve_file(ROOT / match[1] / match[2])
        else:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 <= size <= 64 * 1024**2:
                return self.reply({}, 413)
            body = self.rfile.read(size)
            if len(body) != size:
                raise ValueError
            if path == "new":
                folder = ROOT / uuid.uuid4().hex
                folder.mkdir(mode=0o700)
                save(folder, {"created": int(time.time() * 1000), "marks": []})
                return self.reply(describe(folder))
            match = re.fullmatch(f"({ID})/points", path)
            if match:
                folder = ROOT / match[1]
                if (folder / "info.json").is_file() and not (folder / "take.webm").exists():
                    return pointer.serve(self, ROOT / "pointer.sock", json.loads(body))
            match = re.fullmatch(f"({ID})/(chunk|mark|finish|export|open)", path)
            if match and (ROOT / match[1] / "info.json").exists():
                folder = ROOT / match[1]
                with LOCKS[folder]:
                    result = change(folder, match[2], body)
                return self.reply(result)
        return self.reply({}, 404)

    def do_GET(self):
        try:
            self.handle_request()
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (ValueError, FileNotFoundError):
            self.reply({}, 400)
        except (OSError, subprocess.SubprocessError, IndexError, KeyError):
            self.reply({}, 500)

    do_POST = do_GET


def launch(url):
    if "--no-browser" in sys.argv:
        print(url, flush=True)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-a", "Google Chrome", url])
    else:
        chrome = shutil.which("google-chrome") or shutil.which("chromium")
        if chrome:
            subprocess.Popen([chrome, "--app=" + url], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL)
        else:
            webbrowser.open(url)


def main():
    os.umask(0o077)
    ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (ROOT / "server.lock").open("a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            lock.seek(0)
            launch(lock.read().strip())
            return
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
            launch(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
