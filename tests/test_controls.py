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
        controls.Gtk.Label.side_effect = lambda **kwargs: Mock()
        self.mark_buttons = []

        def button(label):
            widget = Mock()
            if label == "Mark":
                self.mark_buttons.append(widget)
            return widget

        controls.Gtk.Button.side_effect = button
        self.send = Mock()
        self.session = controls.Controls(self.send, None, FRAME, False, 0)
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

    def drag(self, panel):
        self.click(panel, 16, 160, 960, 624)

    def action(self, panel, name):
        banner, buttons = panel.guide(1280, 800)
        x, y, w, h = buttons.get(name, banner)
        self.click(panel, x + (20 if name == "guide" else w / 2), y + h / 2)

    def test_reverse_drag_letterboxing_and_outside_click(self):
        rect = controls.rectangle((976, 784), (16, 160), FRAME)
        self.assertEqual(controls.position(rect, 496, 472), (.5, .5))
        with self.assertRaises(pointer.Refused):
            controls.position(rect, 976, 472)
        for end in [(0, 0), (960, 768)]:
            with self.assertRaises(pointer.Refused):
                controls.rectangle((0, 0), end, FRAME)

    def test_time_and_stop_from_bar_do_not_need_alignment(self):
        with patch.object(controls.time, "time", return_value=2.5):
            self.left.save_time()
            self.right.save_time()
            self.session.arm()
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
            self.assertEqual(self.session.ready(), "right")
            self.session.close()
        self.session.arm()
        self.session.arm()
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

    def test_unfocused_active_window_floating_or_scrolling(self):
        self.session.source = [1, 8]
        self.session.arm()
        self.assertIsNone(self.left.target)
        self.assertIsNone(self.right.rect)
        self.drag(self.right)
        self.assertEqual(self.session.ready(), "right")
        self.session.close()
        window = self.ipc["Windows"][1]
        window.update(is_floating=True, layout=dict(window_size=FRAME,
                      tile_pos_in_workspace_view=[32.5, 50.5], window_offset_in_tile=[1.5, 1.5]))
        self.session.arm()
        self.assertEqual(self.right.rect, (34, 52, 960, 624))
        self.click(self.right, 514, 364)
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["x"], event["y"]), (.5, .5))
        with self.assertRaises(ValueError):
            pointer.geometry(window, self.ipc["Outputs"]["right"], FRAME)

    def test_hidden_moved_and_inactive_windows_refused_before_submit(self):
        self.session.source = [1, 8]
        space = self.ipc["Workspaces"][1]
        for change in (dict(is_active=False), dict(active_window_id=7), dict(output="left")):
            original = space.copy()
            self.session.arm()
            self.drag(self.right)
            space.update(change)
            self.click(self.right)
            self.assertFalse(self.session.armed)
            self.assertIsNone(self.session.mapping)
            space.update(original)
        self.ipc["Windows"].pop()
        self.session.arm()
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
            self.session.arm()
            self.ipc.update(change)
            self.click(self.right)
            self.assertFalse(self.session.armed)
            self.ipc = deepcopy(original)
        self.session.arm()
        self.ipc["Outputs"]["right"]["logical"]["scale"] = 2
        self.click(self.right)
        self.session.arm()
        self.right.canvas.get_width.return_value = 1920
        self.click(self.right)
        self.send.assert_not_called()

    def test_tab_drag_moves_the_only_alignment_and_press_sets_time(self):
        self.session.tab = True
        self.session.arm()
        self.assertIn("excluding the toolbar", self.right.guidance()[0])
        self.drag(self.left)
        self.assertIn("left", self.right.guidance()[1])
        with patch.object(controls.time, "time", side_effect=[2, 5, 5.4]):
            self.drag(self.right)
            self.assertIsNone(self.left.rect)
            self.assertIn("right", self.left.guidance()[1])
            self.send.assert_not_called()
            self.click(self.right)
        self.assertEqual(json.loads(self.send.call_args.args[0]),
                         {"at": 5000, "x": .5, "y": .5, "frame": FRAME, "output": "right"})
        self.session.confirm("right", "?")
        self.session.expire()
        self.left.label.set_text.assert_called_with("● Check Marks. Save unconfirmed.")
        self.session.arm()
        self.assertEqual(self.session.ready(), "right")
        self.ipc["Windows"][1]["title"] = "Another page"
        self.click(self.right)
        self.send.assert_called_once()
        self.session.arm()
        self.assertIsNone(self.session.ready())

    def test_cancel_timeout_and_drag_never_submit(self):
        for cancel in (lambda: self.click(self.left, button=3),
                       lambda: self.action(self.left, "Cancel"), self.session.expire,
                       lambda: self.click(self.right, dx=99)):
            self.session.arm()
            if not self.right.rect:
                self.drag(self.right)
            cancel()
            self.assertFalse(self.session.armed)
            self.assertFalse(any(p.surface for p in self.session.panels))
        self.send.assert_not_called()

    def test_drag_back_to_start_or_release_off_display_never_marks(self):
        self.screen()
        self.session.arm()
        self.click(self.right, 1279, 400, dx=3)
        self.send.assert_not_called()
        gesture = self.right.gesture
        gesture.get_current_button.return_value = 1
        self.right.begin(gesture, 200, 300)
        self.right.update(gesture, 400, 0)
        self.right.end(gesture, 0, 0)
        self.send.assert_not_called()
        self.assertFalse(self.session.armed)

    def test_guide_actions_and_corrections_do_not_mark(self):
        self.session.arm()
        self.assertIn("entire shared picture", self.right.guidance()[0])
        self.drag(self.right)
        self.action(self.right, "guide")
        self.action(self.right, "Move guide")
        self.assertFalse(self.right.guide_top)
        self.assertIsNotNone(self.right.rect)
        self.action(self.right, "Redraw area")
        self.assertIsNone(self.session.mapping)
        self.assertNotIn("Redraw area", self.right.guide(1280, 800)[1])
        self.click(self.right, 16, 160, 10, 10)
        self.assertIn("again", self.right.guidance()[0])
        self.drag(self.right)
        self.assertIn("Click the target", self.right.guidance()[0])
        self.click(self.right, 1050, 320)
        self.assertIn("inside", self.right.guidance()[0])
        self.send.assert_not_called()
        self.click(self.right)
        self.send.assert_called_once()

    def test_late_ack_cannot_confirm_a_new_mark_after_timeout(self):
        self.screen()
        self.session.arm()
        self.click(self.right)
        self.session.expire()
        self.assertFalse(any(p.surface for p in self.session.panels))
        self.session.arm()
        self.assertFalse(self.session.armed)
        self.right.save_time()
        self.send.assert_called_once()
        self.session.confirm("right", "?")
        self.session.arm()
        self.assertTrue(self.session.armed)
        self.assertIsNone(self.session.feedback)

    def test_connector_arrives_after_hotplug_and_cross_screen_drag_is_refused(self):
        monitor = self.monitors[1]
        monitor.get_connector.return_value = None
        self.session.rebuild(self.monitors)
        self.session.arm()
        self.assertFalse(self.session.armed)
        monitor.get_connector.return_value = "right"
        self.session.arm()
        self.assertTrue(self.session.armed)
        self.click(self.session.panels[1], 480, 160, 960, 624)
        self.assertFalse(self.session.armed)
        self.assertIsNone(self.session.mapping)
        self.send.assert_not_called()

    def test_resize_hotplug_and_late_gestures(self):
        self.session.arm()
        self.drag(self.right)
        old = self.right.gesture
        self.session.changed()
        self.assertIsNone(self.session.mapping)
        self.session.arm()
        self.right.end(old, 0, 0)
        self.send.assert_not_called()
        self.drag(self.right)
        self.click(self.right)
        self.session.theme(True)
        self.ipc["Workspaces"].pop()
        self.session.rebuild(self.monitors[:1])
        self.assertFalse(self.session.armed)
        self.assertIsNone(self.session.mapping)
        self.right.win.destroy.assert_called_once()
        panel, = self.session.panels
        panel.win.add_css_class.assert_called_with("light")
        panel.save_time()
        self.send.assert_called_once()
        self.session.confirm("right", "t")
        panel.label.set_text.assert_called_with("● Time saved. Place in replay.")
        self.session.arm()
        self.assertTrue(self.session.armed)
        self.drag(panel)
        self.click(panel)
        self.assertEqual(self.send.call_count, 2)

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
