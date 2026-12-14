"""Local processing. All times in the public files are milliseconds."""
import bisect
import hashlib
import html
import json
import os
import subprocess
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


def whisper(wav, temp, model):
    run(APP / "whisper-cli", "-m", model, "-l", "auto",
        "-ml", "56", "-sow", "-oj", "-of", temp / "speech", "-f", wav)
    raw = json.loads((temp / "speech.json").read_text())
    return [{"start_ms": row["offsets"]["from"], "end_ms": row["offsets"]["to"],
             "text": row["text"].strip(), "marks": []}
            for row in raw["transcription"] if row["text"].strip()]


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
            if isinstance(rows, list) and all(
                    isinstance(r, dict) and isinstance(r.get("text"), str)
                    and type(r.get("start_ms")) is int and type(r.get("end_ms")) is int
                    and 0 <= r["start_ms"] <= r["end_ms"] and r.get("marks") == []
                    for r in rows):
                return rows, engine
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
        pass  # The report identifies the fallback engine if an optional model fails.
    return whisper(wav, temp, APP / "ggml-small.bin"), "small"


def timestamp(ms):
    minutes, rest = divmod(ms, 60000)
    return f"{minutes:02}:{rest / 1000:06.3f}"


def frame_times(video):
    pts = run("ffprobe", "-v", "error", "-select_streams", "v:0", "-show_packets",
              "-show_entries", "packet=pts_time", "-of", "csv=p=0", video)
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


def write_report(dest, rows, marks, overview, engine="small", requested="small"):
    report = {"segments": rows, "marks": marks, "overview": overview,
              "engine": engine, "requested_engine": requested}
    (dest / "timeline.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    lines = ["# Walkthrough", "", "## Speech", ""]
    for i, row in enumerate(rows, 1):
        links = " ".join(f"[Mark {n}]({marks[n-1]['image']})" for n in row["marks"])
        start, end = timestamp(row["start_ms"]), timestamp(row["end_ms"])
        # Keep recognized speech literal even in a Markdown preview.
        speech = html.escape(row["text"]).replace("[", "&#91;").replace("]", "&#93;")
        lines.append(f"{i}. **{start} – {end}** {speech} {links}".rstrip())
    lines.extend(["", "## Selected frames", "",
                  "Positions are percentages from the left and top. Speech links are approximate.", ""])
    for m in marks:
        ref = f"speech {m['segment']}" if "segment" in m else "no nearby speech"
        lines.append(f"- [{timestamp(m['ms'])} · Mark {m['id']}]({m['image']}) "
                     f"at ({m['x']:.1%}, {m['y']:.1%}) · {ref}")
    if overview:
        lines.append(f"- [Midpoint]({overview['image']}) at {timestamp(overview['frame_ms'])}")
    (dest / "walkthrough.md").write_text("\n".join(lines) + "\n")


def export(folder, marks, requested):
    video = folder / "take.webm"
    with TemporaryDirectory(dir=folder) as tmp:
        temp = Path(tmp)
        rows, engine = transcribe(video, temp, requested)
        times = frame_times(video)
        dest = temp / "export"
        dest.mkdir()
        link_marks(rows, marks)
        overview = None
        for mark in marks:
            ms = select_frame(times, mark["ms"])
            mark["frame_ms"] = ms
            screenshot(video, dest / mark["image"], ms, mark)
        if not marks:
            ms = select_frame(times, times[-1] // 2)
            overview = {"image": "overview.jpg", "frame_ms": ms}
            screenshot(video, dest / overview["image"], ms, None)
        write_report(dest, rows, marks, overview, engine, requested)
        dest.rename(folder / "export")
