"""Small, scriptable local queries into the original video and its timeline."""
import argparse
import json
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import annotations
import media


def parse_time(value):
    match = re.fullmatch(r"(?:(\d+):([0-5]?\d)|(\d+))(?:[.](\d{1,3}))?", value)
    if not match:
        raise argparse.ArgumentTypeError("Use seconds or MM:SS.mmm")
    return (int(match[1] or "0") * 60 + int(match[2] or match[3])) * 1000 + int(
        (match[4] or "").ljust(3, "0"))


def options():
    parser = argparse.ArgumentParser(prog="pointtake", description=(
        "Run without arguments for the recorder. These commands return local JSON. "
        "Use --mark, --mark-mode, --mark-time or --stop-recording while recording."))
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record", help="open the native picker without a browser window")
    record.add_argument("surface", choices=("window", "screen"))
    record.add_argument("--copy", action="store_true", help="copy only the local context command on save")
    record.add_argument("--notify", action="store_true", help="show desktop feedback when running from a shortcut")
    sub.add_parser("doctor", help="check the installation and desktop without starting capture")
    sub.add_parser("list", help="list saved recordings, newest first")
    for command, help_text in [
        ("context", "build or reuse a local walkthrough, or examine a moment with --at"),
        ("summary", "show video, duration, available context and export location"),
        ("transcript", "read saved speech, transcribing locally if needed"),
        ("marks", "show every point, drawing and frame with its timestamp"),
        ("pointer", "read changes of cursor position within the recording"),
        ("frame", "extract one annotated image at a given moment"),
        ("frames", "sample images over an interval"),
        ("clip", "extract an interval of the original video and audio"),
    ]:
        task = sub.add_parser(command, help=help_text)
        task.add_argument("take", help="recording ID, unique prefix or latest")
        if command in ("frames", "clip", "pointer", "transcript", "marks"):
            required = command in ("frames", "clip")
            task.add_argument("--from", type=parse_time, required=required, dest="start", default=0)
            task.add_argument("--to", type=parse_time, required=required, dest="end")
        if command == "frames":
            task.add_argument("--fps", type=int, default=1, choices=range(1, 16))
        if command == "clip":
            task.add_argument("--annotated", action="store_true", help="render the pointer, points and strokes in the video")
        if command in ("frame", "context"):
            where = task.add_mutually_exclusive_group(required=command == "frame")
            where.add_argument("--at", type=parse_time, help="time in seconds or MM:SS.mmm")
            if command == "context":
                where.add_argument("--mark", type=int, help="inspect a numbered point, frame or drawing")
                where.add_argument("--find", help="inspect the moment of a spoken phrase")
        if command == "transcript":
            task.add_argument("--find", help="filter by words in the speech")
        if command in ("frame", "frames", "context"):
            task.add_argument("--clean", action="store_true", help="omit the annotation layer")
    return parser


def matching(rows, query):
    words = query.casefold().split()
    if not words:
        raise ValueError("Provide words to search for.")
    return [r for r in rows if all(w in r["text"].casefold() for w in words)]


def speech_moments(rows, marks, length):
    """Prefer a unique, explicit reference in a phrase. Otherwise show its middle."""
    for row in rows:
        ids = row["marks"]
        moment = marks[ids[0] - 1]["ms"] if len(ids) == 1 else (row["start_ms"] + row["end_ms"]) // 2
        yield dict(row, at_ms=min(length, moment))


def clip_command(take, start, end, clean):
    command = f"pointtake clip {take} --from {media.timestamp(start)} --to {media.timestamp(end)}"
    return command if clean else command + " --annotated"


def choose(takes, key):
    if key == "latest" and takes:
        return takes[0]
    matches = [t for t in takes if key and t["id"].startswith(key)]
    if not matches:
        raise ValueError("No matching saved recording. Check pointtake list.")
    if len(matches) > 1:
        raise ValueError("Ambiguous recording. Use a longer ID prefix.")
    return matches[0]


def focus(ink, cursor, number):
    """A selected gesture takes priority. Never guess which of two marks was meant."""
    if number is not None:
        return next((m for m in ink if m["id"] == number), None)
    if len(ink) == 1:
        return ink[0]
    if not ink and cursor:
        return {"x": cursor[0], "y": cursor[1]}


def extract(video, opts, marks, track, *, nearby=None):
    folder = video.parent
    # Each successful query creates one private, self-contained result.
    with TemporaryDirectory(dir=folder) as tmp:
        dest = Path(tmp) / "output"
        dest.mkdir(mode=0o700)
        result = {"take": folder.name}
        if opts.command == "clip":
            name = "clip.webm"
            projected = media.clip(video, dest / name, opts.start, opts.end, marks,
                                   track=track if opts.annotated else None)
            result.update(clip=name, start_ms=opts.start, end_ms=opts.end,
                          marks=projected, annotated=opts.annotated)
        else:
            times = media.frame_times(video)
            frames = result["frames"] = []
            if nearby is not None:
                requests = sorted({max(0, opts.at - 1500), opts.at, min(opts.end, opts.at + 1500)})
                result.update(nearby)
            elif opts.command == "frame":
                requests = [opts.at]
            else:
                count = ((opts.end - opts.start) * opts.fps + 999) // 1000
                if count > 120:
                    raise ValueError("Request up to 120 frames at a time.")
                requests = [opts.start + i * 1000 // opts.fps for i in range(count)]
            for ms in requests:
                pts = media.select_frame(times, ms)
                ink = [m for m in marks if annotations.active(m, ms)]
                selected = nearby is not None and ms == opts.at
                if selected and opts.mark is not None:
                    # Mirror the focused replay frame. Nearby frames, the
                    # marks list and a suggested clip retain all gestures.
                    result["selected_mark"] = opts.mark
                    ink = [m for m in ink if m["id"] == opts.mark]
                name = f"frame-{ms:09}.jpg"
                cursor = annotations.pointer_at(track, ms)
                target = focus(ink, cursor, opts.mark) if selected else None
                detail = media.screenshot(video, dest / name, pts, None if opts.clean else ink,
                                          cursor=None if opts.clean else cursor, detail=target)
                if detail:
                    result["detail"] = detail
                frames.append(dict(ms=ms, frame_ms=pts, image=name, pointer=cursor,
                                   marks=[m["id"] for m in ink]))

            def label(ms):
                if nearby is None:
                    return "Sample"
                return "Selected" if ms == opts.at else "Before" if ms < opts.at else "After"

            items = [(f["ms"], label(f["ms"]), f["image"]) for f in media.spread(frames, 12)]
            if nearby is not None:
                # Speech can follow a fleeting event. Include visually distinct
                # pictures in this interval that the three stills would miss.
                window = media.interval_frames(times, nearby["from_ms"], nearby["to_ms"])
                scenes = media.storyboard(video, window, dest, limit=3,
                                          covered={f["frame_ms"] for f in frames})
                if scenes:
                    result["scenes"] = scenes
                    for scene in scenes:
                        items.append((scene["frame_ms"], "Scene", scene["image"]))
                        if crop := scene.get("change"):
                            items.append((scene["frame_ms"], "Change detail", crop["image"]))
                    items.sort(key=lambda t: t[0])
            if sheet := media.contact_sheet(dest, items):
                result["contact_sheet"] = sheet["image"]
        (dest / "index.json").write_text(json.dumps(result, indent=2))
        target = folder / ("extract-" + Path(tmp).name)
        media.rename_new(dest, target)
        return dict(result, directory=str(target))


def query(root, listing, opts):
    takes = [t for t in listing(root) if t["ready"]]
    if opts.command == "list":
        return [{**{k: t[k] for k in ("id", "created", "size", "transcribed", "exported")},
                 "surface": t.get("surface"), "marks": len(t["marks"])} for t in takes]
    folder = root / choose(takes, opts.take)["id"]
    with media.exclusive(folder):
        # A concurrent replay edit may have completed between listing and locking.
        take = json.loads((folder / "info.json").read_text())
        return inspect(folder, take, opts)


def cached_report(latest, marks, speech):
    """A partial export must not hide a mark, even when its transcript survived."""
    def present(name):
        path = latest / name
        return not path.is_symlink() and path.is_file()

    try:
        if not present("walkthrough.md") or not present("timeline.json"):
            return
        data = json.loads((latest / "timeline.json").read_text())
        if (data["format"] != media.REPORT_VERSION or data["take"] != latest.parent.name
                or not isinstance(data["marks"], list) or not isinstance(data.get("scenes", []), list)
                or len(data["marks"]) != len(marks)):
            return
        rows = [dict(row, marks=[]) for row in speech["segments"]]
        expected = [dict(m) for m in marks]
        media.link_marks(rows, expected)
        if data["segments"] != rows:
            return
        for saved, original in zip(data["marks"], expected):
            if (type(saved["frame_ms"]) is not int or saved != dict(original, frame_ms=saved["frame_ms"])
                    or not present(original["image"])):
                return
        for i, scene in enumerate(data.get("scenes", []), 1):
            if (type(scene["frame_ms"]) is not int or scene["frame_ms"] < 0
                    or scene["image"] != f"scene-{i:02}.jpg" or not present(scene["image"])):
                return
            if "change" in scene and (scene["change"]["image"] != f"scene-{i:02}-change.jpg"
                                      or not present(scene["change"]["image"])):
                return
        if not marks and (data["overview"]["image"] != "overview.jpg" or not present("overview.jpg")):
            return
        if "contact_sheet" in data and (
                data["contact_sheet"]["image"] != "contact.jpg" or not present("contact.jpg")):
            return
        return data
    except (OSError, ValueError, KeyError, TypeError):
        return


def report(folder, marks, length):
    state = media.saved(folder)
    if state.get("unreadable"):
        raise ValueError("Saved speech is unreadable. Retranscribe it in Pointtake.")
    latest = folder / state["latest"] if state.get("export_current") else None
    data = cached_report(latest, marks, state["speech"]) if latest else None
    if not data:
        latest = media.export(folder, marks, media.engines()["default"])
        data = json.loads((latest / "timeline.json").read_text())
    result = dict(take=folder.name, duration_ms=length, video=str(media.recording(folder)),
                  walkthrough=str(latest / "walkthrough.md"), timeline=str(latest / "timeline.json"),
                  segments=len(data["segments"]), marks=len(data["marks"]), scenes=len(data.get("scenes", [])),
                  engine=data.get("engine"), inspect=f"pointtake context {folder.name} --at MM:SS.mmm",
                  search=f'pointtake context {folder.name} --find "words"')
    if data.get("contact_sheet"):
        result["contact_sheet"] = str(latest / "contact.jpg")
    for scene in data.get("scenes", []):
        if change := scene.get("change"):
            ms = scene["frame_ms"]
            result["brief_change"] = dict(frame_ms=ms, image=str(latest / change["image"]),
                                          inspect=f"pointtake context {folder.name} --at {media.timestamp(ms)}")
            break
    return result


def inspect(folder, take, opts):
    video = media.recording(folder)
    length = media.duration(video)
    marks = annotations.normalized(take["marks"])
    if opts.command == "context" and opts.mark is not None:
        if not 1 <= opts.mark <= len(marks):
            raise ValueError(f"No mark {opts.mark}. This recording has {len(marks)} marks.")
        opts.at = marks[opts.mark - 1]["ms"]
    if opts.command == "summary":
        _, version = media.versions(folder)
        return dict(id=folder.name, video=str(video), duration_ms=length, bytes=video.stat().st_size,
                    surface=take.get("surface"), marks=len(marks), pointer=(folder / "pointer.jsonl").is_file(),
                    transcript=bool(media.saved(folder)["speech"]),
                    export=str(folder / media.export_name(version)) if version else None)
    if opts.command == "context" and opts.at is None and opts.find is None:
        if opts.clean:
            raise ValueError("Use --clean with --at, --mark or --find to get nearby frames without ink.")
        return report(folder, marks, length)
    if opts.command in ("frame", "context"):
        if opts.at is not None and opts.at > length:
            raise ValueError(f"Time outside recording ({media.timestamp(length)})")
    else:
        if opts.end is None:
            opts.end = length + 1
        elif opts.end > length:
            raise ValueError(f"Time outside recording ({media.timestamp(length)})")
        if opts.start >= opts.end:
            raise ValueError("Choose a nonempty interval.")
    if opts.command in ("transcript", "context"):
        state = media.saved(folder)
        if state.get("unreadable"):
            raise ValueError("Saved speech is unreadable. Retranscribe it in Pointtake.")
        speech = state["speech"] or media.recognize(folder, media.engines()["default"])
        rows = speech["segments"]
        media.link_marks(rows, [dict(m) for m in marks])
        hits = matching(rows, opts.find) if opts.find is not None else rows
        if opts.command == "transcript":
            return dict(speech, segments=[r for r in hits if r["start_ms"] < opts.end
                        and opts.start < r["end_ms"]])
        if opts.find is not None:
            matches = list(speech_moments(hits, marks, length))
            if len(matches) != 1:
                # Ambiguous searches should be cheap and never silently choose
                # the wrong occurrence or create hundreds of unwanted files.
                for match in matches:
                    # Preserve the selected gesture if several marks overlap.
                    selector = (f"--mark {match['marks'][0]}" if len(match["marks"]) == 1
                                else f"--at {media.timestamp(match['at_ms'])}")
                    match["inspect"] = f"pointtake context {folder.name} {selector}"
                    if opts.clean:
                        match["inspect"] += " --clean"
                return dict(take=folder.name, matches=matches)
            opts.at = matches[0]["at_ms"]
            if len(matches[0]["marks"]) == 1:
                opts.mark = matches[0]["marks"][0]
        start = max(0, opts.at - media.NEARBY_MS)
        # Include the explanation given during a long drawing, including
        # speech that began several seconds after the first stroke.
        duration = annotations.stroke_duration(marks[opts.mark - 1]) if opts.mark else 0
        opts.end = min(length, opts.at + max(media.NEARBY_MS, duration + 1000))
        nearby = dict(at_ms=opts.at, from_ms=start, to_ms=opts.end, engine=speech["engine"],
                      segments=[r for r in rows if r["start_ms"] <= opts.end and start <= r["end_ms"]],
                      marks=[dict(m, id=i) for i, m in enumerate(marks, 1)
                             if start <= m["ms"] <= opts.end or annotations.active(m, start)])
        # A long gesture or spoken explanation can extend past the stills.
        # Include the complete event in the suggested video, within the take.
        finish = [m["ms"] + annotations.stroke_duration(m) + 1000 for m in nearby["marks"]
                  if annotations.active(m, opts.at)]
        if opts.find is not None:
            start = max(0, min(start, matches[0]["start_ms"] - 1000))
            finish.append(matches[0]["end_ms"] + 1000)
        end = min(length, max([opts.end, *finish]))
        if start < end:
            nearby["clip_command"] = clip_command(folder.name, start, end, opts.clean)
        if opts.find is not None:
            nearby["matches"] = matches
        for i, mark in enumerate(marks, 1):
            mark["id"] = i
        return extract(video, opts, marks, annotations.read_track(folder), nearby=nearby)
    for i, mark in enumerate(marks, 1):
        mark["id"] = i
    if opts.command == "marks":
        return [m for m in marks if opts.start <= m["ms"] < opts.end]
    track = annotations.read_track(folder)
    if opts.command == "pointer":
        return {"at_start": annotations.pointer_at(track, opts.start),
                "changes": [p for p in track if opts.start < p[0] < opts.end]}
    return extract(video, opts, marks, track)


def start_recording(opts, recorder):
    if not opts.notify:
        return recorder(opts)
    import native
    import pointer

    try:
        # A launcher action has no visible terminal for Ctrl+C.
        pointer.refresh_niri_socket()
        if not native.has_panel():
            raise ValueError("Check floating controls with pointtake doctor before using a desktop shortcut.")
        result = recorder(opts)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        pointer.notify(str(exc) if isinstance(exc, ValueError) else "Recording failed. Check pointtake doctor.")
        raise
    if not result.get("cancelled"):
        pointer.notify("Saved. Local command copied for your agent." if result.get("copied") else
                       "Saved. Open Pointtake to review the recording and copy its local command.")
    return result


def main(root, listing, recorder):
    parser = options()
    opts = parser.parse_args()
    try:
        if opts.command == "doctor":
            import native
            result = native.diagnostics()
        else:
            result = start_recording(opts, recorder) if opts.command == "record" else query(root, listing, opts)
        print(json.dumps(result, ensure_ascii=False))
    except BlockingIOError:
        parser.exit(1, "pointtake: Recording in use. Wait for the current operation to finish.\n")
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"pointtake: {exc}\n")
