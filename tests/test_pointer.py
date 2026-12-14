"""Only synthetic IPC and gestures. No running compositor required."""
import json
import os
import socket
import tempfile
import threading
import time
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import Mock, patch

import pointer


CAST = {"stream_id": 1, "kind": "PipeWire", "target": {"Window": {"id": 2}},
        "is_dynamic_target": False, "is_active": True}
OUTPUT = {"name": "sample", "logical": {"width": 1440, "height": 900, "scale": 2}}
WINDOW = {"id": 2, "is_focused": True, "is_floating": False,
          "layout": {"window_size": [1440, 900], "tile_pos_in_workspace_view": None}}


class PointerTests(unittest.TestCase):
    def test_preexisting_cast_or_missing_ipc_disables_shortcut(self):
        with patch.dict(os.environ, NIRI_SOCKET="sample"):
            for reply, expected in [([[]], True), ([[CAST]], False)]:
                with patch.object(pointer, "niri", return_value=reply):
                    self.assertEqual(pointer.available(), expected)
            with patch.object(pointer, "niri", side_effect=OSError):
                self.assertFalse(pointer.available())

    def test_scaled_fullscreen_and_floating(self):
        self.assertEqual(pointer.geometry(WINDOW, OUTPUT, [1728, 1080]),
                         ("sample", 0, 0, 1440, 900))
        floating = dict(WINDOW, is_floating=True, layout={
            "window_size": [640, 480], "tile_pos_in_workspace_view": [32.5, 50.5],
            "window_offset_in_tile": [1.5, 1.5]})
        self.assertEqual(pointer.geometry(floating, OUTPUT, [1280, 960]),
                         ("sample", 34, 52, 640, 480))

    def test_reject_uncertain_geometry(self):
        with self.assertRaises(ValueError):
            pointer.geometry(WINDOW, OUTPUT, [1920, 1080])
        with self.assertRaises(ValueError):
            pointer.geometry(dict(WINDOW, layout={"window_size": [720, 900]}),
                             OUTPUT, [1440, 1800])

    def test_only_one_fixed_active_window(self):
        self.assertEqual(pointer.target([CAST]), [1, 2])
        for casts in ([], [CAST, CAST], [dict(CAST, is_dynamic_target=True)],
                      [dict(CAST, is_active=False)], [dict(CAST, target={"Output": {}})]):
            with self.assertRaises((ValueError, KeyError)):
                pointer.target(casts)

    def test_wrong_focus_or_changed_cast(self):
        for window, casts in [(None, [CAST]), (dict(WINDOW, id=3), [CAST]),
                              (WINDOW, [dict(CAST, stream_id=2)])]:
            replies = [window, OUTPUT, {"is_open": False}, casts]
            with patch.object(pointer, "niri", return_value=replies):
                with self.assertRaises(ValueError):
                    pointer.focused([1, 2], [1440, 900])

    def test_shortcut_relay_and_lifetime(self):
        ready = threading.Event()
        handler = Mock(wfile=BytesIO())
        handler.end_headers.side_effect = ready.set
        left, right = socket.socketpair()
        handler.connection = left
        bounds = ("sample", 0, 0, 1440, 900)
        with tempfile.TemporaryDirectory() as tmp, left, right, \
                patch.object(pointer, "niri", return_value=[[CAST]]), \
                patch.object(pointer, "overlay", side_effect=lambda _, send: send(.25, .75)), \
                patch.object(pointer, "PRESSED", time.time() * 1000):
            path = Path(tmp) / "pointer.sock"
            thread = threading.Thread(target=pointer.serve, args=(handler, path, [1440, 900]))
            thread.start()
            try:
                self.assertTrue(ready.wait(2))
                with patch.object(pointer, "focused", return_value=bounds):
                    self.assertTrue(pointer.mark(path))
                with patch.object(pointer, "focused", side_effect=[bounds, None]):
                    self.assertFalse(pointer.mark(path))
                with patch.object(pointer, "focused", return_value=bounds), \
                        patch.object(pointer, "PRESSED", time.time() * 1000 - 2000):
                    self.assertFalse(pointer.mark(path))
            finally:
                right.close()
                thread.join(2)
            self.assertFalse(thread.is_alive())
            self.assertFalse(path.exists())
            with self.assertRaises(OSError):
                pointer.mark(path)
            self.assertEqual(list(map(json.loads, handler.wfile.getvalue().splitlines())),
                             [{"ready": True}, {"at": pointer.PRESSED, "x": .25, "y": .75}])
