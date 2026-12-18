"""Desktop protocol checks with generated samples and disposable child processes."""
import json
import os
import socket
import sys
import threading
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import annotations
import native
import pointer


class NativeTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.take = self.root / ("a" * 32)
        self.take.mkdir()
        self.events = []
        self.marks = []
        self.session = native.Session(self.take, "window", self.events.append, self.marks.append, None)
        self.epoch = round(time.time() * 1000) - 1000

    def begin(self):
        with patch.object(pointer, "PanelProcess", side_effect=OSError):
            self.session.packet(dict(frame=[1280, 720], started=self.epoch))

    def test_diagnostics_use_property_probe_without_opening_a_source(self):
        with patch.object(native, "command", return_value=["fake"]), \
                patch.object(native.sys, "platform", "linux"), \
                patch.object(native, "has_panel", return_value=True), \
                patch.object(pointer, "instructions", return_value="key"), \
                patch.object(pointer, "refresh_niri_socket"), \
                patch.object(native.subprocess, "run") as run:
            for result, name in [(0, "ready"), (1, "niri"), (2, "stale"), (3, "portal")]:
                run.return_value.returncode = result
                report = native.diagnostics()
                self.assertEqual(report["desktop"], name)
                self.assertEqual(report["shortcut"], "key")
                self.assertEqual("help" in report, result != 0)
                self.assertEqual(run.call_args.args[0], ["fake", "--check"])

    def test_running_server_can_recheck_a_restarted_desktop(self):
        display = "w"
        old = str(self.root / "niri.w.1.sock")
        new = str(self.root / "niri.w.2.sock")
        with patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.root), WAYLAND_DISPLAY=display, NIRI_SOCKET=old), \
                patch.object(native.sys, "platform", "linux"), \
                patch.object(native.subprocess, "run") as probe, socket.socket(socket.AF_UNIX) as ipc:
            self.assertEqual(native.status(), "niri")
            probe.assert_not_called()
            ipc.bind(new)
            probe.return_value.returncode = 1
            self.assertEqual(native.status(), "niri")
            self.assertEqual(os.environ["NIRI_SOCKET"], new)
            probe.return_value.returncode = 0
            self.assertEqual(native.status(), "ready")
            self.assertEqual(probe.call_count, 2)

    def test_exact_pipewire_node_only(self):
        cast = dict(pw_node_id=9, stream_id=2, is_dynamic_target=False, is_active=True,
                    target={"Window": {"id": 18}}, kind="PipeWire")
        other = dict(cast, pw_node_id=10, stream_id=1, target={"Window": {"id": 12}})
        with patch.object(pointer, "niri", return_value=[[other, cast]]), patch.object(native.time, "sleep"):
            self.assertEqual(native.cast(9), [2, 18])
            self.assertIsNone(native.cast(11))
        with patch.object(pointer, "niri", side_effect=[[[other]], [[other, cast]]]):
            self.assertEqual(native.cast(9), [2, 18])
        with patch.object(pointer, "niri", return_value=[[cast, cast]]) as lookup:
            self.assertIsNone(native.cast(9))
            lookup.assert_called_once_with("Casts")

    def test_hover_uses_recorded_frame_at_press_not_delivery(self):
        self.begin()
        for ms, point in [(0, None), (600, [400, 450]), (700, [960, 450]), (720, None)]:
            self.session.packet(dict(ms=ms, size=[1200, 900], cursor=point))
        self.assertEqual(self.session.submit(dict(at=self.epoch + 675, hover=True)), "p")
        # A 4:3 window has 160 px of padding on either side of the 16:9 video.
        self.assertEqual(self.marks, [dict(ms=675, x=.375, y=.5)])
        self.assertEqual(self.session.submit(dict(at=self.epoch + 735, hover=True)), "?")
        self.assertEqual(self.session.submit(dict(at=self.epoch + 750)), "t")
        self.assertEqual(self.marks[-1], dict(ms=750, kind="frame"))
        self.assertEqual(annotations.read_track(self.take), [[0], [600, .375, .5], [700, .725, .5], [720]])
        self.assertEqual(self.events[-1], dict(mark=self.marks[-1]))

    def test_a_delayed_drawing_keeps_the_geometry_at_press(self):
        self.begin()
        self.session.packet(dict(ms=0, size=[900, 900], cursor=[450, 450]))
        self.session.packet(dict(ms=900, size=[1600, 900], cursor=None))
        event = dict(at=self.epoch + 200, x=0, y=0, strokes=[[[0, 0, 0], [1, 1, 110]]])
        self.assertEqual(self.session.submit(dict(event, size=[1600, 900])), "?")
        self.assertEqual(self.session.submit(dict(event, size=[900, 900])), "p")
        self.assertEqual(self.marks, [dict(ms=200, x=.21875, y=0,
            strokes=[[[.21875, 0, 0], [.78125, 1, 110]]])])

    def test_native_recording_uses_actual_picture_position_for_hover_and_ink(self):
        self.begin()
        # A Retina source fills the height but isn't centered. The equivalent
        # metadata in pixels and in logical points must give the same result.
        for ms, content in [(0, [48, 0, 960, 720, 1]), (500, [24, 0, 480, 360, 2])]:
            self.session.packet(dict(ms=ms, size=[800, 600], cursor=[400, 300], content=content))
        self.assertEqual(self.session.submit(dict(at=self.epoch + 550, hover=True)), "p")
        # A delayed old attachment after a resize must not override the new layout.
        self.session.packet(dict(ms=700, size=[720, 720], cursor=None, content=[48, 0, 960, 720, 1]))
        self.assertEqual(self.session.track.resizes, [700])
        self.assertEqual(self.session.submit(dict(at=self.epoch + 250, size=[800, 600], x=.5, y=.5,
                                                  strokes=[[[.5, .5, 0], [1, 1, 110]]])), "p")
        self.assertEqual(self.marks[0]["x"], .4125)
        self.assertEqual(self.marks[1]["strokes"], [[[.4125, .5, 0], [.7875, 1, 110]]])
        self.assertEqual(annotations.read_track(self.take), [[0, .4125, .5], [700]])
        self.assertEqual(annotations.recorded_rect([720, 720], [1280, 720], [48, 0, 960, 720, 1]),
                         (280, 0, 720, 720))

    def test_quiet_mic_and_panel_no_pixels(self):
        self.begin()
        self.session.panel = Mock()
        self.session.panel_ready = True
        for ms, level, quiet in [(500, .4, False), (8200, 0, False), (8500, 0, True), (8800, .03, False)]:
            self.session.packet(dict(ms=ms, size=[1600, 900], cursor=[20, 10], level=level))
            self.assertEqual(self.events[-1]["quiet"], quiet)
            update = json.loads(self.session.panel.send.call_args.args[0])
            self.assertEqual(update, dict(sample=ms, size=[1600, 900], cursor=[20, 10],
                                         level=level, quiet=quiet, rect=None))
        self.assertEqual(len(annotations.read_track(self.take)), 1)

    def test_only_offer_a_guide_for_a_visible_verified_source(self):
        self.begin()
        self.assertEqual(self.session.guide(), "offline")
        self.session.panel = Mock()
        self.session.panel_ready = True
        self.session.packet(dict(ms=250, size=[800, 600], cursor=None))
        self.assertEqual(self.events[-1]["guide"], "hidden")
        self.assertFalse(self.session.arm())
        self.session.packet(dict(ms=500, size=[800, 600], cursor=None, rect=[-800, 0, 800, 600]))
        self.assertEqual(self.events[-1]["guide"], "ready")
        self.assertTrue(self.session.arm())
        self.session.pipewire = True
        self.assertEqual(self.session.guide(), "unmatched")
        self.assertFalse(self.session.arm())
        self.session.source = [4, 17]
        self.assertEqual(self.session.guide(), "ready")
        self.assertTrue(self.session.arm())

    def test_disconnect_and_stop_close_the_source_and_shortcut_socket(self):
        # Exercise the actual worker pipes and Unix socket. A child waiting
        # on its stdin must observe EOF even if the initiating app disappears.
        script = """
import json, sys, time
from pathlib import Path
print(json.dumps(dict(started=round(time.time()*1000)-500, frame=[640,480])), flush=True)
print(json.dumps(dict(ms=500, cursor=[320,120], size=[640,480])), flush=True)
sys.stdin.buffer.read()
Path('stopped').touch()
"""
        for disconnect in (False, True):
            left, right = socket.socketpair()
            ready = threading.Event()
            def emit(packet):
                if "elapsed" in packet:
                    ready.set()

            session = native.Session(self.take, "window", emit, self.marks.append, left)
            stopped = self.take / "stopped"
            stopped.unlink(missing_ok=True)
            with self.subTest(disconnect=disconnect), left, right, \
                    patch.object(native, "command", return_value=[sys.executable, "-c", script]), \
                    patch.object(pointer, "PanelProcess", side_effect=OSError):
                thread = threading.Thread(target=session.run)
                thread.start()
                try:
                    self.assertTrue(ready.wait(3))
                    self.assertTrue(session.sock.is_socket())
                    if disconnect:
                        right.shutdown(socket.SHUT_WR)
                    else:
                        with patch.object(pointer, "PRESSED", session.started + 520):
                            self.assertTrue(pointer.mark(session.sock))
                        self.assertEqual(self.marks, [dict(ms=520, x=.5, y=.25)])
                        self.assertTrue(pointer.control(session.sock, "stop"))
                finally:
                    right.close()
                    thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertFalse(session.sock.exists())
                self.assertTrue(stopped.is_file())
                self.assertIsNone(session.error)

    def test_background_recording_checks_its_only_stop_control_even_when_idle(self):
        self.begin()
        panel = self.session.panel = Mock()
        self.session.require_panel = True
        with patch.object(native.time, "monotonic", return_value=100) as clock:
            panel.packets.return_value = [b"ready"]
            self.session.panel_event()
            self.assertTrue(self.session.controls_available())
            self.assertEqual(json.loads(panel.send.call_args.args[0]), {"ping": True})
            clock.return_value = 103
            panel.packets.return_value = [b"pong"]
            self.session.panel_event()
            clock.return_value = 106
            self.assertTrue(self.session.controls_available())
            clock.return_value = 109
            self.assertFalse(self.session.controls_available())
            panel.close.assert_called_once()
            self.session.require_panel = False
            self.assertTrue(self.session.controls_available())

    def test_desktop_action_never_continues_after_losing_its_only_controls(self):
        worker = """
import json, sys, time
from pathlib import Path
print(json.dumps(dict(started=round(time.time()*1000), frame=[640,480])), flush=True)
sys.stdin.buffer.read()
Path("stopped").touch()
"""
        left, right = socket.socketpair()
        session = native.Session(self.take, "window", self.events.append, self.marks.append,
                                 left, require_panel=True)
        with left, right, patch.object(native, "command", return_value=[sys.executable, "-c", worker]), \
                patch.object(pointer, "PanelProcess", side_effect=OSError):
            thread = threading.Thread(target=session.run)
            thread.start()
            try:
                thread.join(3)
                self.assertFalse(thread.is_alive())
                self.assertIn("floating controls", session.error)
                self.assertTrue((self.take / "stopped").is_file())
                self.assertFalse(session.sock.exists())
            finally:
                right.close()
                thread.join(3)
