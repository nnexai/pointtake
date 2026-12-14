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

    def test_move_requires_current_recording_owner(self):
        take = json.loads(self.request("/test/new", b"record"))
        path = "/test/" + take["id"]
        marker = "a" * 32
        body = take["owner"] + "/" + marker
        with patch.object(app.workspace, "move_aside", return_value="") as move:
            self.request(path + "/aside", body, 403, Origin="http://example.org")
            self.request(path + "/aside", "wrong/" + marker, 409)
            self.request(path + "/aside", body)
            self.request(path + "/release", take["owner"])
            self.request(path + "/aside", body, 409)
            move.assert_called_once_with(marker)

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
            ipc.assert_not_called()

    def test_timestamp_requires_placement_at_original_time_before_export(self):
        take = json.loads(self.request("/test/new", b""))
        path = "/test/" + take["id"] + "/"
        self.request(path + "mark", '{"ms":123}')
        placement = {"index": 0, "ms": 123, "x": .5, "y": .7}
        self.request(path + "place", json.dumps(placement), 400)
        (self.root / take["id"] / "take.webm").touch()
        self.request(path + "export", "small", 400)
        for bad in [{"ms": 124}, {"index": -1}, {"index": True}, {"x": 2}]:
            self.request(path + "place", json.dumps({**placement, **bad}), 400)
        result = json.loads(self.request(path + "place", json.dumps(placement)))
        self.assertEqual(result["marks"], [{"ms": 123, "x": .5, "y": .7}])
        self.request(path + "place", json.dumps(placement), 400)
        with patch.object(media, "export") as export:
            self.request(path + "export", "small")
            self.assertEqual(export.call_args.args[1], result["marks"])

    def test_skip_only_matching_unplaced_time_before_export(self):
        take = json.loads(self.request("/test/new", b""))
        path = "/test/" + take["id"] + "/"
        self.request(path + "mark", '{"ms":100,"x":0,"y":1}')
        self.request(path + "mark", '{"ms":99999}')
        folder = self.root / take["id"]
        (folder / "take.webm").touch()
        self.request(path + "skip", '{"index":0,"ms":100}', 400)
        self.request(path + "skip", '{"index":1,"ms":999}', 400)
        updated = json.loads(self.request(path + "skip", '{"index":1,"ms":99999}'))
        self.assertEqual(updated["marks"], [{"ms": 100, "x": 0, "y": 1}])
        with patch.object(media, "export") as export:
            self.request(path + "export", "small")
            self.assertEqual(export.call_args.args[1], updated["marks"])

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

    def test_move_whole_folder_and_restore_without_overwrite(self):
        take = json.loads(self.request("/test/new", "record"))
        path = "/test/" + take["id"] + "/"
        folder = self.root / take["id"]
        dest = self.root / "Trash" / folder.name
        self.request(path + "chunk", b"sample")
        self.request(path + "mark", '{"ms":100,"x":0,"y":1}')
        self.request(path + "trash", "", 409)
        self.request(path + "finish", "", 409)
        self.request(path + "release", "wrong", 409)
        rows = json.loads(self.request("/test/takes"))
        self.assertTrue(rows[0]["active"])
        self.assertNotIn("owner", rows[0])
        with patch.object(media, "ffmpeg", side_effect=lambda *args: args[-1].write_bytes(b"sample")):
            self.request(path + "finish", take["owner"])
        (folder / "export").mkdir()
        (folder / "export/timeline.json").write_text("{}")
        for action in ("trash", "restore", "original", "folder", "open-export"):
            self.request(path + action, "", 403, Origin="http://example.org")
            self.request(path.replace("/test/", "/wrong/") + action, "", 403)
        self.request("/wrong/trash", code=403)
        self.request(path + "trash", code=404)
        with patch.object(app, "open_local") as opener:
            for action, target in [("original", "take.webm"), ("folder", ""), ("open-export", "export")]:
                self.request(path + action, "")
                opener.assert_called_with(folder / target)
        with patch.object(app.subprocess, "Popen") as opener:
            opener.return_value.wait.return_value = 1
            self.request(path + "original", "", 500)
        with app.LOCKS[folder]:  # Export holds this lock for its whole duration.
            self.request(path + "trash", "", 409)
        with patch.object(app, "move_take", side_effect=PermissionError):
            self.request(path + "trash", "", 500)
        self.assertTrue(folder.exists())
        self.request(path + "trash", "")
        self.assertEqual(dest.parent.stat().st_mode & 0o777, 0o700)
        self.request(path + "trash", "", 404)
        self.assertEqual(json.loads(self.request("/test/takes")), [])
        self.request(path + "take.webm", code=404)
        self.assertEqual(json.loads(self.request("/test/trash"))[0]["id"], folder.name)
        folder.mkdir()
        self.request(path + "restore", "", 409)
        self.assertTrue(dest.exists())
        folder.rmdir()
        self.request(path + "restore", "")
        self.request(path + "restore", "", 404)
        self.assertEqual(self.request(path + "take.webm"), b"sample")
        self.assertEqual(self.request(path + "export/timeline.json"), b"{}")
        self.assertEqual(app.load(folder)["marks"][0]["ms"], 100)
        dest.mkdir()
        self.request(path + "trash", "", 409)
        self.assertTrue(folder.exists())

    def test_interrupted_and_unsafe_paths(self):
        take = json.loads(self.request("/test/new", "record"))
        path = "/test/" + take["id"] + "/"
        folder = self.root / take["id"]
        self.request(path + "chunk", b"partial")
        self.request(path + "release", take["owner"])
        trash = self.root / "Trash"
        trash.symlink_to(self.root)
        self.request(path + "trash", "", 500)
        self.request("/test/trash", code=500)
        trash.unlink()
        self.request(path + "trash", "")
        self.request(path + "restore", "")
        self.assertEqual((folder / "stream.part").read_bytes(), b"partial")
        alias = self.root / ("b" * 32)
        alias.symlink_to(folder)
        self.request("/test/" + alias.name + "/trash", "", 404)
        self.assertTrue(alias.is_symlink())

    def test_portal_theme_and_fallback(self):
        with patch.object(app.sys, "platform", "linux"), patch.object(app.subprocess, "check_output") as call:
            for value, expected in [(0, None), (1, "dark"), (2, "light")]:
                call.return_value = f"(<uint32 {value}>,)\n"
                self.assertEqual(json.loads(self.request("/test/theme")), expected)
            call.side_effect = FileNotFoundError
            self.assertIsNone(json.loads(self.request("/test/theme")))
