"""Queries on generated local metadata. No browser, real media or ASR."""
import argparse
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

import annotations
import explore
import media
import native
import pointer
import pointtake


class ExplorationTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.take = self.root / ("d" * 32)
        self.take.mkdir()
        (self.take / "take.webm").touch()
        self.info = dict(created=1723000000, surface="window", marks=[
            dict(ms=400, x=.1, y=.5), dict(ms=2000),
            dict(ms=6200, x=.6, y=.1, strokes=[[[.6, .1, 0], [.45, .6, 630]]])])
        pointtake.save(self.take, self.info)
        annotations.append_track(self.take, [[125, .1, .2], [2500], [5800, .35, .13]])
        self.speech = dict(segments=[
            dict(start_ms=300, end_ms=800, text="Here is the menu", marks=[]),
            dict(start_ms=6000, end_ms=6800, text="Fix the size", marks=[])],
            engine="small", requested_engine="small")
        (self.take / "transcript-1.json").write_text(json.dumps(self.speech))
        for mock in [patch.object(media, "duration", return_value=10000),
                     patch.object(media, "frame_times", return_value=[70, 300, 2400, 6200, 7700, 9400]),
                     patch.object(media, "storyboard", return_value=[]),
                     patch.object(media, "screenshot", side_effect=lambda _, p, *args, **kwargs: p.touch())]:
            mock.start()
            self.addCleanup(mock.stop)

    def query(self, *args):
        return explore.query(self.root, pointtake.listing, explore.options().parse_args(args))

    def test_times_and_intervals(self):
        for text, value in [("0", 0), ("15.1", 15100), ("101:03.005", 6063005), ("1:5.09", 65090)]:
            self.assertEqual(explore.parse_time(text), value)
        for text in ("", "1:60", "1:05.0010", "nan", "-1", "1e10", "0:00:52"):
            with self.assertRaises(argparse.ArgumentTypeError):
                explore.parse_time(text)
        for args in [
            ("frame", "latest", "--at", "10.1"), ("marks", "latest", "--to", "100"),
            ("frames", "latest", "--from", "3", "--to", "3"),
            ("frames", "latest", "--from", "0", "--to", "10", "--fps", "15"),
        ]:
            with self.assertRaises(ValueError):
                self.query(*args)
        self.assertFalse(list(self.take.glob("extract-*")))

    def test_shortcut_feedback_never_includes_recording_data(self):
        opts = explore.options().parse_args(["record", "window", "--copy", "--notify"])
        start = Mock(return_value=dict(take="sample", copied=True))
        with patch.object(pointer, "notify") as feedback, patch.object(pointer, "refresh_niri_socket"), \
                patch.object(native, "has_panel", return_value=False) as panel:
            with self.assertRaisesRegex(ValueError, "floating controls"):
                explore.start_recording(opts, start)
            start.assert_not_called()
            panel.return_value = True
            result = explore.start_recording(opts, start)
            self.assertTrue(result["copied"])
            self.assertIn("copied", feedback.call_args.args[0])
            self.assertNotIn("sample", feedback.call_args.args[0])
            feedback.reset_mock()
            start.return_value = {"cancelled": True}
            explore.start_recording(opts, start)
            feedback.assert_not_called()
            start.side_effect = OSError("private path")
            with self.assertRaises(OSError):
                explore.start_recording(opts, start)
            self.assertNotIn("private", feedback.call_args.args[0])

    def test_no_guessing_recording_ids_or_touching_trash(self):
        sibling = self.root / ("d" + "e" * 31)
        sibling.mkdir()
        pointtake.save(sibling, dict(self.info, created=2))
        (sibling / "take.mp4").touch()
        self.assertEqual([x["id"] for x in self.query("list")], [self.take.name, sibling.name])
        self.assertEqual(self.query("summary", "de")["video"], str(sibling / "take.mp4"))
        for key in ["d", "", "../", "ffffffff"]:
            with self.assertRaises(ValueError):
                self.query("marks", key)
        (self.take / "take.webm").unlink()
        self.assertEqual(self.query("summary", "latest")["id"], sibling.name)

    def test_search_and_pointer_intervals(self):
        result = self.query("transcript", "latest", "--find", "MENU  HERE")
        self.assertEqual(len(result["segments"]), 1)
        self.assertEqual(result["segments"][0]["marks"], [1, 2])
        self.assertEqual(self.query("marks", "d", "--from", "2", "--to", "6.2"),
                         [dict(ms=2000, kind="frame", id=2)])
        self.assertEqual(self.query("pointer", "d", "--from", "1", "--to", "5.8"),
                         dict(at_start=[.1, .2], changes=[[2500]]))
        self.assertEqual(self.query("pointer", "d", "--from", "2.5")["at_start"], None)

    def test_find_goes_to_an_explicit_mark_or_the_middle_of_unmarked_speech(self):
        drawing = self.query("context", "d", "--find", "SIZE Fix")
        self.assertEqual(drawing["at_ms"], 6200)
        self.assertEqual(drawing["matches"][0]["marks"], [3])
        self.assertEqual(drawing["clip_command"],
                         f"pointtake clip {self.take.name} --from 00:02.200 --to 00:10.000 --annotated")
        # Two marks near this phrase. Don't invent a preferred one.
        self.assertEqual(self.query("context", "d", "--find", "menu")["at_ms"], 550)
        pointtake.save(self.take, dict(self.info, marks=[]))
        clean = self.query("context", "d", "--find", "fix", "--clean")
        self.assertEqual(clean["at_ms"], 6400)
        self.assertEqual(clean["marks"], [])
        self.assertFalse(clean["clip_command"].endswith("--annotated"))
        self.assertIsNone(media.screenshot.call_args.args[3])

    def test_suggested_clip_includes_the_remainder_of_a_long_drawing(self):
        drawing = dict(ms=400, x=.1, y=.1, strokes=[[[.1, .1, 0], [.2, .5, 7200]]])
        pointtake.save(self.take, dict(self.info, marks=[drawing]))
        data = self.query("context", "latest", "--mark", "1")
        self.assertEqual(data["clip_command"],
                         f"pointtake clip {self.take.name} --from 00:00.000 --to 00:08.600 --annotated")
        self.assertEqual([r["marks"] for r in data["segments"]], [[1], [1]])
        self.assertEqual(self.query("context", "d", "--find", "size")["selected_mark"], 1)
        report = self.query("context", "d")
        timeline = json.loads(Path(report["timeline"]).read_text())
        self.assertEqual(timeline["marks"][0]["segment"], 1)
        self.assertEqual(timeline["marks"][0]["segments"], [1, 2])
        self.assertIn("speech 1, 2", Path(report["walkthrough"]).read_text())
        self.assertEqual(self.query("context", "d"), report)

    def test_speech_during_drawing_beats_an_earlier_comment(self):
        drawing = dict(ms=1600, x=.1, y=.1, strokes=[[[.1, .1, 0], [.2, .5, 5200]]])
        pointtake.save(self.take, dict(self.info, marks=[drawing]))
        rows = self.query("transcript", "latest")["segments"]
        self.assertEqual([r["marks"] for r in rows], [[], [1]])
        data = self.query("context", "latest", "--find", "fix")
        self.assertEqual(data["at_ms"], 1600)
        self.assertIn("Fix the size", [r["text"] for r in data["segments"]])

    def test_search_disambiguates_without_extracting_unrequested_files(self):
        result = self.query("context", "d", "--find", "THE")
        self.assertEqual([x["at_ms"] for x in result["matches"]], [550, 6200])
        self.assertIn(" --at 00:00.550", result["matches"][0]["inspect"])
        self.assertIn(" --mark 3", result["matches"][1]["inspect"])
        clean = self.query("context", "d", "--find", "the", "--clean")
        self.assertTrue(all(m["inspect"].endswith(" --clean") for m in clean["matches"]))
        self.assertEqual(self.query("context", "d", "--find", "missing")["matches"], [])
        with self.assertRaises(ValueError):
            self.query("context", "d", "--find", " ")
        self.assertFalse(list(self.take.glob("extract-*")))

    def test_context_discloses_frame_times_and_clean_layer(self):
        result = self.query("context", "d", "--at", "6.300")
        self.assertEqual([x["frame_ms"] for x in result["frames"]], [2400, 6200, 7700])
        self.assertEqual([x["pointer"] for x in result["frames"]], [None, [.35, .13], [.35, .13]])
        self.assertEqual([r["text"] for r in result["segments"]], ["Fix the size"])
        self.assertEqual(result["frames"][1]["marks"], [3])
        self.assertEqual(result["marks"][0]["ms"], 6200)
        self.assertTrue(media.screenshot.call_args_list[1].args[3][0]["strokes"])
        self.assertEqual(media.screenshot.call_args_list[1].kwargs["cursor"], [.35, .13])
        selected = self.query("context", "d", "--mark", "3")
        self.assertEqual(selected["at_ms"], 6200)
        with self.assertRaisesRegex(ValueError, "No mark"):
            self.query("context", "d", "--mark", "0")
        clean = self.query("frame", "d", "--at", "6.300", "--clean")
        self.assertIsNone(media.screenshot.call_args.args[3])
        self.assertIsNone(media.screenshot.call_args.kwargs["cursor"])
        self.assertEqual(clean["frames"][0]["marks"], [3])
        self.assertNotEqual(clean["directory"], result["directory"])
        self.assertTrue((Path(result["directory"]) / "index.json").exists())
        self.assertFalse((self.take / "export").exists())
        self.assertEqual(pointtake.load(self.take), self.info)

    def test_selected_mark_matches_replay_even_when_other_gestures_overlap(self):
        pointtake.save(self.take, dict(self.info, marks=[
            dict(ms=1000, x=.1, y=.1), dict(ms=1550, x=.5, y=.6), dict(ms=1550, kind="frame")]))
        data = self.query("context", "d", "--mark", "2")
        self.assertEqual(data["selected_mark"], 2)
        self.assertEqual(data["frames"][1]["marks"], [2])
        self.assertEqual([m["id"] for m in data["marks"]], [1, 2, 3])
        self.assertEqual(media.screenshot.call_args_list[1].kwargs["detail"]["id"], 2)
        self.assertEqual(self.query("context", "d", "--mark", "3")["frames"][1]["marks"], [])
        self.assertEqual(self.query("context", "d", "--at", "1.55")["frames"][1]["marks"], [1, 2])

    def test_context_reuses_reports_and_never_overwrites_earlier_evidence(self):
        first = self.query("context", "d")
        self.assertEqual(first["marks"], 3)
        self.assertEqual(first, self.query("context", "latest"))
        directory = Path(first["timeline"]).parent
        original = (directory / "timeline.json").read_bytes()
        self.assertEqual(json.loads(original)["marks"][1]["kind"], "frame")
        self.assertIn("pointtake context", (directory / "walkthrough.md").read_text())
        self.assertEqual(media.versions(self.take), (1, 1))
        (directory / "mark-002.jpg").unlink()
        self.assertNotEqual(first["timeline"], self.query("context", "d")["timeline"])
        pointtake.save(self.take, dict(self.info, edit=1, marks=[]))
        third = self.query("context", "d")
        self.assertEqual(third["marks"], 0)
        self.assertEqual(media.versions(self.take), (1, 3))
        self.assertEqual((directory / "timeline.json").read_bytes(), original)
        self.assertEqual(self.query("context", "latest"), third)

    def test_concurrent_writer_and_malformed_speech(self):
        with media.exclusive(self.take), self.assertRaises(BlockingIOError):
            self.query("context", "latest")
        (self.take / "transcript-1.json").write_text("bad")
        with self.assertRaisesRegex(ValueError, "unreadable"):
            self.query("context", "d")
        self.assertEqual(media.versions(self.take), (1, 0))

    def test_midpoint_includes_time_spent_on_a_static_last_picture(self):
        pointtake.save(self.take, dict(self.info, marks=[]))
        media.frame_times.return_value = [0, 1000, 3000]
        result = self.query("context", "d")
        timeline = json.loads(Path(result["timeline"]).read_text())
        self.assertEqual(timeline["overview"]["frame_ms"], 3000)

    def test_incomplete_cached_report_is_rebuilt_from_the_recording(self):
        result = self.query("context", "d")
        for part, damaged in [("marks", []), ("marks", [None]*3), ("scenes", 123),
                              ("contact_sheet", {"image": "../elsewhere.jpg"})]:
            path = Path(result["timeline"])
            path.write_text(json.dumps({**json.loads(path.read_text()), part: damaged}))
            result = self.query("context", "d")
            self.assertNotEqual(path, Path(result["timeline"]))
            self.assertEqual(result["marks"], 3)
            self.assertEqual(result, self.query("context", "d"))
            self.assertEqual(json.loads(path.read_text())[part], damaged)

    def test_unmarked_tab_retains_layout_boundaries_for_later_drawings(self):
        info = {"surface": "browser", "marks": []}
        frames = [dict(pts_time=str(ms / 1000), width=w, height=h)
                  for ms, w, h in [(0, 900, 600), (950, 900, 600), (1250, 600, 900)]]
        with patch.object(media, "keyframes", return_value=frames):
            media.align_tab(self.take / "take.webm", info)
        self.assertEqual(info["resizes"], [1250])

    def test_instant_stop_preserves_last_click_and_original_press(self):
        # A real Chrome take ended at 521 ms with the last point at 531 ms.
        marks = [dict(ms=420, x=.1, y=.1), dict(ms=531, x=.99, y=.01)]
        media.duration.return_value = 521
        media.frame_times.return_value = [50, 340, 492]
        self.assertTrue(media.align_end(self.take / "take.webm", marks))
        self.assertEqual(marks, [dict(ms=420, x=.1, y=.1), dict(ms=492, press_ms=531, x=.99, y=.01)])
        self.assertEqual(annotations.normalized(marks), marks)
        pointtake.save(self.take, dict(self.info, marks=marks))
        result = self.query("context", "d", "--mark", "2")
        self.assertEqual(result["at_ms"], 492)
        selected = next(f for f in result["frames"] if f["ms"] == result["at_ms"])
        self.assertEqual((selected["frame_ms"], selected["marks"]), (492, [2]))

    def test_end_alignment_stays_on_the_last_picture_and_keeps_order(self):
        media.duration.return_value = 5000
        media.frame_times.return_value = [0, 120]
        video = self.take / "take.webm"
        marks = [dict(ms=4981), dict(ms=5016), dict(ms=5100, press_ms=5090), dict(ms=7500)]
        self.assertTrue(media.align_end(video, marks))
        self.assertEqual(marks, [dict(ms=4981), dict(ms=4981, press_ms=5016),
                                dict(ms=4981, press_ms=5090), dict(ms=7500)])
        self.assertFalse(media.align_end(video, marks))
        self.assertFalse(media.align_end(video, []))

    def test_thumbnail_novelty_preserves_short_unmarked_change(self):
        base, flash, settle = [bytes([v] * 90) for v in (240, 26, 142)]
        samples = [(i * 100, flash if 32 <= i < 35 else settle if 80 <= i else base)
                   for i in range(101)]
        selected = media.distinct_scenes(samples, 8)
        self.assertEqual(len(selected), 3)
        self.assertTrue(3200 <= selected[1] < 3500)
        self.assertTrue(8000 <= selected[2])
        self.assertEqual(len(media.distinct_scenes(samples, 2)), 2)
        self.assertEqual(len(media.distinct_scenes([(1, base), (1000, base)], 8)), 1)
        self.assertEqual(media.distinct_scenes(samples, 3, {100, 5200, 8900}), [3300])
        self.assertEqual(media.distinct_scenes(samples, 3, {0, 3200, 9800}), [])

    def test_details_use_clean_pixels_around_one_known_target(self):
        target = dict(id=1, x=.99, y=.01)
        other = dict(id=2, x=.01, y=.95)
        self.assertEqual(media.detail_bounds(1920, 1080, target), (1440, 0, 480, 270))
        line = dict(target, strokes=[[[.99, .01, 0], [.05, .96, 450]]])
        self.assertEqual(media.detail_bounds(1920, 1080, line), (35, 0, 1885, 1080))
        self.assertIsNone(explore.focus([target, other], [.2, .5], None))
        self.assertEqual(explore.focus([target, other], [.2, .5], 2), other)
        self.assertIsNone(explore.focus([target], [.2, .5], 3))
        self.assertEqual(explore.focus([], [.2, .5], None), dict(x=.2, y=.5))

    def test_notice_a_small_error_without_mistaking_drift_for_a_scene(self):
        w, h = 64, 36
        page = bytes([245] * (w * h * 3))
        drift = bytes([241] * len(page))
        toast = bytearray(page)
        for y in (32, 33):
            start = (y * w + 54) * 3
            toast[start:start + 24] = bytes([112, 50, 36] * 8)
        samples = [(100, page), (200, toast), (400, drift)]
        self.assertEqual(media.distinct_scenes(samples, 3, {100, 400}), [200])
        at, box = media.changed_region(toast, [(100, page)], w, h)
        self.assertEqual(at, 100)
        self.assertEqual(media.crop_bounds(1920, 1080, box), (1440, 810, 480, 270))
        self.assertIsNone(media.changed_region(drift, [(100, page)], w, h))
        self.assertIsNone(media.changed_region(bytes(len(page)), [(100, page)], w, h))

    def test_brief_error_survives_a_progress_bar_and_a_blinking_cursor(self):
        w, h = 64, 36
        samples = {}
        for i in range(32):
            image = bytearray([240] * w * h * 3)

            def paint(x, y, width, height):
                for row in range(y, y + height):
                    offset = (row * w + x) * 3
                    image[offset:offset + 3 * width] = bytes([60, 35, 18]) * width

            paint(4, 9, i, 4)
            if i % 4 < 2:
                paint(3, 5, 1, 2)
            if 10 <= i < 13:
                paint(54, 32, 8, 2)
            samples[100 * i] = image
        refs = [(t, samples[t]) for t in (0, 1800, 3100)]
        at, (compared, box) = media.brief_change(samples, refs, w, h)
        self.assertEqual(at, 1100)
        self.assertIn(compared, [0, 1800, 3100])
        self.assertEqual(media.crop_bounds(1920, 1080, box), (1440, 810, 480, 270))
        # If the user already has the frame, don't spend a slot on it again.
        self.assertIsNone(media.brief_change(samples, refs + [(at, samples[at])], w, h))
        # The same candidate goes to replay and the agent's moment request.
        with patch.object(media, "run", return_value=b"".join(samples.values())):
            found = media.scene_times("sample", list(samples), 3, {t for t, _ in refs})
            # Keep the opening picture and the brief change in a full report,
            # even if a larger animation would consume the available slots.
            self.assertEqual(media.scene_times("sample", list(samples), 2),
                             {0: None, at: (900, box)})
            self.assertEqual(media.scene_times("sample", list(samples), 1), {at: (900, box)})
            self.assertFalse(media.scene_times("sample", list(samples), 0))
        self.assertEqual(found[at], (compared, box))
        self.assertLessEqual(len(found), 3)

    def test_contact_sheet_spans_both_the_marked_and_unmarked_timeline(self):
        marks = [dict(id=i, ms=50*i, frame_ms=50*i, x=0, y=0, image=f"mark-{i:03}.jpg")
                 for i in range(1, 21)]
        scenes = [dict(frame_ms=i*25, image=f"scene-{i:02}.jpg") for i in range(1, 16)]
        sheet = media.highlights(marks, scenes)
        self.assertEqual([m[0] for m in sheet], sorted(set(m[0] for m in sheet)))
        self.assertEqual(len(sheet), 12)
        self.assertEqual(sum(m[1] == "Scene" for m in sheet), 4)
        self.assertEqual(sheet[0][0], 25)
        self.assertIn((50, "Mark 1", "mark-001.jpg"), sheet)
        self.assertEqual(sheet[-1], (1000, "Mark 20", "mark-020.jpg"))
        self.assertEqual(media.highlights([], scenes)[-1][0], 375)
        scenes[1]["change"] = {"image": "scene-02-change.jpg"}
        sheet = media.highlights(marks, scenes)
        self.assertEqual(len(sheet), 12)
        self.assertIn((50, "Brief change", "scene-02-change.jpg"), sheet)
        self.assertIn((50, "Mark 1", "mark-001.jpg"), sheet)

    def test_resize_limits_ink_to_correct_layout_but_preserves_speech_time(self):
        sizes = [(0, 900, 600), (1, 900, 600), (2, 600, 900), (6, 800, 600)]
        frames = [dict(pts_time=str(t), width=w, height=h) for t, w, h in sizes]
        marks = [dict(ms=t, x=.1, y=.5) for t in (550, 2130, 1940, 3540)]
        viewports = {"1": [1200, 800], "2": [600, 900], "3": [900, 600]}
        changes = media.align_resize(marks, viewports, frames)
        annotations.limit_overlays(marks, changes)
        self.assertEqual(changes, [2000, 6000])
        self.assertEqual([m["ms"] for m in marks], [550, 1999, 2000, 3540])
        self.assertEqual([m.get("press_ms") for m in marks], [None, 2130, 1940, None])
        self.assertEqual(annotations.normalized(marks), marks)
        self.assertFalse(annotations.valid(marks[1]))  # Not accepted as user-supplied input.
        self.assertTrue(annotations.active(marks[0], 1999))
        self.assertFalse(annotations.active(marks[0], 2000))
        self.assertFalse(annotations.active(marks[1], 2000))
        self.assertTrue(annotations.active(marks[2], 2000))
        rows = [dict(start_ms=t, end_ms=t+100, marks=[]) for t in (1940, 2130)]
        media.link_marks(rows, marks[1:3])
        self.assertEqual([r["marks"] for r in rows], [[2], [1]])

    def test_a_single_resize_can_have_several_intermediate_layouts(self):
        sizes = [(0, 900, 600), (2, 800, 600), (2.05, 700, 600), (2.10, 600, 900)]
        frames = [dict(pts_time=str(t), width=w, height=h) for t, w, h in sizes]
        marks = [dict(ms=t, x=.1, y=.5) for t in (2180, 1950, 2260)]
        viewports = {"0": [900, 600], "1": [600, 900], "2": [900, 600]}
        changes = media.align_resize(marks, viewports, frames)
        self.assertEqual(changes, [2000, 2050, 2100])
        self.assertEqual([m["ms"] for m in marks], [1999, 2100, 2260])
        self.assertEqual([m.get("press_ms") for m in marks], [2180, 1950, None])

    def test_size_boundaries_leave_unrelated_points_untouched(self):
        track = annotations.Track(self.take / "sample", [900, 600])
        for ms, size in [(0, [900, 600]), (2500, [900, 600]), (3500, [800, 600]), (3600, [800, 600])]:
            track.append(ms, size, None)
        self.assertEqual(track.resizes, [3500])
        marks = [dict(ms=1500, x=.1, y=.3), dict(ms=3500, x=.2, y=.4),
                 dict(ms=1600, x=.1, y=.3, strokes=[[[.1, .3, 0], [.2, .4, 600]]])]
        annotations.limit_overlays(marks, track.resizes)
        self.assertEqual([m.get("until_ms") for m in marks], [None, None, 3500])
        self.assertEqual(annotations.normalized(marks), marks)
        for bad in [dict(press_ms=-1), dict(press_ms=2000), dict(until_ms=None), dict(until_ms=1)]:
            with self.assertRaises(ValueError):
                annotations.normalized([dict(marks[0], **bad)])


if __name__ == "__main__":
    unittest.main()
