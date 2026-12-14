import json
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import media
import pointtake as app


class TimelineTests(unittest.TestCase):
    def test_speech_onset_at_a_boundary(self):
        rows = [{"start_ms": 0, "end_ms": 5000, "marks": []},
                {"start_ms": 5000, "end_ms": 6800, "marks": []}]
        marks = [{"ms": t} for t in (4100, 4800, 5000)]
        media.link_marks(rows, marks)
        self.assertEqual([m["segment"] for m in marks], [1, 2, 2])

    def test_selects_displayed_frame_including_static_intervals(self):
        frames = [25, 144, 5220]
        self.assertEqual([media.select_frame(frames, t) for t in (0, 144, 5200, 9000)],
                         [25, 144, 144, 5220])

    def test_links_and_silence(self):
        rows = [{"start_ms": 1000, "end_ms": 3000, "text": "Example", "marks": []}]
        marks = [{"ms": t, "x": 0.25, "y": 0.5} for t in (0, 2000, 9000)]
        media.link_marks(rows, marks)
        self.assertEqual(rows[0]["marks"], [1, 2])
        self.assertNotIn("segment", marks[2])
        with TemporaryDirectory() as tmp:
            dest = Path(tmp)
            media.write_report(dest, rows, marks, None)
            text = (dest / "walkthrough.md").read_text()
            report = json.loads((dest / "timeline.json").read_text())
            self.assertEqual(report["segments"], rows)
            for m in report["marks"]:
                self.assertIn(f"]({m['image']})", text)
            self.assertIn("00:02.000", text)

    def test_ranges(self):
        for spec, expected in [("0-0", (0, 0)), ("2-", (2, 9)), ("-3", (7, 9)),
                               ("-50", (0, 9)), ("4-12", (4, 9))]:
            self.assertEqual(app.byte_range("bytes=" + spec, 10), expected)
        for spec in ("-", "3-1", "10-", "9-9,1-2", "-0"):
            with self.assertRaises(ValueError):
                app.byte_range("bytes=" + spec, 10)


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        root = patch.object(app, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), app.Handler)
        self.server.host = f"127.0.0.1:{self.server.server_port}"
        self.server.prefix = "/test/"
        thread = threading.Thread(target=self.server.serve_forever, args=(.01,))
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(self.server.shutdown)

    def request(self, path, body=None, code=200, **headers):
        conn = HTTPConnection(self.server.host, timeout=5)
        headers.setdefault("Origin", "http://" + self.server.host)
        conn.request("GET" if body is None else "POST", path, body, headers)
        res = conn.getresponse()
        data = res.read()
        conn.close()
        self.assertEqual(res.status, code)
        return data

    def test_origin_host_capability_and_paths(self):
        self.request("/test/new", b"", 403, Origin="http://example.org")
        self.request("/test/takes", code=403, Host="example.org")
        self.request("/takes", code=403)
        self.request("/test/../info.json", code=404)
        self.assertFalse(list(self.root.iterdir()))

    def test_shortcut_requires_session_and_an_unfinished_take(self):
        take = json.loads(self.request("/test/new", b""))
        path = "/test/" + take["id"] + "/points"
        with patch.object(app.pointer, "niri", return_value=[[]]) as ipc:
            self.request(path, "[640,480]", 403, Origin="http://example.org")
            self.request(path, "null", 400)
            self.request(path, "[640,0]", 400)
            ipc.assert_not_called()
            self.request(path, "[640,480]", 400)
            self.assertFalse((self.root / "pointer.sock").exists())
            (self.root / take["id"] / "take.webm").touch()
            self.request(path, "[640,480]", 404)
            ipc.assert_called_once_with("Casts")

    def test_incremental_save_recovery_and_seek(self):
        take = json.loads(self.request("/test/new", b""))
        folder = self.root / take["id"]
        path = "/test/" + take["id"] + "/"
        for chunk in (b"abc", b"def"):
            self.request(path + "chunk", chunk)
        self.assertEqual((folder / "stream.part").read_bytes(), b"abcdef")
        mark = {"x": 1, "y": 0, "ms": 2500}
        self.request(path + "mark", json.dumps(mark))
        for bad in [{"x": -1}, {"y": 1.1}, {"ms": -1}, {"x": True}, {"y": float('nan')}]:
            self.request(path + "mark", json.dumps({**mark, **bad}), 400)
        self.assertEqual(json.loads(self.request("/test/takes"))[0]["marks"], [mark])
        with patch.object(media, "ffmpeg", side_effect=OSError):
            self.request(path + "finish", b"", 500)
        self.assertTrue((folder / "stream.part").exists())
        with patch.object(media, "ffmpeg", side_effect=lambda *args: args[-1].write_bytes(b"abcdef")):
            saved = json.loads(self.request(path + "finish", b""))
        self.assertTrue(saved["ready"])
        self.assertEqual(self.request(path + "take.webm", code=206, Range="bytes=3-"), b"def")
        self.request(path + "take.webm", code=416, Range="bytes=7-")
        self.request(path + "chunk", b"ghi", 400)
        self.assertEqual(self.request(path + "take.webm"), b"abcdef")

    def test_export_engine_selection_and_preserving_previous_export(self):
        self.assertIn("small", json.loads(self.request("/test/engines"))["choices"])
        take = json.loads(self.request("/test/new", b""))
        folder = self.root / take["id"]
        path = "/test/" + take["id"] + "/export"
        (folder / "take.webm").touch()
        self.request(path, b"/some/path", 400)
        with patch.object(media, "export") as export:
            self.request(path, b"turbo")
            export.assert_called_once_with(folder, [], "turbo")
            (folder / "export").mkdir()
            self.request(path, b"parakeet")
            export.assert_called_once()
