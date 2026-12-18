import json
import subprocess
import sys
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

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


class LauncherTests(unittest.TestCase):
    def test_dedicated_window_on_both_desktops(self):
        url = "http://127.0.0.1:1234/#sample"
        with patch.object(app.subprocess, "Popen") as start, patch.object(app.sys, "argv", ["pointtake"]):
            with patch.object(app.sys, "platform", "darwin"):
                app.launch(url)
            self.assertEqual(start.call_args.args[0], ["open", "-na", "Google Chrome", "--args", "--app=" + url])
            with patch.object(app.sys, "platform", "linux"), patch.object(app.shutil, "which", return_value="chrome"):
                app.launch(url)
            self.assertEqual(start.call_args.args[0], ["chrome", "--app=" + url])
            with patch.object(app.sys, "argv", ["pointtake", "--no-browser"]), patch("builtins.print") as show:
                app.launch(url)
                show.assert_called_once_with(url, flush=True)
            self.assertEqual(start.call_count, 2)


class LocalServerTests(unittest.TestCase):
    def setUp(self):
        active = patch.dict(app.ACTIVE, clear=True)
        active.start()
        self.addCleanup(active.stop)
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

    def test_store_only_known_surface_kinds_and_keep_ownership(self):
        self.request("/test/new", "unexpected title", 400)
        self.assertFalse(list(self.root.iterdir()))
        for surface in ("window", "monitor", "browser"):
            take = json.loads(self.request("/test/new", surface))
            info = app.load(self.root / take["id"])
            self.assertEqual(info["surface"], surface)
            self.assertEqual(set(info), {"created", "marks", "surface"})
            path = "/test/" + take["id"] + "/release"
            self.request(path, "", 409)
            self.request(path, take["owner"])
        self.assertIn(b"getDisplayMedia", self.request("/capture.js"))

    def test_start_shortcut_requires_idle_local_recorder(self):
        with patch.object(app, "ACTIVE", {}), patch.object(app.sys, "platform", "darwin"), \
                patch.object(app.subprocess, "run") as run:
            self.request("/test/start-key", "", 403, Origin="http://example.org")
            lock = self.root / "server.lock"
            lock.write_text("https://example.org/#test")
            with self.assertRaises(app.pointer.Refused):
                app.pointer.start_recording(self.root)
            lock.write_text(f"http://{self.server.host}/#test")
            app.pointer.start_recording(self.root)
            run.assert_called_once()
            take = json.loads(self.request("/test/new", "window"))
            with self.assertRaisesRegex(app.pointer.Refused, "already active"):
                app.pointer.start_recording(self.root)
            self.request("/test/" + take["id"] + "/release", take["owner"])
            self.assertEqual(run.call_count, 1)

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
            move.assert_called_once_with(marker, self.server.host)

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

    def test_never_relay_captured_images_to_the_live_guide(self):
        take = json.loads(self.request("/test/new", b"window"))
        path = "/test/" + take["id"] + "/"
        panel = Mock()
        with patch.dict(app.pointer.panels, {take["id"]: panel}):
            self.request(path + "preview/3", b"frame", 403, Origin="http://example.org")
            self.request(path + "preview/3", b"frame", 404)
            self.request(path + "changes/0", code=404)
            self.request(path + "still/0", code=404)
            panel.send.assert_not_called()
        self.assertEqual([p.name for p in (self.root / take["id"]).iterdir()], ["info.json"])

    def test_find_changes_is_read_only_and_respects_the_playback_window(self):
        folder, path = self.replay([])
        times = [0, 1500, 8200, 8340, 12100, 12700]
        with patch.object(media, "frame_times", return_value=times), \
                patch.object(media, "scene_times", return_value={1500: None, 8340: (8200, [[.2, .4], [.4, .6]])}) as scan:
            result = json.loads(self.request(path + "changes/8250"))
            self.assertEqual(result, [dict(frame_ms=1500, ms=4250, change=None),
                                      dict(frame_ms=8340, ms=8340, change=[[.2, .4], [.4, .6]])])
            scan.assert_called_once_with(folder / "take.webm", [1500, 8200, 8340, 12100],
                                         limit=4, covered={8200})
            self.request(path + "changes/-1", code=404)
            self.request(path + "changes/0", "h", code=404)
            self.assertEqual([p.name for p in sorted(folder.iterdir())], ["info.json", "take.webm"])

    def test_tab_pointer_changes_require_an_active_tab_and_valid_samples(self):
        other = json.loads(self.request("/test/new", b"window"))
        self.request("/test/" + other["id"] + "/cursor", "[[10,0,1]]", 409)
        self.request("/test/" + other["id"] + "/release", other["owner"])
        take = json.loads(self.request("/test/new", b"browser"))
        path = "/test/" + take["id"] + "/"
        for invalid in ("[]", "[[-1]]", "[[true]]", "[[0,0]]", "[[0,2,1]]", "null"):
            self.request(path + "cursor", invalid, 400)
        self.request(path + "link", "true")
        self.request(path + "cursor", "[[10,0,1],[30]]")
        self.request(path + "release", take["owner"])
        self.assertNotIn(take["id"], app.pointer.linked)
        self.request(path + "cursor", "[[40]]", 409)
        self.assertEqual(json.loads(self.request(path + "pointer")), [[10, 0, 1], [30]])

    def test_only_one_take_can_own_live_shortcuts(self):
        self.assertFalse(json.loads(self.request("/test/recording")))
        with app.CAPTURE_LOCK:
            self.request("/test/new", b"browser", 409)
        take = json.loads(self.request("/test/new", b"browser"))
        self.assertTrue(json.loads(self.request("/test/recording")))
        self.request("/test/new", b"window", 409)
        self.request("/test/" + take["id"] + "/release", "wrong", 409)
        self.request("/test/new", b"monitor", 409)
        self.assertEqual(len(json.loads(self.request("/test/takes"))), 1)
        self.request("/test/" + take["id"] + "/release", take["owner"])
        self.assertFalse(json.loads(self.request("/test/recording")))

    def test_desktop_session_orders_delayed_ink_and_rejects_competing_commands(self):
        # Use real HTTP, pipes and lifecycle with no devices or platform UI.
        worker = """
import json, sys, time
from pathlib import Path
Path('stream.part').write_bytes(b'sample')
print(json.dumps(dict(started=round(time.time()*1000)-900, frame=[1280,720])), flush=True)
for ms, size in [(250, [800,600]), (750, [1280,720])]:
    print(json.dumps(dict(ms=ms, size=size, rect=[0,0,*size], cursor=None)), flush=True)
sys.stdin.read()
"""
        control = """
import json, sys
opts = json.loads(input())
print('ready', flush=True)
for line in sys.stdin:
    event = json.loads(line)
    if 'arm' in event:
        print(json.dumps(dict(output='test', frame=opts['frame'], at=opts['started']+650,
                              size=[800,600], x=.25, y=.75)), flush=True)
    if 'flush' in event:
        print(json.dumps(dict(output='test', frame=opts['frame'], at=opts['started']+450,
                              size=[800,600], x=0, y=0, strokes=[[[0,0,0],[1,1,145]]])), flush=True)
        print('flushed', flush=True)
"""
        panel_class = app.pointer.PanelProcess

        def panel(options):
            helper = panel_class.__new__(panel_class)
            helper.writer = threading.Lock()
            helper.partial = b""
            helper.process = subprocess.Popen([sys.executable, "-c", control], stdin=subprocess.PIPE,
                                              stdout=subprocess.PIPE, bufsize=0)
            helper.send(json.dumps(options).encode())
            return helper

        def finish(folder):
            (folder / "stream.part").rename(folder / "take.webm")

        conn = HTTPConnection(self.server.host, timeout=5)
        self.addCleanup(conn.close)
        with patch.object(app.native, "status", return_value="ready"), \
                patch.object(app.native, "command", return_value=[sys.executable, "-c", worker]), \
                patch.object(app.pointer, "PanelProcess", side_effect=panel), \
                patch.object(app.media, "finalize", side_effect=finish):
            conn.request("POST", "/test/desktop/window", "", {"Origin": "http://" + self.server.host})
            with conn.getresponse() as response:
                self.assertEqual(response.status, 200)
                take = json.loads(response.readline())
                path = "/test/" + take["id"] + "/"
                while json.loads(response.readline()).get("guide") != "ready":
                    pass
                self.request("/test/new", "browser", 409)
                self.request("/test/desktop/monitor", "", 409)
                self.request("/test/" + "0"*32 + "/desktop/stop", "", 409)
                self.request(path + "release", take["owner"], 409)
                self.request(path + "mark", '{"ms":100}', 409)
                self.request(path + "desktop/arm", "")
                while "mark" not in json.loads(response.readline()):
                    pass
                self.request(path + "desktop/frame", "")
                self.request(path + "desktop/stop", "")
                saved = json.loads(response.read().splitlines()[-1])
        self.assertEqual(saved, dict(finished=take["id"], cancelled=False, error=None))
        data = app.load(self.root / take["id"])
        drawing, point, stamp = data["marks"]
        self.assertEqual(drawing["strokes"], [[[.125, 0, 0], [.875, 1, 145]]])
        self.assertEqual((drawing["ms"], point["ms"], stamp["kind"]), (450, 650, "frame"))
        self.assertEqual((drawing["until_ms"], point["until_ms"]), (750, 750))
        self.assertFalse((self.root / "pointer.sock").exists())
        self.assertFalse(app.ACTIVE or app.DESKTOP or app.CAPTURE_LOCK.locked())

    def test_cancelled_system_picker_leaves_no_take_or_active_session(self):
        cancel = 'print(\'{"cancelled":true}\', flush=True)'
        with patch.object(app.native, "status", return_value="ready"), \
                patch.object(app.native, "command", return_value=[sys.executable, "-c", cancel]):
            result = json.loads(self.request("/test/desktop/monitor", ""))
        self.assertEqual(result, dict(finished=None, cancelled=True, error=None))
        self.assertFalse(list(self.root.iterdir()))
        self.assertFalse(app.ACTIVE or app.DESKTOP or app.CAPTURE_LOCK.locked())

    def test_annotate_any_frame_rejects_stale_edits_and_preserves_old_exports(self):
        folder, path = self.replay([{"ms": 100, "kind": "frame"}])
        dest = folder / "export"
        dest.mkdir()
        (dest / "timeline.json").write_text('{"segments":[],"marks":[]}')
        drawing = dict(ms=50, x=0, y=1, strokes=[[[0, 1, 0], [.2, .4, 10]]])
        payload = json.dumps(dict(mark=drawing, edit=0))
        with patch.object(media, "duration", return_value=200):
            self.request(path + "annotate", json.dumps(dict(mark=dict(drawing, ms=220), edit=0)), 400)
            result = json.loads(self.request(path + "annotate", payload))
            self.request(path + "annotate", payload, 400)
        self.assertEqual(result["marks"], [drawing, {"ms": 100, "kind": "frame"}])
        self.assertEqual(result["edit"], 1)
        self.assertEqual(media.saved(folder)["revision"], "0/1/1")
        self.assertFalse(media.saved(folder)["export_current"])
        self.assertEqual(json.loads((dest / "timeline.json").read_text())["marks"], [])

    def test_screen_capture_kit_original_remains_mp4(self):
        folder = self.root / ("a" * 32)
        folder.mkdir()
        app.save(folder, {"created": 1, "marks": []})
        (folder / "stream.mp4").write_bytes(b"sample")
        with patch.object(media, "ffmpeg", side_effect=lambda *args: args[-1].write_bytes(b"indexed")):
            media.finalize(folder)
        self.assertTrue(app.describe(folder)["ready"])
        self.assertEqual(app.describe(folder)["video"], "take.mp4")
        self.assertEqual(self.request("/test/" + folder.name + "/take.mp4"), b"indexed")
        self.assertFalse((folder / "stream.mp4").exists())

    def test_legacy_time_exports_without_repair_and_can_still_be_refined(self):
        take = json.loads(self.request("/test/new", b""))
        path = "/test/" + take["id"] + "/"
        self.request(path + "mark", '{"ms":123}')
        placement = {"index": 0, "ms": 123, "x": .5, "y": .7}
        self.request(path + "place", json.dumps(placement), 400)
        (self.root / take["id"] / "take.webm").touch()
        with patch.object(media, "export") as export:
            self.request(path + "export", "small")
            self.assertEqual(export.call_args.args[1], [{"ms": 123, "kind": "frame"}])
        for bad in [{"ms": 124}, {"index": -1}, {"index": True}, {"x": 2}]:
            self.request(path + "place", json.dumps({**placement, **bad}), 400)
        result = json.loads(self.request(path + "place", json.dumps(placement)))
        self.assertEqual(result["marks"], [{"ms": 123, "x": .5, "y": .7}])
        self.request(path + "place", json.dumps(placement), 400)
        with patch.object(media, "export") as export:
            self.request(path + "export", "small")
            self.assertEqual(export.call_args.args[1], result["marks"])

    def test_whole_frame_is_timed_linked_and_unmarked(self):
        folder, path = self.replay([{"ms": 100}, {"ms": 150, "x": .5, "y": .4}])
        self.request(path + "frame", '{"index":0,"ms":101}', 400)
        self.request(path + "frame", '{"index":0,"ms":100,"x":1,"y":1}', 400)
        self.request(path + "frame", '{"index":1,"ms":150}', 400)
        self.request(path + "frame", '{"index":0,"ms":100}')
        self.request(path + "skip", '{"index":0,"ms":100}', 400)
        self.assertEqual(app.load(folder)["marks"][0], {"ms": 100, "kind": "frame"})
        row = dict(start_ms=10, end_ms=250, text="Sample", marks=[])
        with patch.object(media, "transcribe", return_value=([row], "small")), \
                patch.object(media, "frame_times", return_value=[80, 120]), \
                patch.object(media, "storyboard", return_value=[]), patch.object(media, "screenshot") as shot:
            self.request(path + "export", '{"engine":"small","revision":"0/0"}')
            self.assertEqual(shot.call_args_list[0].args[2:], (80, None))
            self.assertEqual(shot.call_args_list[1].args[3]["x"], .5)
        timeline = json.loads((folder / "export/timeline.json").read_text())
        self.assertEqual(timeline["segments"][0]["marks"], [1, 2])
        self.assertEqual(timeline["marks"][0], dict(ms=100, kind="frame", frame_ms=80,
                                                     image="mark-001.jpg", id=1, segment=1))
        text = (folder / "export/walkthrough.md").read_text()
        self.assertIn("whole frame", text)
        self.assertIn("[Frame 1](mark-001.jpg) [Mark 2](mark-002.jpg)", text)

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

    def replay(self, marks):
        folder = self.root / ("a" * 32)
        folder.mkdir()
        (folder / "take.webm").touch()
        app.save(folder, {"created": 1, "marks": marks})
        return folder, "/test/" + folder.name + "/"

    def test_speech_independent_of_pending_marks_and_stale_clients(self):
        folder, path = self.replay([{"ms": 100}])
        request = json.dumps(dict(engine="small", revision="0/0"))
        row = dict(start_ms=10, end_ms=200, text="Sample", marks=[])
        with patch.object(media, "transcribe", return_value=([row], "small")) as recognize:
            with app.PROCESSING:
                self.request(path + "transcribe", request, 409)
            with app.LOCKS[folder]:
                self.request(path + "transcribe", request, 409)
                self.request(path + "trash", "", 409)
            self.request(path + "transcribe", request)
            self.request(path + "transcribe", request, 412)
            self.request(path + "export", request, 412)
            recognize.assert_called_once()
        self.assertFalse((folder / "export").exists())
        result = json.loads(self.request(path + "transcript"))
        self.assertEqual(result["speech"]["segments"], [dict(row, marks=[1])])
        self.assertEqual(media.saved(folder)["speech"]["segments"], [row])
        self.assertEqual(result["revision"], "1/0")
        self.assertTrue(app.describe(folder)["transcribed"])
        with patch.object(media, "export") as export:
            self.request(path + "export", json.dumps(dict(engine="small", revision="1/0")))
            self.assertEqual(export.call_args.args[1], [{"ms": 100, "kind": "frame"}])
        self.request(path + "trash", "")
        self.request(path + "restore", "")
        self.assertEqual(json.loads(self.request(path + "transcript")), result)

    def test_retranscribing_keeps_export_snapshot_distinct(self):
        folder, path = self.replay([])
        row = dict(start_ms=5, end_ms=250, text="Sample", marks=[])
        with patch.object(media, "transcribe", return_value=([row], "small")), patch.object(
                media, "frame_times", return_value=[80]), patch.object(media, "screenshot"):
            self.request(path + "export", '{"engine":"small","revision":"0/0"}')
            self.assertTrue(media.saved(folder)["export_current"])
            timeline = folder / "export/timeline.json"
            first = timeline.read_bytes()
            self.request(path + "transcribe", '{"engine":"small","revision":"1/1"}')
            self.assertFalse(media.saved(folder)["export_current"])
            self.request(path + "export", '{"engine":"small","revision":"2/1"}')
            self.assertTrue(media.saved(folder)["export_current"])
            self.assertEqual(timeline.read_bytes(), first)
            latest = folder / "export-2/timeline.json"
            self.assertEqual(json.loads(latest.read_text())["transcript_version"], 2)
            latest.write_text("invalid")
            self.assertEqual(media.saved(folder)["speech"]["segments"], [row])

    def test_reused_transcript_number_does_not_imply_matching_export(self):
        folder, _ = self.replay([])
        row = dict(start_ms=5, end_ms=250, text="Sample", marks=[])
        with patch.object(media, "transcribe", return_value=([row], "small")), patch.object(
                media, "frame_times", return_value=[80]), patch.object(media, "screenshot"):
            media.export(folder, [dict(ms=100, x=0.5, y=0.5)], "small")
        timeline = folder / "export/timeline.json"
        original = timeline.read_bytes()
        self.assertEqual(json.loads(original)["segments"][0]["marks"], [1])
        self.assertTrue(media.saved(folder)["export_current"])
        (folder / "transcript-1.json").unlink()
        self.assertTrue(media.saved(folder)["export_current"])
        with patch.object(media, "transcribe", return_value=([dict(row, text="Changed", marks=[])], "small")):
            media.recognize(folder, "small")
        self.assertFalse(media.saved(folder)["export_current"])
        self.assertEqual(timeline.read_bytes(), original)

    def test_bad_output_does_not_replace_good_text(self):
        folder, path = self.replay([])
        row = dict(start_ms=10, end_ms=200, text="Sample", marks=[])
        with patch.object(media, "transcribe", return_value=([row], "small")):
            media.recognize(folder, "small")
        original = self.request(path + "transcript")
        for bad in ([], [{}], [dict(row, text=" ")], [dict(row, text=42)],
                    [dict(row, start_ms=True)], [dict(row, end_ms=0)],
                    [row, dict(row, start_ms=1)], [dict(row, marks=[2])]):
            with patch.object(media, "transcribe", return_value=(bad, "small")):
                self.request(path + "transcribe", '{"engine":"small","revision":"1/0"}', 400)
            self.assertEqual(self.request(path + "transcript"), original)
        self.assertEqual(media.versions(folder), (1, 0))

    def test_legacy_relink_and_numbered_exports(self):
        folder, path = self.replay([dict(ms=100, x=0.5, y=0.5)])
        legacy = folder / "export"
        legacy.mkdir()
        row = dict(start_ms=10, end_ms=200, text="Sample", marks=[7])
        timeline = legacy / "timeline.json"
        timeline.write_text(json.dumps(dict(segments=[row], engine="small", requested_engine="turbo")))
        original = timeline.read_bytes()
        self.assertTrue(media.saved(folder)["export_current"])
        with patch.object(media, "transcribe") as recognize, patch.object(
                media, "frame_times", return_value=[80]), patch.object(media, "screenshot") as frame:
            self.request(path + "export", '{"engine":"parakeet","revision":"0/1"}')
            recognize.assert_not_called()
            frame.assert_called_once()
            self.request(path + "export", '{"engine":"parakeet","revision":"0/1"}', 412)
        result = json.loads((folder / "export-2/timeline.json").read_text())
        self.assertEqual(result["segments"], [dict(row, marks=[1])])
        self.assertEqual(result["marks"][0]["frame_ms"], 80)
        self.assertEqual((result["engine"], result["requested_engine"]), ("small", "turbo"))
        self.assertEqual(timeline.read_bytes(), original)
        with patch.object(app, "open_local") as opened:
            self.request(path + "open-export", "")
            opened.assert_called_once_with(folder / "export-2")

    def test_export_retry_after_frame_failure_reuses_even_silence(self):
        folder, path = self.replay([])
        with patch.object(media, "transcribe", return_value=([], "small")) as recognize, patch.object(
                media, "frame_times", return_value=[80]), patch.object(
                media, "screenshot", side_effect=[OSError(), None]):
            self.request(path + "export", '{"engine":"small","revision":"0/0"}', 500)
            self.assertEqual(media.versions(folder), (1, 0))
            self.request(path + "export", '{"engine":"turbo","revision":"1/0"}')
            recognize.assert_called_once()
        self.assertEqual(media.versions(folder), (1, 1))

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
