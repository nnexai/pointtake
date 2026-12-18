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
    sub.add_parser("list", help="list saved recordings, newest first")
    for command, help_text in [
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
        if command == "frame":
            task.add_argument("--at", type=parse_time, required=True)
        if command in ("frame", "frames"):
            task.add_argument("--clean", action="store_true", help="omit the annotation layer")
    return parser


def active(mark, ms):
    duration = mark["strokes"][-1][-1][2] if "strokes" in mark else 0
    return "x" in mark and mark["ms"] <= ms < mark["ms"] + 1800 + duration


def choose(takes, key):
    if key == "latest" and takes:
        return takes[0]
    matches = [t for t in takes if key and t["id"].startswith(key)]
    if not matches:
        raise ValueError("No matching saved recording. Check pointtake list.")
    if len(matches) > 1:
        raise ValueError("Ambiguous recording. Use a longer ID prefix.")
    return matches[0]


def extract(video, opts, marks, track):
    folder = video.parent
    # Each successful query creates one private, self-contained result.
    with TemporaryDirectory(dir=folder) as tmp:
        dest = Path(tmp) / "output"
        dest.mkdir(mode=0o700)
        result = {"take": folder.name}
        if opts.command == "clip":
            name = "clip.webm"
            media.ffmpeg("-ss", str(opts.start / 1000), "-i", video, "-t", str((opts.end - opts.start) / 1000),
                         "-map", "0:v:0", "-map", "0:a:0", "-c:v", "libvpx", "-deadline", "realtime",
                         "-cpu-used", "4", "-b:v", "1500k", "-c:a", "libopus", "-b:a", "48k", dest / name)
            result.update(clip=name, start_ms=opts.start, end_ms=opts.end,
                          marks=[m for m in marks if opts.start <= m["ms"] < opts.end])
        else:
            times = media.frame_times(video)
            frames = result["frames"] = []
            if opts.command == "frame":
                requests = [opts.at]
            else:
                count = ((opts.end - opts.start) * opts.fps + 999) // 1000
                if count > 120:
                    raise ValueError("Request up to 120 frames at a time.")
                requests = [opts.start + i * 1000 // opts.fps for i in range(count)]
            for ms in requests:
                pts = media.select_frame(times, ms)
                ink = [m for m in marks if active(m, ms)]
                name = f"frame-{ms:09}.jpg"
                media.screenshot(video, dest / name, pts, None if opts.clean else ink)
                frames.append(dict(ms=ms, frame_ms=pts, image=name, pointer=annotations.pointer_at(track, ms),
                                   marks=[m["id"] for m in ink]))
        (dest / "index.json").write_text(json.dumps(result, indent=2))
        target = folder / ("extract-" + Path(tmp).name)
        media.rename_new(dest, target)
        return dict(result, directory=str(target))


def query(root, listing, opts):
    takes = [t for t in listing(root) if t["ready"]]
    if opts.command == "list":
        return [{**{k: t[k] for k in ("id", "created", "size", "transcribed", "exported")},
                 "surface": t.get("surface"), "marks": len(t["marks"])} for t in takes]
    take = choose(takes, opts.take)
    folder = root / take["id"]
    video = media.recording(folder)
    length = media.duration(video)
    marks = take["marks"]
    if opts.command == "summary":
        _, version = media.versions(folder)
        return dict(id=take["id"], video=str(video), duration_ms=length, bytes=take["size"],
                    surface=take.get("surface"), marks=len(marks), pointer=take["pointer"],
                    transcript=bool(media.saved(folder)["speech"]),
                    export=str(folder / media.export_name(version)) if version else None)
    if opts.command == "frame":
        if opts.at > length:
            raise ValueError(f"Time outside recording ({media.timestamp(length)})")
    else:
        if opts.end is None:
            opts.end = length + 1
        elif opts.end > length:
            raise ValueError(f"Time outside recording ({media.timestamp(length)})")
        if opts.start >= opts.end:
            raise ValueError("Choose a nonempty interval.")
    if opts.command == "transcript":
        speech = media.saved(folder)["speech"] or media.recognize(folder, media.engines()["default"])
        media.link_marks(speech["segments"], marks)
        return dict(speech, segments=[r for r in speech["segments"]
                                     if r["start_ms"] < opts.end and opts.start < r["end_ms"]])
    if not all(map(annotations.valid, marks)):
        raise ValueError("This recording contains an invalid mark")
    for i, mark in enumerate(marks, 1):
        mark["id"] = i
    if opts.command == "marks":
        return [m for m in marks if opts.start <= m["ms"] < opts.end]
    track = annotations.read_track(folder)
    if opts.command == "pointer":
        return {"at_start": annotations.pointer_at(track, opts.start),
                "changes": [p for p in track if opts.start < p[0] < opts.end]}
    return extract(video, opts, marks, track)


def main(root, listing):
    parser = options()
    opts = parser.parse_args()
    try:
        print(json.dumps(query(root, listing, opts), ensure_ascii=False))
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"pointtake: {exc}\n")
