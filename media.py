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

APP = Path(__file__).resolve().parent


def run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL).stdout


def ffmpeg(*args):
    run("ffmpeg", "-nostdin", "-v", "error", "-y", *args)


def finalize(folder):
    # MediaRecorder streams have no seek index. Remux without transcoding.
    source = folder / "stream.part"
    with TemporaryDirectory(dir=folder) as temp:
        target = Path(temp) / "indexed.webm"
        ffmpeg("-i", source, "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", target)
        target.replace(folder / "take.webm")
    source.unlink()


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


def verify_turbo(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    if digest.hexdigest() != TURBO_SHA256:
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
    run(APP / "whisper-cli", "-m", model, "-l", "auto",
        "-ml", "56", "-sow", "-oj", "-of", temp / "speech", "-f", wav)
    raw = json.loads((temp / "speech.json").read_text())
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


def frame_times(video):
    # CSV can append side data such as Matroska BlockAdditional to each PTS.
    pts = run("ffprobe", "-v", "error", "-select_streams", "v:0",
              "-show_entries", "packet=pts_time", "-of", "default=nw=1:nk=1", video)
    return sorted(round(float(p) * 1000) for p in pts.splitlines() if p)


def select_frame(times, ms):
    # Use the displayed frame, including on a static screen with sparse frames.
    return times[max(0, bisect.bisect_right(times, ms) - 1)]


def screenshot(video, path, ms, mark):
    args = []
    if mark:
        x, y = mark["x"], mark["y"]
        # Concentric contrasting outlines leave the target itself readable.
        boxes = [f"drawbox=x=iw*{x}-{r}:y=ih*{y}-{r}:w={2*r}:h={2*r}:c={c}:t={t}"
                 for r, c, t in [(21, "black", 6), (20, "0xffca28", 4)]]
        args = ["-vf", ",".join(boxes)]
    ffmpeg("-ss", str(max(0, ms - 1) / 1000), "-i", video, *args,
           "-frames:v", "1", "-q:v", "2", path)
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


def write_report(dest, rows, marks, overview, engine="small", requested="small", transcript_version=0):
    report = {"segments": rows, "marks": marks, "overview": overview,
              "engine": engine, "requested_engine": requested, "transcript_version": transcript_version}
    (dest / "timeline.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    lines = ["# Walkthrough", "", "## Speech", ""]

    def label(mark):
        return ("Frame" if mark.get("kind") == "frame" else "Mark") + f" {mark['id']}"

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


def saved(folder):
    version, exported = versions(folder)
    state = {"revision": f"{version}/{exported}", "latest": export_name(exported) if exported else None,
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
        state["export_current"] = not version
        if version:
            # An earlier export is an independent snapshot. Its absence or
            # damage must never prevent access to a good standalone transcript.
            timeline = folder / state["latest"] / "timeline.json"
            try:
                if not timeline.is_symlink():
                    report = json.loads(timeline.read_text())
                    # A missing standalone file can cause its number to be reused.
                    # Compare speech too, ignoring links added during export.
                    if report.get("transcript_version") == version:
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
        rows, engine = transcribe(folder / "take.webm", temp, requested)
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


def export(folder, marks, requested):
    state = saved(folder)
    if state.get("unreadable"):
        raise ValueError
    speech = state["speech"] or recognize(folder, requested)
    rows = speech["segments"]
    video = folder / "take.webm"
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
        write_report(dest, rows, marks, overview, speech["engine"], speech["requested_engine"], version)
        target = folder / export_name(exported + 1)
        rename_new(dest, target)
