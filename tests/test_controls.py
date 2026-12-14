"""Synthetic bounds, input and acknowledgement checks. Never open a display."""
import json
import unittest
from unittest.mock import Mock, patch

import controls
import pointer


FRAME = [960, 624]
WINDOW = {"id": 8, "workspace_id": 1, "is_focused": True, "is_floating": False,
          "layout": {"tile_pos_in_workspace_view": None, "window_size": FRAME}}
OUTPUT = {"name": "example", "logical": {"width": 1280, "height": 800}}
CAST = {"stream_id": 1, "kind": "PipeWire", "is_dynamic_target": False,
        "is_active": True, "target": {"Window": {"id": 8}}}


class ControlTests(unittest.TestCase):
    def test_scrolling_tile_and_tab_need_alignment(self):
        replies = [WINDOW, OUTPUT, {"is_open": False}, [CAST]]
        with patch.object(pointer, "niri", return_value=replies):
            for source in (None, [1, 8]):
                state, bounds = controls.snapshot("example", source, FRAME)
                self.assertIsNone(bounds)
                self.assertEqual(state[:2], (8, 1))
            for change in (dict(WINDOW, id=9), None):
                replies[0] = change
                with self.assertRaises(pointer.Refused):
                    controls.snapshot("example", [1, 8], FRAME)

    def test_reverse_drag_letterboxing_and_outside_click(self):
        rect = controls.rectangle((976, 784), (16, 160), FRAME)
        self.assertEqual(controls.position(rect, 496, 472), (.5, .5))
        with self.assertRaises(pointer.Refused):
            controls.position(rect, 976, 472)
        for end in [(0, 0), (960, 768)]:
            with self.assertRaises(pointer.Refused):
                controls.rectangle((0, 0), end, FRAME)

    def panel(self):
        panel = controls.Panel.__new__(controls.Panel)
        panel.frame = FRAME
        panel.surface = Mock()
        panel.monitor = Mock()
        panel.monitor.get_connector.return_value = "example"
        panel.canvas = Mock()
        panel.send = Mock()
        panel.saving_time = False
        panel.state = "original"
        panel.check = Mock(return_value=(panel.state, None))
        panel.canvas.get_width.return_value = 1280
        panel.canvas.get_height.return_value = 800
        panel.guide_top = True
        panel.tab = False
        panel.error = None
        panel.restart_timer = Mock()
        panel.close = Mock()
        panel.rect = panel.flash = None
        return panel

    def test_time_and_stop_from_bar_do_not_need_alignment(self):
        panel = self.panel()
        panel.win = Mock()
        panel.status = Mock()
        with patch.object(controls.time, "time", return_value=2.5):
            panel.save_time()
            panel.save_time()
        panel.check.assert_not_called()
        panel.send.assert_called_once()
        self.assertEqual(json.loads(panel.send.call_args.args[0]),
                         {"at": 2500, "frame": FRAME, "output": "example"})
        panel.confirm("t")
        panel.status.assert_called_with("Time saved")
        self.assertFalse(panel.saving_time)
        panel.stop()
        panel.send.assert_called_with(b"stop")
        panel.win.set_sensitive.assert_called_once_with(False)

    def test_display_auto_alignment_requires_matching_cast(self):
        cast = dict(CAST, target={"Output": {"name": "example"}})
        replies = [None, OUTPUT, {"is_open": False}, [cast]]
        with patch.object(pointer, "niri", return_value=replies):
            _, bounds = controls.snapshot("example", [1, "example"], [1920, 1200])
            self.assertEqual(bounds, (0, 0, 1280, 800))
            with self.assertRaises(pointer.Refused):
                controls.snapshot("other", [1, "example"], [1920, 1200])

    def test_draw_then_click_timestamps_press_not_arming_or_release(self):
        panel = self.panel()
        gesture = Mock()
        gesture.get_current_button.return_value = 1
        with patch.object(controls.time, "time", side_effect=[2, 5, 5.4]):
            panel.begin(gesture, 16, 160)
            panel.end(gesture, 960, 624)
            panel.send.assert_not_called()
            panel.begin(gesture, 496, 472)
            panel.end(gesture, 0, 0)
        self.assertEqual(json.loads(panel.send.call_args.args[0]),
                         {"at": 5000, "x": .5, "y": .5, "frame": FRAME, "output": "example"})
        panel.confirm("?")
        panel.close.assert_called_once_with("Check Marks. Save unconfirmed.")

    def test_focus_change_cancel_and_drag_never_submit(self):
        for state, button, dx in [("changed", 1, 0), ("original", 3, 0), ("original", 1, 99)]:
            panel = self.panel()
            panel.rect = (16, 160, 960, 624)
            panel.check.return_value = (state, None)
            gesture = Mock()
            gesture.get_current_button.return_value = button
            panel.begin(gesture, 496, 472)
            panel.end(gesture, dx, 0)
            panel.send.assert_not_called()
            panel.close.assert_called_once()

    def test_guide_actions_do_not_mark_even_over_a_shared_display(self):
        panel = self.panel()
        panel.rect = (0, 0, 1280, 800)
        gesture = Mock()
        gesture.get_current_button.return_value = 1

        def press(name):
            banner, buttons = panel.guide(1280, 800)
            x, y, w, h = buttons.get(name, banner)
            panel.begin(gesture, x + (20 if name == "guide" else w / 2), y + h / 2)
            panel.end(gesture, 0, 0)

        press("guide")
        press("Move guide")
        self.assertFalse(panel.guide_top)
        self.assertIsNotNone(panel.rect)
        press("Redraw area")
        self.assertIsNone(panel.rect)
        self.assertNotIn("Redraw area", panel.guide(1280, 800)[1])
        panel.begin(gesture, 16, 160)
        panel.end(gesture, 10, 10)
        self.assertIn("again", panel.guidance()[0])
        panel.begin(gesture, 16, 160)
        panel.end(gesture, 960, 624)
        self.assertIn("Click the target", panel.guidance()[0])
        self.assertEqual(panel.mapping, (panel.state, (16, 160, 960, 624)))
        press("Cancel")
        panel.close.assert_called_once_with()
        panel.send.assert_not_called()

    def test_missed_target_keeps_overlay_for_correction(self):
        panel = self.panel()
        panel.rect = (16, 160, 960, 624)
        gesture = Mock()
        gesture.get_current_button.return_value = 1
        panel.begin(gesture, 1050, 320)
        panel.end(gesture, 0, 0)
        panel.close.assert_not_called()
        panel.send.assert_not_called()
        self.assertIn("inside", panel.guidance()[0])
        panel.begin(gesture, 496, 472)
        panel.end(gesture, 0, 0)
        panel.send.assert_called_once()

    def test_guidance_distinguishes_page_and_window(self):
        panel = self.panel()
        self.assertIn("entire shared picture", panel.guidance()[0])
        panel.tab = True
        self.assertIn("excluding the toolbar", panel.guidance()[0])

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
