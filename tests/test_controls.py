"""Synthetic niri snapshots and GTK gestures. Never open a display."""
import json
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

import controls
import pointer


FRAME = [960, 624]
CAST = {"stream_id": 1, "kind": "PipeWire", "is_dynamic_target": False,
        "is_active": True, "target": {"Window": {"id": 8}}}


class ControlTests(unittest.TestCase):
    def setUp(self):
        # Both outputs have the same logical dimensions. Only the first has
        # keyboard focus. The cast lives on the scaled, negative-origin one.
        self.ipc = dict(Outputs={}, Workspaces=[], Windows=[], Casts=[CAST],
                        OverviewState={"is_open": False})
        self.monitors = []
        for i, name in enumerate(("left", "right")):
            monitor = Mock()
            monitor.get_connector.return_value = name
            self.monitors.append(monitor)
            logical = dict(width=1280, height=800, x=-1280 * i, y=0, scale=1 + i * .5)
            self.ipc["Outputs"][name] = dict(name=name, logical=logical)
            self.ipc["Workspaces"].append(dict(id=i, output=name, is_active=True,
                                               active_window_id=i + 7, is_focused=not i))
            self.ipc["Windows"].append(dict(id=i + 7, workspace_id=i, is_focused=not i,
                                            is_floating=False, layout=dict(window_size=FRAME)))

        def niri(*queries):
            return deepcopy([self.ipc[q] for q in queries])

        for mock in (patch.object(pointer, "niri", niri),
                     patch.multiple(controls, Gtk=Mock(), Layer=Mock(), GLib=Mock(), create=True),
                     patch.object(controls, "layer", side_effect=lambda monitor: Mock())):
            mock.start()
            self.addCleanup(mock.stop)
        controls.Gtk.DrawingArea.side_effect = lambda: Mock(**{"get_width.return_value": 1280,
                                                               "get_height.return_value": 800})
        controls.Gtk.GestureDrag.side_effect = Mock
        controls.Gtk.Picture.side_effect = Mock
        controls.Gtk.Label.side_effect = lambda **kwargs: Mock()
        self.mark_buttons = []

        def button(label):
            widget = Mock()
            if label == "Mark":
                self.mark_buttons.append(widget)
            return widget

        controls.Gtk.Button.side_effect = button
        self.send = Mock()
        self.session = controls.Controls(self.send, None, FRAME, True, 0)
        self.session.rebuild(self.monitors)
        self.left, self.right = self.session.panels

    def screen(self):
        self.ipc["Casts"] = [dict(CAST, target={"Output": {"name": "right"}})]
        self.session.source = [1, "right"]
        self.session.frame = [1920, 1200]

    def click(self, panel, x=496, y=472, dx=0, dy=0, button=1):
        gesture = panel.gesture
        gesture.get_current_button.return_value = button
        panel.begin(gesture, x, y)
        panel.end(gesture, dx, dy)

    def preview(self, panel):
        self.assertIsNone(panel.rect)
        self.assertIs(self.session.preview, panel)
        self.send.assert_called_once()
        message = json.loads(self.send.call_args.args[0])
        self.assertEqual(message, {"preview": self.session.requested})
        self.send.reset_mock()
        with patch.object(controls, "decode_picture", return_value=Mock()):
            self.session.picture(message["preview"], "sample")
        panel.picture.set_paintable.assert_called_once()
        self.assertIsNotNone(panel.rect)
        self.assertIn("Click the target", panel.guidance()[0])
        return panel.rect

    def action(self, panel, name):
        banner, buttons = panel.guide(1280, 800)
        x, y, w, h = buttons.get(name, banner)
        self.click(panel, x + (20 if name == "guide" else w / 2), y + h / 2)

    def test_preview_fits_below_help_without_stretching(self):
        for frame in ([1920, 1080], [300, 900], [1440, 900]):
            x, y, w, h = controls.fit_picture(frame, 1280, 800)
            self.assertGreaterEqual(x, 15.99)
            self.assertGreaterEqual(y, 87.99)
            self.assertAlmostEqual(w / h, frame[0] / frame[1])
            self.assertAlmostEqual(controls.position((x, y, w, h), x + w * .5, y + h * .75)[1], .75)
            with self.assertRaises(pointer.Refused):
                controls.position((x, y, w, h), x - .5, y + h / 2)

    def test_time_and_stop_from_bar_do_not_need_alignment(self):
        with patch.object(controls.time, "time", return_value=2.5):
            self.left.save_time()
            self.right.save_time()
            self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.send.assert_called_once()
        self.assertEqual(json.loads(self.send.call_args.args[0]),
                         {"at": 2500, "frame": FRAME, "output": "left"})
        self.session.confirm("left", "t")
        self.left.label.set_text.assert_called_with("● Time saved")
        self.session.stop()
        self.session.stop()
        self.send.assert_called_with(b"stop")
        self.assertEqual(self.send.call_count, 2)
        for panel in self.session.panels:
            panel.win.set_sensitive.assert_called_once_with(False)

    def test_either_bar_routes_to_fixed_display_and_shields_both_until_ack(self):
        self.screen()
        for button in self.mark_buttons:
            clicked = button.connect.call_args.args[1]
            clicked(button)
            self.assertTrue(self.session.armed)
            self.assertEqual(self.session.destination, "right")
            self.session.close()
        self.session.arm("left")
        self.session.arm("left")
        self.assertIn("right", self.left.guidance()[0])
        self.assertEqual(self.right.rect, (0, 0, 1280, 800))
        self.click(self.left)
        self.send.assert_not_called()
        self.click(self.right, 320, 400)
        self.click(self.right)
        self.session.confirm("left", "p")
        self.assertIsNotNone(self.session.pending)
        self.session.confirm("right", "p")
        self.click(self.left, button=3)
        self.click(self.right)
        self.send.assert_called_once()
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["output"], event["x"], event["y"]), ("right", .25, .5))
        self.assertTrue(all(p.surface for p in self.session.panels))
        self.assertEqual(self.right.flash, (320, 400))
        self.assertIsNone(self.left.flash)
        self.session.expire()
        self.assertFalse(any(p.surface for p in self.session.panels))
        self.left.label.set_text.assert_called_with("● Mark saved")

    def test_scrolling_tile_on_other_display_is_one_click_without_alignment(self):
        self.session.source = [1, 8]
        self.session.arm("left")
        self.assertIsNone(self.left.target)
        self.assertEqual(self.session.destination, "right")
        self.click(self.right)  # too early
        x, y, w, h = self.preview(self.right)
        self.click(self.left)
        self.click(self.right, x - 1, y + h / 2)
        self.assertIn("inside", self.right.guidance()[0])
        self.send.assert_not_called()
        with patch.object(controls.time, "time", side_effect=[5, 5.4]):
            self.click(self.right, x + .25 * w, y + .75 * h, dx=2)
        self.send.assert_called_once()
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["output"], event["at"]), ("right", 5000))
        self.assertAlmostEqual(event["x"], .25)
        self.assertAlmostEqual(event["y"], .75)
        self.assertIsNone(self.session.refresh)
        self.session.confirm("right", "?")
        self.session.expire()
        self.left.label.set_text.assert_called_with("● Check Marks. Save unconfirmed.")
        self.assertIsNone(self.right.picture)

    def test_verified_positions_need_no_preview_even_if_tiled_or_unfocused(self):
        self.session.source = [1, 8]
        window = self.ipc["Windows"][1]
        for floating in (True, False):
            window.update(is_floating=floating, layout=dict(window_size=FRAME,
                          tile_pos_in_workspace_view=[32.5, 50.5], window_offset_in_tile=[1.5, 1.5]))
            self.session.arm("left")
            self.assertEqual(self.right.rect, (34, 52, 960, 624))
            self.send.assert_not_called()
            self.click(self.right, 514, 364)
            event = json.loads(self.send.call_args.args[0])
            self.assertEqual((event["x"], event["y"]), (.5, .5))
            with self.assertRaises(ValueError):
                pointer.geometry(window, self.ipc["Outputs"]["right"], FRAME)
            self.session.confirm("right", "p")
            self.session.expire()
            self.send.reset_mock()

    def test_no_guess_for_clipped_or_differently_shaped_windows(self):
        self.session.source = [1, 8]
        for x, size in ((-10, FRAME), (700, FRAME), (40, [960, 540])):
            self.ipc["Windows"][1].update(is_floating=True, layout=dict(window_size=size,
                tile_pos_in_workspace_view=[x, 30], window_offset_in_tile=[1, 1]))
            self.session.arm("left")
            self.preview(self.right)
            self.session.close()

    def test_hidden_moved_and_inactive_windows_refused_before_submit(self):
        self.session.source = [1, 8]
        space = self.ipc["Workspaces"][1]
        for change in (dict(is_active=False), dict(active_window_id=7), dict(output="left")):
            original = space.copy()
            self.session.arm("left")
            self.preview(self.right)
            space.update(change)
            self.click(self.right)
            self.assertFalse(self.session.armed)
            space.update(original)
        self.ipc["Windows"].pop()
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.send.assert_not_called()

    def test_changed_cast_overview_logical_geometry_or_surface_rejected(self):
        self.screen()
        original = deepcopy(self.ipc)
        cast = self.ipc["Casts"][0]
        for change in (dict(Casts=[]), dict(Casts=[cast, cast]),
                       dict(Casts=[dict(cast, stream_id=2)]), dict(Casts=[CAST]),
                       dict(Casts=[dict(cast, is_dynamic_target=True)]),
                       dict(Casts=[dict(cast, is_active=False)]),
                       dict(OverviewState={"is_open": True}), dict(Outputs={})):
            self.session.arm("left")
            self.ipc.update(change)
            self.click(self.right)
            self.assertFalse(self.session.armed)
            self.ipc = deepcopy(original)
        self.session.arm("left")
        self.ipc["Outputs"]["right"]["logical"]["scale"] = 2
        self.click(self.right)
        self.session.arm("left")
        self.right.canvas.get_width.return_value = 1920
        self.click(self.right)
        self.send.assert_not_called()

    def test_unlocated_share_uses_invoking_bar_without_guessing_a_window(self):
        del self.ipc["Windows"], self.ipc["Workspaces"]
        for index, panel in enumerate(self.session.panels):
            button = self.mark_buttons[index]
            button.connect.call_args.args[1](button)
            self.assertIs(self.session.preview, panel)
            self.assertIn("Loading", panel.guidance()[0])
            self.preview(panel)
            self.assertTrue(self.session.refresh)
            self.assertNotIn("Move guide", panel.guide(1280, 800)[1])
            self.click(panel, button=3)
            self.assertFalse(self.session.armed)
            self.assertIsNone(self.session.refresh)
        self.send.assert_not_called()

    def test_unidentified_screen_does_not_repeat_the_preview(self):
        self.session.live = False
        self.session.arm("left")
        self.preview(self.left)
        self.assertIsNone(self.session.refresh)
        self.assertIn("Snapshot", self.left.guidance()[1])

    def test_mismatched_screen_uses_one_snapshot_on_the_shared_display(self):
        self.screen()
        self.session.live = False
        self.session.frame = [1280, 720]
        self.session.arm("left")
        x, y, w, h = self.preview(self.right)
        self.assertIsNone(self.session.refresh)
        self.click(self.right, x + w / 2, y + h / 4)
        event = json.loads(self.send.call_args.args[0])
        self.assertAlmostEqual(event["x"], .5)
        self.assertAlmostEqual(event["y"], .25)

    def test_cancel_timeout_and_drag_never_submit(self):
        for cancel in (lambda: self.click(self.left, button=3),
                       lambda: self.action(self.left, "Cancel"), self.session.expire,
                       lambda: self.click(self.right, dx=99)):
            self.session.arm("right")
            self.preview(self.right)
            cancel()
            self.assertFalse(self.session.armed)
            self.assertFalse(any(p.surface for p in self.session.panels))
        self.send.assert_not_called()

    def test_delayed_images_cannot_reopen_or_replace_the_next_mark(self):
        self.session.arm("left")
        first = self.session.requested
        self.session.changed()
        self.session.arm("right")
        second = self.session.requested
        self.assertNotEqual(first, second)
        with patch.object(controls, "decode_picture") as decode:
            self.session.picture(first, "old")
            self.assertIsNone(self.right.rect)
            decode.assert_not_called()
            self.session.picture(second, "current")
            self.session.request_picture()
            third = self.session.requested
            self.click(self.right)
            self.session.picture(third, "late")
            decode.assert_called_once_with("current", FRAME)
        self.assertIsNone(self.session.refresh)

    def test_failed_or_missing_picture_dismisses_without_marking(self):
        controls.GLib.Error = RuntimeError
        self.session.arm("left")
        with patch.object(controls, "decode_picture", side_effect=ValueError):
            self.session.picture(self.session.requested, "")
        self.assertFalse(self.session.armed)
        self.session.arm("left")
        self.session.unavailable()
        self.assertFalse(self.session.armed)
        self.assertEqual(self.send.call_count, 2)
        self.assertTrue(all("preview" in json.loads(call.args[0]) for call in self.send.call_args_list))

    def test_drag_back_to_start_or_release_off_display_never_marks(self):
        self.screen()
        self.session.arm("left")
        self.click(self.right, 1279, 400, dx=3)
        self.send.assert_not_called()
        gesture = self.right.gesture
        gesture.get_current_button.return_value = 1
        self.right.begin(gesture, 200, 300)
        self.right.update(gesture, 400, 0)
        self.right.end(gesture, 0, 0)
        self.send.assert_not_called()
        self.assertFalse(self.session.armed)

    def test_guide_actions_do_not_mark(self):
        self.screen()
        self.session.arm("left")
        self.action(self.right, "guide")
        self.action(self.right, "Move guide")
        self.assertFalse(self.right.guide_top)
        self.assertIsNotNone(self.right.rect)
        self.action(self.left, "Cancel")
        self.send.assert_not_called()

    def test_late_ack_cannot_confirm_a_new_mark_after_timeout(self):
        self.screen()
        self.session.arm("left")
        self.click(self.right)
        self.session.expire()
        self.assertFalse(any(p.surface for p in self.session.panels))
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.right.save_time()
        self.send.assert_called_once()
        self.session.confirm("right", "?")
        self.session.arm("left")
        self.assertTrue(self.session.armed)
        self.assertIsNone(self.session.feedback)

    def test_connector_arrives_after_hotplug_and_cross_screen_drag_is_refused(self):
        monitor = self.monitors[1]
        monitor.get_connector.return_value = None
        self.session.rebuild(self.monitors)
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        monitor.get_connector.return_value = "right"
        self.session.arm("right")
        self.assertTrue(self.session.armed)
        self.preview(self.session.panels[1])
        self.click(self.session.panels[1], 480, 160, 960, 624)
        self.assertFalse(self.session.armed)
        self.send.assert_not_called()

    def test_resize_hotplug_and_late_gestures(self):
        self.session.arm("right")
        self.preview(self.right)
        old = self.right.gesture
        self.session.changed()
        self.session.arm("right")
        self.preview(self.right)
        self.right.end(old, 0, 0)
        self.send.assert_not_called()
        self.click(self.right)
        self.session.theme(True)
        self.ipc["Workspaces"].pop()
        self.session.rebuild(self.monitors[:1])
        self.assertFalse(self.session.armed)
        self.right.win.destroy.assert_called_once()
        panel, = self.session.panels
        panel.win.add_css_class.assert_called_with("light")
        panel.save_time()
        self.send.assert_called_once()
        self.session.confirm("right", "t")
        panel.label.set_text.assert_called_with("● Time saved. Place in replay.")
        self.send.reset_mock()
        self.session.arm("left")
        self.preview(panel)
        self.click(panel)
        self.send.assert_called_once()

    def test_panel_follows_recorder_theme(self):
        channel = Mock()
        with patch.dict(pointer.panels, {"original": channel}):
            pointer.set_theme("another", "light")
            with self.assertRaises(ValueError):
                pointer.set_theme("original", "unknown")
            channel.send.assert_not_called()
            for theme in ("light", "dark"):
                pointer.set_theme("original", theme)
                self.assertEqual(json.loads(channel.send.call_args.args[0]), {"theme": theme})

    def test_resize_is_scoped_to_one_recording(self):
        channel = Mock()
        with patch.dict(pointer.panels, {"original": channel}):
            pointer.resize("another", FRAME)
            channel.send.assert_not_called()
            with self.assertRaises(ValueError):
                pointer.resize("original", [0, 0])
            pointer.resize("original", FRAME)
            self.assertEqual(json.loads(channel.send.call_args.args[0]), {"frame": FRAME})
