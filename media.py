"""Local processing. All times in the public files are milliseconds."""
import bisect
import ctypes
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

import annotations

APP = Path(__file__).resolve().parent


def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL).stdout


def ffmpeg(*args):
    run("ffmpeg", "-nostdin", "-v", "error", "-y", *args)


def recording(folder):
    """Use the original codecs from the recording backend."""
    path = folder / "take.mp4"
    if not path.is_file():
        path = folder / "take.webm"
    if path.is_symlink():
        raise FileNotFoundError
    return path


def unfinished(folder):
    movie = folder / "stream.mp4"
    return movie if movie.is_file() else folder / "stream.part"


def finalize(folder):
    # MediaRecorder streams have no seek index. Remux without transcoding.
    source = unfinished(folder)
    if source.is_symlink():
        raise FileNotFoundError
    with TemporaryDirectory(dir=folder) as temp:
        mp4 = source.suffix == ".mp4"
        target = Path(temp) / ("take.mp4" if mp4 else "take.webm")
        options = ["-movflags", "+faststart"] if mp4 else []
        ffmpeg("-i", source, "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", *options, target)
        target.replace(folder / target.name)
    source.unlink()


VAD = "ggml-silero-v6.2.0.bin"
VAD_SHA256 = "2aa269b785eeb53a82983a20501ddf7c1d9c48e33ab63a41391ac6c9f7fb6987"
TURBO = "ggml-large-v3-turbo-q5_0.bin"
TURBO_SHA256 = "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2"


def parakeet_root():
    configured = Path(os.environ.get("POINTTAKE_PARAKEET", ""))
    return configured if configured.is_absolute() else APP.parent / "pointtake-parakeet"


def engines():
    root = parakeet_root()
    choices = {"small": "Whisper small"}
    if (root / "env/bin/python").is_file() and (root / "parakeet.py").is_file():
        choices["parakeet"] = "Parakeet v3"
    if (APP / TURBO).is_file():
        choices["turbo"] = "Whisper Turbo"
    default = "parakeet" if (Path(os.environ.get("POINTTAKE_PARAKEET", "")).is_absolute()
                            and "parakeet" in choices) else "small"
    return {"choices": choices, "default": default}


def digest_of(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def verify_turbo(path):
    if digest_of(path) != TURBO_SHA256:
        raise ValueError("Turbo checksum mismatch")


def validate(rows):
    if not isinstance(rows, list):
        raise ValueError
    last = 0
    for row in rows:
        if (not isinstance(row, dict) or type(row.get("start_ms")) is not int
                or type(row.get("end_ms")) is not int
                or not last <= row["start_ms"] <= row["end_ms"] < 2**53
                or not isinstance(row.get("text"), str) or not row["text"].strip()
                or row.get("marks") != []):
            raise ValueError
        row["text"].encode("utf-8")
        last = row["start_ms"]
    return rows


def whisper(wav, temp, model):
    command = [APP / "whisper-cli", "-m", model, "-l", "auto", "-ml", "56",
               "-sow", "-oj", "-of", temp / "speech", "-f", wav]
    # Let whisper.cpp retain the clock mapping while skipping long pauses.
    # This avoids repeated speech and coarse timestamps over silent UI work.
    vad = APP / VAD
    output = temp / "speech.json"
    if vad.is_file() and digest_of(vad) == VAD_SHA256:
        try:
            run(*command, "--vad", "-vm", vad, "-vsd", "580", "-vp", "180", "-vo", "0")
        except subprocess.CalledProcessError:
            output.unlink(missing_ok=True)
        if not output.is_file():  # An older Homebrew CLI may lack VAD.
            run(*command)
    else:
        run(*command)
    raw = json.loads(output.read_text())
    if not isinstance(raw["transcription"], list):
        raise ValueError
    rows = [{"start_ms": row["offsets"]["from"], "end_ms": row["offsets"]["to"],
             "text": row["text"].strip(), "marks": []}
            for row in raw["transcription"]]
    return validate(rows)


def transcribe(video, temp, engine):
    wav = temp / "audio.wav"
    # Preserve the mic's initial offset relative to the video.
    ffmpeg("-i", video, "-vn", "-af", "aresample=16000:async=1:first_pts=0",
           "-ac", "1", "-ar", "16000", wav)
    try:
        if engine == "turbo":
            verify_turbo(APP / TURBO)
            return whisper(wav, temp, APP / TURBO), engine
        if engine == "parakeet":
            root = parakeet_root()
            rows = json.loads(run(root / "env/bin/python", "-I", root / "parakeet.py", wav))
            return validate(rows), engine
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass  # The report identifies the fallback engine if an optional model fails.
    try:
        # Never read partial Turbo output if the fallback produces no file.
        if engine == "turbo":
            (temp / "speech.json").unlink(missing_ok=True)
        return whisper(wav, temp, APP / "ggml-small.bin"), "small"
    except (KeyError, TypeError, AttributeError) as exc:
        raise ValueError from exc


def timestamp(ms):
    minutes, rest = divmod(ms, 60000)
    return f"{minutes:02}:{rest / 1000:06.3f}"


def duration(video):
    value = run("ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "csv=p=0", video)
    return round(float(value) * 1000)


def frame_times(video):
    # CSV can append side data such as Matroska BlockAdditional to each PTS.
    pts = run("ffprobe", "-v", "error", "-select_streams", "v:0",
              "-show_entries", "packet=pts_time", "-of", "default=nw=1:nk=1", video)
    times = sorted(round(float(p) * 1000) for p in pts.splitlines() if p and p != b"N/A")
    if not times:
        raise ValueError("Recording contains no video frames")
    return times


def select_frame(times, ms):
    # Use the displayed frame, including on a static screen with sparse frames.
    return times[max(0, bisect.bisect_right(times, ms) - 1)]


def screenshot(video, path, ms, mark=None):
    """Seek to a real presentation timestamp. Ink is a separate, optional layer."""
    args = ("-ss", str(max(0, ms - 1) / 1000), "-i", video, "-frames:v", "1")
    if not mark:
        ffmpeg(*args, "-q:v", "2", path)
    else:
        frame = run("ffmpeg", "-nostdin", "-v", "error", *args, "-vcodec", "ppm",
                    "-f", "image2pipe", "-")
        header, dims, maxval, rgb = frame.split(b"\n", 3)
        w, h = map(int, dims.split())
        if header != b"P6" or maxval != b"255" or len(rgb) != w*h*3:
            raise ValueError("Invalid picture")
        pixels = bytearray(rgb)
        annotations.draw(pixels, w, h, mark if isinstance(mark, list) else [mark])
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-s", f"{w}x{h}", "-i", "pipe:0", "-frames:v", "1", "-q:v", "2", path],
                       input=pixels, stderr=subprocess.DEVNULL, check=True)
    if not path.is_file():
        raise ValueError("Missing video frame")


def link_marks(rows, marks):
    for number, mark in enumerate(marks, 1):
        mark.update(id=number, image=f"mark-{number:03}.jpg")
        ms = mark["ms"]
        if rows:
            # Whisper can extend the preceding segment through a pause. A click
            # at the onset of speech can slightly precede the next timestamp.
            def rank(i, ms=ms):
                row = rows[i]
                start = row["start_ms"]
                distance = max(start - ms, ms - row["end_ms"], 0)
                return (abs(start - ms) > 350, distance, abs(start - ms))

            index = min(range(len(rows)), key=rank)
            distance = rank(index)[1]
            if distance <= 2000:
                rows[index]["marks"].append(number)
                mark["segment"] = index + 1


def write_report(dest, rows, marks, overview, engine="small", requested="small", transcript_version=0,
                 *, edit=0, scenes=(), track=(), take=None):
    report = {"segments": rows, "marks": marks, "overview": overview,
              "engine": engine, "requested_engine": requested, "transcript_version": transcript_version}
    if edit:
        report["edit"] = edit
    if scenes:
        report["scenes"] = scenes
    if track:
        report["pointer"] = track
    if take:
        report["take"] = take
    (dest / "timeline.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    lines = ["# Walkthrough", "", "## Speech", ""]

    if take:
        lines[2:2] = [f"Local recording `{take}`. Use `pointtake frame {take} --at MM:SS` "
                      f"or `pointtake clip {take} --from MM:SS --to MM:SS` to inspect any moment.", ""]
    if scenes:
        lines[2:2] = ["## Visual timeline", "",
                      " · ".join(f"[{timestamp(s['frame_ms'])}]({s['image']})" for s in scenes), ""]

    def label(mark):
        return ("Frame" if mark.get("kind") == "frame" else "Drawing" if "strokes" in mark else "Mark") + f" {mark['id']}"

    for i, row in enumerate(rows, 1):
        links = " ".join(f"[{label(marks[n-1])}]({marks[n-1]['image']})" for n in row["marks"])
        start, end = timestamp(row["start_ms"]), timestamp(row["end_ms"])
        # Keep recognized speech literal even in a Markdown preview.
        speech = html.escape(row["text"]).replace("[", "&#91;").replace("]", "&#93;")
        lines.append(f"{i}. **{start} – {end}** {speech} {links}".rstrip())
    lines.extend(["", "## Selected frames", "",
                  "Positions are percentages from the left and top. Speech links are approximate.", ""])
    for m in marks:
        ref = f"speech {m['segment']}" if "segment" in m else "no nearby speech"
        location = ("whole frame" if m.get("kind") == "frame" else
                    f"at ({m['x']:.1%}, {m['y']:.1%})")
        lines.append(f"- [{timestamp(m['ms'])} · {label(m)}]({m['image']}) {location} · {ref}")
    if overview:
        lines.append(f"- [Midpoint]({overview['image']}) at {timestamp(overview['frame_ms'])}")
    (dest / "walkthrough.md").write_text("\n".join(lines) + "\n")


def rename_new(source, target):
    # Path.rename can silently replace an empty directory. Require an exclusive
    # rename even if another program creates the destination during the move.
    libc = ctypes.CDLL(None, use_errno=True)
    src, dst = os.fsencode(source), os.fsencode(target)
    if sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        result = libc.renamex_np(src, dst, 4)  # RENAME_EXCL
    elif sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        result = libc.renameat2(-100, src, -100, dst, 1)  # AT_FDCWD, RENAME_NOREPLACE
    else:
        raise OSError
    if result:
        raise OSError(ctypes.get_errno(), "Cannot move recording")


def versions(folder):
    transcript = exported = 0
    for entry in folder.iterdir():
        if entry.is_symlink():
            continue
        match = re.fullmatch(r"transcript-([1-9][0-9]*)[.]json", entry.name)
        if match and entry.is_file():
            transcript = max(transcript, int(match[1]))
        match = re.fullmatch(r"export(?:-([1-9][0-9]*))?", entry.name)
        if match and match[1] != "1" and entry.is_dir():
            exported = max(exported, int(match[1] or 1))
    return transcript, exported


def export_name(number):
    return "export" if number == 1 else f"export-{number}"


def edit_number(folder):
    info = folder / "info.json"
    if not info.is_file():
        return 0
    return json.loads(info.read_text()).get("edit", 0)


def revision(folder, version, exported):
    edit = edit_number(folder)
    return f"{version}/{exported}" + (f"/{edit}" if edit else "")


def saved(folder):
    version, exported = versions(folder)
    state = {"revision": revision(folder, version, exported), "latest": export_name(exported) if exported else None,
             "speech": None}
    if not version and not exported:
        return state
    # Legacy reports are read in place. Discard old links before any relinking.
    path = (folder / f"transcript-{version}.json" if version else
            folder / state["latest"] / "timeline.json")
    try:
        if path.is_symlink():
            raise ValueError
        data = json.loads(path.read_text())
        rows = data["segments"]
        if not isinstance(rows, list):
            raise ValueError
        for row in rows:
            row["marks"] = []
        state["speech"] = {"segments": validate(rows), "engine": data.get("engine"),
                           "requested_engine": data.get("requested_engine")}
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        state["unreadable"] = True
    if exported and state["speech"]:
        state["export_current"] = not version and not edit_number(folder)
        if version:
            # An earlier export is an independent snapshot. Its absence or
            # damage must never prevent access to a good standalone transcript.
            timeline = folder / state["latest"] / "timeline.json"
            try:
                if not timeline.is_symlink():
                    report = json.loads(timeline.read_text())
                    # A missing standalone file can cause its number to be reused.
                    # Compare speech too, ignoring links added during export.
                    if (report.get("transcript_version") == version
                            and report.get("edit", 0) == edit_number(folder)):
                        for row in report["segments"]:
                            row["marks"] = []
                        state["export_current"] = all(
                            report.get(key) == value for key, value in state["speech"].items())
            except (OSError, ValueError, AttributeError, KeyError, TypeError):
                pass
    return state


def recognize(folder, requested):
    version, _ = versions(folder)
    with TemporaryDirectory(dir=folder) as tmp:
        temp = Path(tmp)
        rows, engine = transcribe(recording(folder), temp, requested)
        validate(rows)
        if engine not in (requested, "small"):
            raise ValueError
        if not rows and (saved(folder)["speech"] or {}).get("segments"):
            raise ValueError("No replacement speech")
        speech = dict(segments=rows, engine=engine, requested_engine=requested)
        path = temp / "transcript.json"
        path.write_text(json.dumps(speech, ensure_ascii=False))
        # Publish only a complete new version, never replace an existing file.
        rename_new(path, folder / f"transcript-{version + 1}.json")
        return speech


def storyboard(video, times, dest, limit=8):
    """Cover the full take, even long intervals without marks or speech."""
    if len(times) < 3 or times[-1] < 1000:
        return []
    count = min(limit, max(2, 1 + times[-1] // 5000))
    chosen = sorted({select_frame(times, times[-1] * (i + .5) / count) for i in range(count)})
    scenes = []
    for i, ms in enumerate(chosen, 1):
        name = f"scene-{i:02}.jpg"
        ffmpeg("-ss", str(max(0, ms - 1) / 1000), "-i", video, "-vf",
               "scale='min(720,iw)':-2", "-frames:v", "1", "-q:v", "3", dest / name)
        scenes.append({"frame_ms": ms, "image": name})
    return scenes


def export(folder, marks, requested):
    state = saved(folder)
    if state.get("unreadable"):
        raise ValueError
    speech = state["speech"] or recognize(folder, requested)
    rows = speech["segments"]
    video = recording(folder)
    with TemporaryDirectory(dir=folder) as tmp:
        temp = Path(tmp)
        times = frame_times(video)
        dest = temp / "export"
        dest.mkdir()
        link_marks(rows, marks)
        overview = None
        for mark in marks:
            ms = select_frame(times, mark["ms"])
            mark["frame_ms"] = ms
            screenshot(video, dest / mark["image"], ms, None if mark.get("kind") == "frame" else mark)
        if not marks:
            ms = select_frame(times, times[-1] // 2)
            overview = {"image": "overview.jpg", "frame_ms": ms}
            screenshot(video, dest / overview["image"], ms, None)
        version, exported = versions(folder)
        scenes = storyboard(video, times, dest)
        write_report(dest, rows, marks, overview, speech["engine"], speech["requested_engine"], version,
                     edit=edit_number(folder), scenes=scenes, track=annotations.read_track(folder), take=folder.name)
        target = folder / export_name(exported + 1)
        rename_new(dest, target)
