"""Only synthetic IPC and gestures. No running compositor required."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import Mock, patch

import pointer


CAST = {"stream_id": 1, "kind": "PipeWire", "target": {"Window": {"id": 2}},
        "is_dynamic_target": False, "is_active": True}
OUTPUT = {"name": "sample", "logical": {"width": 1440, "height": 900, "scale": 2}}
WINDOW = {"id": 2, "is_focused": True, "is_floating": False,
          "layout": {"window_size": [1440, 900], "tile_pos_in_workspace_view": None}}


class PointerTests(unittest.TestCase):
    def test_layout_hint_exposes_only_binding(self):
        config = 'private\nMod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }'
        self.assertEqual(pointer.binding(config, "English (Colemak-DH ISO)"),
                         "Super+Shift+M (physical H on Colemak-DH)")
        self.assertEqual(pointer.binding(config, "English (US)"), "Super+Shift+M (physical M on US)")
        self.assertNotIn("Super", pointer.binding("// " + config.splitlines()[1], "English (US)"))

    def test_no_session_and_wrong_focus_notify(self):
        with patch.dict(os.environ), patch.object(pointer, "notify") as feedback:
            for exc, message in [(FileNotFoundError(), "Start recording"),
                                 (pointer.Refused("Focus the window"), "Focus the window")]:
                with patch.object(pointer, "mark", side_effect=exc):
                    self.assertEqual(pointer.main(), 1)
                    self.assertIn(message, feedback.call_args.args[0])

    def test_missing_notification_service_reports_only_the_result(self):
        with patch.object(pointer.subprocess, "run", side_effect=OSError) as run, \
                patch.object(pointer.sys, "stderr", new_callable=StringIO) as error:
            pointer.notify("Saved.")
            self.assertEqual(error.getvalue(), "Saved.\n")
            self.assertEqual(run.call_args.kwargs["stderr"], pointer.subprocess.DEVNULL)

    def test_scaled_fullscreen_and_floating(self):
        self.assertEqual(pointer.window_bounds(WINDOW, OUTPUT, [1728, 1080]),
                         ("sample", 0, 0, 1440, 900))
        floating = dict(WINDOW, is_floating=True, layout={
            "window_size": [640, 480], "tile_pos_in_workspace_view": [32.5, 50.5],
            "window_offset_in_tile": [1.5, 1.5]})
        self.assertEqual(pointer.window_bounds(floating, OUTPUT, [1280, 960]),
                         ("sample", 34, 52, 640, 480))

    def test_reject_uncertain_geometry(self):
        with self.assertRaises(ValueError):
            pointer.window_bounds(WINDOW, OUTPUT, [1920, 1080])
        with self.assertRaises(ValueError):
            pointer.window_bounds(dict(WINDOW, layout={"window_size": [720, 900]}),
                             OUTPUT, [1440, 1800])

    def test_only_one_fixed_active_window(self):
        self.assertEqual(pointer.target([CAST]), [1, 2])
        for casts in ([], [CAST, CAST], [dict(CAST, is_dynamic_target=True)],
                      [dict(CAST, is_active=False)], [dict(CAST, target={"Output": {}})]):
            with self.assertRaises((ValueError, KeyError)):
                pointer.target(casts)

    def test_unmatched_share_never_guesses_or_claims_to_have_saved_a_point(self):
        for info, force, confirmed in [({"native": True}, False, True), ({"tab": True}, False, True),
                                       ({"tab": False}, False, False), ({"tab": False}, True, True)]:
            with patch.object(pointer.socket, "socket") as connect, patch.object(pointer, "niri") as ipc:
                client = connect.return_value.__enter__.return_value
                client.makefile.return_value.readline.return_value = json.dumps(info)
                client.recv.return_value = b"t" if force else b"p"
                if confirmed:
                    self.assertTrue(pointer.mark("sample", force))
                    event = json.loads(client.sendall.call_args.args[0])
                    self.assertEqual(event.pop("at"), pointer.PRESSED)
                    self.assertEqual(event, {} if force else {"hover": True})
                else:
                    with self.assertRaisesRegex(pointer.Refused, "link"):
                        pointer.mark("sample")
                    client.sendall.assert_not_called()
                ipc.assert_not_called()

    def test_old_server_cannot_claim_success(self):
        with patch.object(pointer.socket, "socket") as connect:
            client = connect.return_value.__enter__.return_value
            client.makefile.return_value.readline.return_value = "[[1,2],[640,480]]"
            with self.assertRaisesRegex(pointer.Refused, "restart"):
                pointer.mark("sample")
            client.sendall.assert_not_called()

    def test_a_frozen_panel_cannot_block_a_recording_thread(self):
        # A helper that never reads commands will eventually fill its pipe.
        with tempfile.TemporaryDirectory() as tmp, patch.object(pointer.sys, "platform", "darwin"), \
                patch.object(pointer, "__file__", str(Path(tmp) / "pointer.py")):
            script = Path(tmp) / "pointtake-mark"
            script.write_text("#!/usr/bin/env python3\nimport time\ntime.sleep(5)\n")
            script.chmod(0o700)
            panel = pointer.PanelProcess({})
            try:
                self.assertFalse(os.get_blocking(panel.process.stdin.fileno()))
                with self.assertRaises(TimeoutError):
                    panel.send(b"x" * (2 * 1024 * 1024))
            finally:
                panel.close()
            with self.assertRaises(BrokenPipeError):
                panel.send(b"done")

    def test_partial_drawing_leaves_the_recorder_free_to_handle_stop(self):
        receive, send = os.pipe()
        with os.fdopen(receive, "rb", buffering=0) as source, os.fdopen(send, "wb", buffering=0) as sink:
            panel = pointer.PanelProcess.__new__(pointer.PanelProcess)
            panel.process = Mock(stdout=source)
            panel.partial = b""
            sink.write(b"ready\n{\"strokes\":")
            self.assertEqual(panel.packets(), [b"ready"])
            for _ in range(32):
                sink.write(b" " * 2048)
                self.assertEqual(panel.packets(), [])
            sink.write(b"[]}\nstop\n")
            mark, command = panel.packets()
            self.assertEqual(json.loads(mark), {"strokes": []})
            self.assertEqual(command, b"stop")
            self.assertFalse(panel.partial)
            panel.partial = b"x" * 262144
            sink.write(b"x")
            with self.assertRaises(ValueError):
                panel.packets()

    def test_desktop_pipe_mark_time_and_stop(self):
        # Real pipes with both launch paths. Queue stop in the same write as
        # the last event to catch read-ahead blocking select indefinitely.
        helper = r'''#!/usr/bin/env python3
import json, sys, time
options = json.loads(input())
assert options["frame"] == [640, 480] and options["started"] == 10
assert not options["monitor"] and options["source"] is None
print("ready", flush=True)
print(json.dumps({"command": "arm"}), flush=True)
print(json.dumps(dict(output="sample", at=time.time()*1000, frame=options["frame"])) + "\nstop", flush=True)
assert json.loads(input())["reply"] == "t"
'''
        class Recorder(BytesIO):
            def write(self, data):
                event = json.loads(data)
                if "token" in event:
                    pointer.pending[event["token"]].put(b"p" if "x" in event else b"t")
                return super().write(data)

        for platform in ("darwin", "linux"):
            left, right = socket.socketpair()
            with self.subTest(platform=platform), left, right, tempfile.TemporaryDirectory() as tmp, \
                    patch.object(pointer.sys, "platform", platform), \
                    patch.object(pointer, "__file__", str(Path(tmp) / "pointer.py")), \
                    patch.dict(os.environ, NIRI_SOCKET="sample", WAYLAND_DISPLAY="sample"):
                script = Path(tmp) / ("pointtake-mark" if platform == "darwin" else "controls.py")
                script.write_text(helper)
                script.chmod(0o700)
                path = Path(tmp) / "pointer.sock"
                handler = Mock(wfile=Recorder(), connection=left)
                req = dict(tab=True, frame=[640, 480], started=10)
                pointer.linked.add("sample")
                thread = threading.Thread(target=pointer.serve, args=(handler, path, req, "sample"))
                thread.start()
                thread.join(4)
                if thread.is_alive():
                    right.close()
                    thread.join(2)
                    self.fail("Panel failed to stop")
                start, panel, mark, stamp, stop = map(json.loads, handler.wfile.getvalue().splitlines())
                self.assertEqual(start["ready"], "tab")
                self.assertEqual(panel, {"panel": True})
                self.assertEqual(mark, {"arm": True})
                self.assertNotIn("x", stamp)
                self.assertEqual(stop, {"stop": True})
                self.assertFalse(path.exists())
                self.assertNotIn("sample", pointer.panels)

    def test_mac_commands_never_mark_on_linux(self):
        with patch.object(pointer.sys, "platform", "linux"), patch.object(pointer, "notify"), \
                patch.object(pointer, "mark") as mark:
            for flag in ("--start-recording", "--mark-mode", "--stop-recording"):
                with patch.object(pointer.sys, "argv", ["pointtake", flag]):
                    self.assertEqual(pointer.main(), 1)
            mark.assert_not_called()

    def test_mac_shortcuts_arm_without_marking_and_stop(self):
        helper = '''#!/usr/bin/env python3
import json, sys
json.loads(input())
print("ready", flush=True)
sys.stdin.read()
'''
        panel_ready = threading.Event()
        class Recorder(BytesIO):
            def write(self, data):
                if json.loads(data) == {"panel": True}:
                    panel_ready.set()
                return super().write(data)

        left, right = socket.socketpair()
        with left, right, tempfile.TemporaryDirectory() as tmp, \
                patch.object(pointer.sys, "platform", "darwin"), \
                patch.object(pointer, "__file__", str(Path(tmp) / "pointer.py")):
            script = Path(tmp) / "pointtake-mark"
            script.write_text(helper)
            script.chmod(0o700)
            path = Path(tmp) / "pointer.sock"
            handler = Mock(wfile=Recorder(), connection=left)
            pointer.linked.add("sample")
            thread = threading.Thread(target=pointer.serve,
                                      args=(handler, path, {"tab": True, "frame": [640, 480]}, "sample"))
            thread.start()
            try:
                self.assertTrue(panel_ready.wait(2))
                self.assertTrue(pointer.control(path, "arm"))
                self.assertTrue(pointer.control(path, "stop"))
            finally:
                thread.join(3)
                if thread.is_alive():
                    right.close()
                    thread.join(2)
            self.assertFalse(thread.is_alive())
            events = list(map(json.loads, handler.wfile.getvalue().splitlines()))
            self.assertIn({"arm": True}, events)
            self.assertEqual(events[-1], {"stop": True})
            self.assertFalse(any("at" in event for event in events))
            self.assertFalse(path.exists())

    def test_shortcut_relay_and_lifetime(self):
        ready = threading.Event()
        class Recorder(BytesIO):
            def write(self, data):
                event = json.loads(data)
                if "token" in event:
                    pointer.pending[event.pop("token")].put(b"p")
                return super().write(json.dumps(event).encode() + b"\n")

        handler = Mock(wfile=Recorder())
        handler.end_headers.side_effect = ready.set
        left, right = socket.socketpair()
        handler.connection = left
        with tempfile.TemporaryDirectory() as tmp, left, right, \
                patch.object(pointer, "PRESSED", time.time() * 1000):
            path = Path(tmp) / "pointer.sock"
            pointer.linked.add("sample")
            thread = threading.Thread(target=pointer.serve,
                                      args=(handler, path, {"tab": True, "frame": [640, 480]}, "sample"))
            with patch.dict(os.environ, WAYLAND_DISPLAY="", NIRI_SOCKET=""), patch.object(
                    pointer.sys, "platform", "linux"):
                thread.start()
                try:
                    self.assertTrue(ready.wait(2))
                    self.assertTrue(pointer.mark(path))
                    with patch.object(pointer, "PRESSED", time.time() * 1000 - 2000), self.assertRaises(pointer.Refused):
                        pointer.mark(path)
                finally:
                    right.close()
                    thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertFalse(path.exists())
            with self.assertRaises(OSError):
                pointer.mark(path)
            self.assertEqual(list(map(json.loads, handler.wfile.getvalue().splitlines())),
                             [{"ready": "tab"}, {"panel": False}, {"at": pointer.PRESSED, "hover": True}])
