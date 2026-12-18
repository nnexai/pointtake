"""Synthetic niri snapshots and GTK gestures. Never open a display."""
import json
import unittest
from copy import deepcopy
from unittest.mock import Mock, patch

import annotations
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
                     patch.multiple(controls, Gtk=Mock(), Layer=Mock(), GLib=Mock(), cairo=Mock(), create=True),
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
        self.session = controls.Controls(self.send, [1, 8], FRAME, 0, native=True)
        self.session.rebuild(self.monitors)
        self.left, self.right = self.session.panels

    def screen(self):
        self.ipc["Casts"] = [dict(CAST, target={"Output": {"name": "right"}})]
        self.session.source = [1, "right"]
        self.session.frame = self.session.size = [1920, 1200]

    def click(self, panel, x=496, y=472, dx=0, dy=0, button=1):
        gesture = panel.gesture
        gesture.get_current_button.return_value = button
        panel.begin(gesture, x, y)
        panel.end(gesture, dx, dy)

    def calibrate(self, panel, x, y, hotspot):
        panel.finish()
        self.assertTrue(panel.calibrating)
        self.session.sample(self.session.size, hotspot)
        panel.enter(None, x, y)

    def action(self, panel, name):
        banner, buttons = panel.guide(1280, 800)
        x, y, w, h = buttons.get(name, banner)
        self.click(panel, x + (20 if name == "guide" else w / 2), y + h / 2)

    def test_pairing_uses_logical_window_size_including_fractional_scaling(self):
        for size in ([1440, 936], [1920, 1248], FRAME):
            rect = controls.window_at_pointer((400, 290), (size[0] / 4, size[1] / 4), size, FRAME)
            self.assertEqual(rect, (160, 134, 960, 624))
            self.assertEqual(controls.position(rect, 400, 290), (.25, .25))
            with self.assertRaises(pointer.Refused):
                controls.position(rect, 159, 290)

    def test_press_uses_input_time_across_timestamp_wrap(self):
        gesture = Mock()
        with patch.object(controls.time, "time", return_value=10), \
                patch.object(controls.time, "monotonic", return_value=0.012):
            gesture.get_current_event_time.return_value = 2**32 - 40
            self.assertEqual(controls.event_time(gesture), 9948)
            for value in (0, 11000, 2**32 - 3000):
                gesture.get_current_event_time.return_value = value
                self.assertEqual(controls.event_time(gesture), 10000)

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
        self.left.label.set_text.assert_called_with("● Frame saved")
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

    def test_scrolling_tile_on_other_display_needs_one_click_and_no_image(self):
        self.session.sample([1440, 936], [40, 100])  # stale hover from before the toolbar click
        self.session.arm("left")
        self.assertIsNone(self.left.target)
        self.assertEqual(self.session.destination, "right")
        self.right.enter(None, 800, 655)
        self.assertIsNone(self.right.rect)
        self.click(self.left)
        self.send.assert_not_called()
        with patch.object(controls.time, "time", return_value=5):
            self.click(self.right, 400, 290)
        self.send.assert_not_called()
        self.calibrate(self.right, 400, 290, [360, 234])
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["output"], event["at"]), ("right", 5000))
        self.assertEqual((event["x"], event["y"]), (.25, .25))
        self.assertEqual(event["size"], [1440, 936])
        self.session.confirm("right", "?")
        self.session.expire()
        self.left.label.set_text.assert_called_with("● Check Marks. Save unconfirmed.")

    def test_moving_pointer_during_measurement_is_paired_again(self):
        self.session.arm("left")
        self.click(self.right, 400, 290)
        self.calibrate(self.right, 420, 290, [240, 156])
        self.send.assert_not_called()
        self.calibrate(self.right, 420, 290, [260, 156])
        mark = json.loads(self.send.call_args.args[0])
        self.assertEqual((mark["x"], mark["y"]), (.25, .25))

    def test_second_press_holds_the_shield_until_its_own_release(self):
        self.session.arm("left")
        self.click(self.right, 400, 290)
        first = self.right.at
        self.right.begin(self.right.gesture, 401, 292)
        self.assertIsNone(self.right.delay)
        self.assertFalse(self.right.calibrating)
        self.right.end(self.right.gesture, 0, 0)
        controls.GLib.timeout_add.assert_called_with(controls.CLICK_DELAY, self.right.finish)
        self.calibrate(self.right, 401, 292, [241, 158])
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["at"], event["x"], event["y"]), (first, .25, .25))
        self.send.assert_called_once()

    def test_returning_to_the_window_finishes_the_original_gesture_without_a_click(self):
        for drag in (0, 100):
            self.session.arm("left")
            with patch.object(controls.time, "time", return_value=2):
                self.click(self.right, 400, 290, dx=drag)
            self.right.motion(None, 1200, 770)
            self.right.finish()
            self.right.await_pointer()
            self.assertTrue(self.right.waiting)
            self.assertFalse(self.right.calibrating)
            self.assertIn("No need to click", self.right.guidance()[1])
            self.right.surface.get_surface().set_input_region.assert_called_with(None)
            self.right.motion(None, 650, 540)
            self.assertEqual(controls.GLib.timeout_add.call_args.args[1], self.right.finish)
            self.calibrate(self.right, 650, 540, [490, 406])
            event = json.loads(self.send.call_args.args[0])
            self.assertEqual((event["at"], event["x"], event["y"]), (2000, .25, .25))
            self.assertEqual("strokes" in event, bool(drag))
            self.session.confirm("right", "p")
            self.session.expire()
            self.send.reset_mock()

    def test_waiting_for_a_hover_can_be_cancelled_or_stopped_safely(self):
        for stop in (False, True):
            self.session.arm("left")
            self.click(self.right)
            self.right.finish()
            self.right.await_pointer()
            if stop:
                self.session.flush()
                self.right.await_pointer()
                self.send.assert_called_once_with(b"flushed")
            else:
                self.click(self.right, button=3)
                self.send.assert_not_called()
            self.assertFalse(self.session.armed)
            self.send.reset_mock()

    def test_decorated_window_uses_stream_origin_and_scale_even_when_floating(self):
        layout = self.ipc["Windows"][1]["layout"]
        layout.update(tile_pos_in_workspace_view=[26, 35], window_offset_in_tile=[0, 0])
        # A client shadow extends beyond the logical 960 x 624 area.
        # The captured box starts at (12, 21), including the extra margin.
        self.session.sample([1482, 978], None)
        self.session.arm("left")
        self.assertIsNone(self.right.rect)
        self.click(self.right, 259, 347, 247, -163)
        self.calibrate(self.right, 506, 184, [741, 244.5])
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["x"], event["y"]), (.25, .5))
        self.assertEqual(event["strokes"][0][-1][:2], [.5, .25])
        self.assertEqual(event["size"], [1482, 978])

    def test_keyboard_arm_never_pairs_a_new_click_with_the_previous_hover(self):
        self.session.sample(FRAME, [240, 156])
        self.session.arm(None)
        self.right.enter(None, 400, 290)
        self.assertIsNone(self.right.rect)
        self.click(self.right, 640, 446)
        self.click(self.right, 647, 450)
        self.right.finish()
        self.session.sample(FRAME, [240, 156], self.right.measure_from - 1)
        self.assertTrue(self.right.calibrating)
        self.session.sample(FRAME, [480, 312], self.right.measure_from + 1)
        self.right.enter(None, 640, 446)
        event = json.loads(self.send.call_args.args[0])
        self.assertEqual((event["x"], event["y"]), (.5, .5))
        self.assertNotIn("strokes", event)
        self.send.assert_called_once()

    def test_hover_before_arming_anchors_a_drawing_even_if_pointer_leaves(self):
        for resize in (False, True):
            with self.subTest(resize=resize):
                self.session.sample(FRAME, [15, 20])  # Old hover can't be reused.
                self.session.arm(None)
                self.right.enter(None, 400, 290)
                self.assertFalse(self.right.calibrating)
                self.session.sample(FRAME, None)
                self.assertTrue(self.right.calibrating)
                self.session.sample(FRAME, [240, 156])
                self.right.enter(None, 400, 290)
                self.assertFalse(self.right.preparing)
                self.assertEqual(self.right.rect, (160, 134, 960, 624))
                self.send.assert_not_called()
                shield = self.right.surface.get_surface().set_input_region
                shield.reset_mock()
                self.click(self.right, 640, 446, 80, 60)
                self.click(self.right, 720, 506, -20, -35)
                self.right.motion(None, 1200, 750)
                shield.assert_not_called()
                self.send.assert_not_called()
                if resize:
                    self.session.sample([800, 700], None)
                else:
                    self.right.finish()
                event = json.loads(self.send.call_args.args[0])
                self.assertEqual(event["size"], FRAME)
                self.assertEqual((event["x"], event["y"]), (.5, .5))
                self.assertEqual(len(event["strokes"]), 2)
                self.session.confirm("right", "p")
                self.session.close()
                self.send.reset_mock()

    def test_unstable_hover_keeps_input_shield_across_all_strokes(self):
        self.session.sample(FRAME, [15, 20])
        self.session.arm(None)
        self.right.enter(None, 400, 290)
        self.session.sample(FRAME, None)
        self.session.sample(FRAME, [240, 156])
        self.right.enter(None, 430, 290)
        self.assertIsNone(self.right.rect)
        shield = self.right.surface.get_surface().set_input_region
        shield.reset_mock()
        self.click(self.right, 400, 290, 40, 60)
        self.click(self.right, 440, 350, -10, -5)
        shield.assert_not_called()
        self.calibrate(self.right, 430, 345, [270, 211])
        mark = json.loads(self.send.call_args.args[0])
        self.assertEqual((mark["x"], mark["y"]), (.25, .25))
        self.assertEqual(len(mark["strokes"]), 2)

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
            self.session.confirm("right", "p")
            self.session.expire()
            self.send.reset_mock()

    def test_no_guess_for_clipped_or_differently_shaped_windows(self):
        self.session.source = [1, 8]
        for x, size in ((-10, FRAME), (700, FRAME)):
            self.ipc["Windows"][1].update(is_floating=True, layout=dict(window_size=size,
                tile_pos_in_workspace_view=[x, 30], window_offset_in_tile=[1, 1]))
            self.session.arm("left")
            self.assertIsNone(self.right.rect)
            self.send.assert_not_called()
            self.session.close()
        self.ipc["Windows"][1]["layout"]["window_size"] = [960, 540]
        self.session.arm("left")
        self.assertFalse(self.session.armed)

    def test_hidden_moved_and_inactive_windows_refused_before_submit(self):
        self.session.source = [1, 8]
        space = self.ipc["Workspaces"][1]
        for change in (dict(is_active=False), dict(output="left")):
            original = space.copy()
            self.session.arm("left")
            space.update(change)
            self.click(self.right)
            self.assertIsNone(self.right.line)
            self.session.close()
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
            self.assertIsNone(self.right.line)
            self.session.close()
            self.ipc = deepcopy(original)
        self.session.arm("left")
        self.ipc["Outputs"]["right"]["logical"]["scale"] = 2
        self.click(self.right)
        self.session.arm("left")
        self.right.canvas.get_width.return_value = 1920
        self.click(self.right)
        self.send.assert_not_called()

    def test_missing_share_or_mismatched_display_never_opens_a_picture(self):
        self.session.source = None
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.screen()
        self.session.size = [1280, 720]
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.send.assert_not_called()

    def test_tab_links_go_to_the_page(self):
        self.session.source = None
        self.session.linked = True
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        self.send.assert_called_once_with(b'{"command":"arm"}')

    def test_cancel_timeout_and_missing_cursor_never_fabricate_a_mark(self):
        for cancel in (lambda: self.click(self.left, button=3),
                       lambda: self.action(self.left, "Cancel"), self.session.expire):
            self.session.arm("right")
            self.click(self.right, dx=99)
            cancel()
            self.assertFalse(self.session.armed)
            self.assertFalse(any(p.surface for p in self.session.panels))
        self.session.arm("left")
        self.click(self.right)
        self.right.finish()
        self.right.missing()
        self.assertFalse(self.session.armed)
        self.send.assert_not_called()

    def test_circle_arrow_and_strike_group_at_first_press(self):
        self.screen()
        self.session.arm("left")
        gesture = self.right.gesture
        gesture.get_current_button.return_value = 1
        with patch.object(controls.time, "time", return_value=10) as clock:
            self.right.begin(gesture, 200, 300)
            for i, delta in enumerate([(10, -20), (30, 0), (10, 20), (0, 0)]):
                clock.return_value += .010
                self.right.update(gesture, *delta)
            self.right.end(gesture, 0, 0)
            for delta in [(200, 100), (-15, 5), (0, -17), (300, 0)]:
                clock.return_value += .100
                self.click(self.right, 400, 200, *delta)
        self.send.assert_not_called()
        self.assertEqual(controls.GLib.timeout_add.call_args.args[0], 650)
        self.right.finish()
        self.send.assert_called_once()
        mark = json.loads(self.send.call_args.args[0])
        self.assertEqual(mark.pop("at"), 10000)
        for key in ("output", "frame", "size"):
            mark.pop(key)
        self.assertTrue(annotations.valid(dict(mark, ms=50)), mark)
        self.assertEqual(len(mark["strokes"]), 5)
        self.assertEqual(mark["strokes"][0][-1], [200/1280, 300/800, 40])

    def test_stop_and_resize_during_debounce_keep_the_original_size(self):
        for command in ("stop", "resize"):
            self.screen()
            self.session.arm("left")
            self.click(self.right, 320, 400, -440, 0)
            self.send.assert_not_called()
            if command == "stop":
                self.session.flush()
                self.send.assert_called_with(b"flushed")
            else:
                self.session.sample([1280, 800], None)
            event = json.loads(self.send.call_args_list[0].args[0])
            self.assertEqual(event["size"], [1920, 1200])
            self.assertEqual(event["strokes"][0][-1][0], 0)
            self.session.confirm("right", "p")
            self.session.close()
            self.send.reset_mock()

    def test_stop_on_scrolling_tile_waits_for_cursor_pair(self):
        self.session.arm("left")
        self.click(self.right, 400, 290, 100, 50)
        self.session.flush()
        self.send.assert_not_called()
        self.session.sample(FRAME, [340, 206])
        self.right.enter(None, 500, 340)
        event = json.loads(self.send.call_args_list[0].args[0])
        self.assertEqual((event["x"], event["y"]), (.25, .25))
        self.send.assert_called_with(b"flushed")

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

    def test_connector_arrives_after_hotplug_and_late_gestures_are_ignored(self):
        self.screen()
        self.session.arm("left")
        old = self.right.gesture
        monitor = self.monitors[1]
        monitor.get_connector.return_value = None
        self.session.rebuild(self.monitors)
        self.assertFalse(self.session.armed)
        self.right.win.destroy.assert_called_once()
        self.session.arm("left")
        self.assertFalse(self.session.armed)
        monitor.get_connector.return_value = "right"
        self.session.arm("right")
        self.assertTrue(self.session.armed)
        self.session.panels[1].end(old, 0, 0)
        self.send.assert_not_called()

    def test_hotplug_does_not_confirm_a_pending_save(self):
        self.screen()
        self.session.arm("left")
        self.click(self.right)
        self.session.theme(True)
        self.session.rebuild(self.monitors[:1])
        self.assertFalse(self.session.armed)
        panel, = self.session.panels
        panel.win.add_css_class.assert_called_with("light")
        panel.save_time()
        self.send.assert_called_once()
        self.session.confirm("right", "p")
        panel.label.set_text.assert_called_with("● Mark saved")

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

    def test_tab_link_is_scoped_to_one_recording(self):
        channel = Mock()
        with patch.dict(pointer.panels, {"original": channel}):
            pointer.link("another", False)
            channel.send.assert_not_called()
            with self.assertRaises(ValueError):
                pointer.link("original", "unknown")
            pointer.link("original", True)
            self.assertEqual(json.loads(channel.send.call_args.args[0]), {"linked": True})
            pointer.link("original", False)
            self.assertNotIn("original", pointer.linked)
