"""Local processing. All times in the public files are milliseconds."""
import bisect
import ctypes
import fcntl
import hashlib
import html
import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import annotations

APP = Path(__file__).resolve().parent


@contextmanager
def exclusive(folder):
    """The CLI and the local server share a library, even across processes."""
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not os.path.samestat(os.fstat(fd), folder.stat(follow_symlinks=False)):
            raise FileNotFoundError
        yield
    finally:
        os.close(fd)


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


def align_resize(marks, viewports, frames):
    """Keep a gesture on the right side of a tab resize.

    The tab and Chrome's encoder use different clock origins. An event a few
    ms before a resize can otherwise land on the first frame of the new size.
    Only adjust across a nearby, observed change to the matching aspect.
    """
    sizes = []
    starts = []
    for frame in frames:
        size = frame["width"], frame["height"]
        if not sizes or sizes[-1] != size:
            sizes.append(size)
            starts.append(round(float(frame["pts_time"]) * 1000))
    if len(starts) < 2:
        return []
    for index, (width, height) in viewports.items():
        mark = marks[int(index)]
        at = mark["ms"]
        i = max(0, bisect.bisect_right(starts, at) - 1)

        def matches(n):
            w, h = sizes[n]
            return abs(w * height - h * width) <= 2 * max(width, height)

        if matches(i):
            continue
        nearby = []
        if i and matches(i - 1):
            nearby.append(starts[i] - 1)
        if i + 1 < len(starts) and matches(i + 1):
            nearby.append(starts[i + 1])
        if nearby:
            closest = min(nearby, key=lambda t: abs(at - t))
            if 0 <= closest and abs(at - closest) <= 250:
                mark["press_ms"] = at
                mark["ms"] = closest
    return starts[1:]


def keyframes(video):
    return json.loads(run("ffprobe", "-v", "error", "-select_streams", "v:0", "-skip_frame", "nokey",
                          "-show_entries", "frame=pts_time,width,height", "-of", "json", video))["frames"]


def align_tab(video, info):
    viewports = info.pop("viewports", None)
    if viewports:
        try:
            frames = keyframes(video)
            resizes = align_resize(info["marks"], viewports, frames)
            if resizes:
                info["resizes"] = resizes
                annotations.limit_overlays(info["marks"], resizes)
        except (OSError, subprocess.SubprocessError, ValueError, TypeError, KeyError, IndexError):
            pass  # The original time remains valid if dimensions are unavailable.
    info["marks"].sort(key=lambda m: m["ms"])


def playback_layers(start, end, frame, size, marks, track, times):
    """Generate an overlay independent of the source's variable frame rate."""
    blank = bytes(frame[0] * frame[1] * 4)
    previous = pixels = None
    for i in range(((end - start) * 15 + 999) // 1000):
        ms = start + round(i * 1000 / 15)
        point = annotations.pointer_at(track, ms)
        # A click immediately before a resize can last less than one output
        # frame. Show it on that same picture, never on the next layout.
        following = start + round((i + 1) * 1000 / 15)
        ink = [m for m in marks if annotations.active(m, ms) or (
            "until_ms" in m and ms < m["ms"] < m["until_ms"] <= following
            and select_frame(times, ms) == select_frame(times, m["ms"]))]
        if not ink and not point:
            yield blank
            continue
        if point:
            point = annotations.project(*point, size(ms), frame)
        key = (point, [(id(m), min(ms - m["ms"], annotations.stroke_duration(m))) for m in ink])
        if key != previous:
            pixels = bytearray(blank)
            annotations.draw(pixels, *frame, ink, point, playing_ms=ms)
            previous = key
        yield pixels


def clip(video, path, start, end, marks, *, track=None):
    """Include the picture already on screen at start, even in a long pause."""
    times = frame_times(video)
    first = select_frame(times, start)
    seek = max(0, min(start, first - 1))
    lead, length = (start - seek) / 1000, (end - start) / 1000
    layouts = keyframes(video)
    boundaries = [round(float(f["pts_time"]) * 1000) for f in layouts]

    def size(ms):
        frame = layouts[max(0, bisect.bisect_right(boundaries, ms) - 1)]
        return frame["width"], frame["height"]

    # A single VP8 encoder has a fixed canvas. Preserve the aspect of every
    # subsequent tab size and transform the sidecar coordinates with it.
    w, h = size(first)
    w, h = max(2, w // 2 * 2), max(2, h // 2 * 2)
    picture = (f"setpts='if(lt(PTS*TB,{(first - seek + 2)/1000}),0,max(0,PTS-{lead}/TB))',"
               f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2:eval=frame,"
               f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:eval=frame,setsar=1")
    audio = (f"asetpts=PTS-{lead}/TB,aresample=48000:async=1:first_pts=0,"
             f"apad=whole_dur={length},atrim=duration={length}")
    projected = [dict(annotations.transform(m, size(m["ms"]), (w, h)), clip_ms=m["ms"] - start)
                 for m in marks if start <= m["ms"] < end or (track is not None and annotations.active(m, start))]
    source = ["-ss", str(seek / 1000), "-i", video]
    output = ["-t", str(length), "-map", "0:a:0", "-af", audio, "-c:v", "libvpx", "-deadline", "realtime",
              "-cpu-used", "4", "-b:v", "1500k", "-c:a", "libopus", "-b:a", "48k", path]
    if track is None:
        ffmpeg(*source, "-map", "0:v:0", "-vf", picture, *output)
    else:
        # A still page may supply a single frame for many seconds. Hold that
        # picture while the pointer moves and strokes appear in real time.
        layers = playback_layers(start, end, (w, h), size, projected, track, times)
        blend = (f"[0:v]{picture},tpad=stop_mode=clone:stop_duration={length},"
                 "fps=15:start_time=0:round=up[base];[base][1:v]overlay=shortest=1[view]")
        # Reinitializing the graph on a tab resize resets both the FPS
        # filter and the second input's clock. Evaluate geometry per frame.
        command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-reinit_filter", "0", *source,
                   "-f", "rawvideo", "-pix_fmt", "rgba", "-s", f"{w}x{h}", "-framerate", "15",
                   "-i", "pipe:0", "-filter_complex", blend, "-map", "[view]", *output]
        with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL) as encoder:
            for layer in layers:
                encoder.stdin.write(layer)
            encoder.stdin.close()
            if encoder.wait():
                raise ValueError("Could not encode the annotated clip.")
    frame_times(path)  # Reject a container with no actual pictures.
    return projected


def frame_input(video, ms):
    # A one-millisecond margin covers sub-ms MP4 timestamps. Disable FFmpeg's
    # default conversion to the previous keyframe's size on a resolution change.
    return ("-ss", str(max(0, ms - 1) / 1000), "-i", video, "-noautoscale", "-frames:v", "1")


def still(video, ms):
    return run("ffmpeg", "-nostdin", "-v", "error", *frame_input(video, ms),
               "-c:v", "png", "-compression_level", "1", "-f", "image2pipe", "-")


def screenshot(video, path, ms, mark=None, *, cursor=None):
    """Seek to a real presentation timestamp. Ink is a separate, optional layer."""
    args = frame_input(video, ms)
    if not mark and not cursor:
        ffmpeg(*args, "-q:v", "2", path)
    else:
        frame = run("ffmpeg", "-nostdin", "-v", "error", *args, "-vcodec", "ppm",
                    "-f", "image2pipe", "-")
        header, dims, maxval, rgb = frame.split(b"\n", 3)
        w, h = map(int, dims.split())
        if header != b"P6" or maxval != b"255" or len(rgb) != w*h*3:
            raise ValueError("Invalid picture")
        pixels = bytearray(rgb)
        annotations.draw(pixels, w, h, [mark] if isinstance(mark, dict) else mark or [], cursor)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
                        "-s", f"{w}x{h}", "-i", "pipe:0", "-frames:v", "1", "-q:v", "2", path],
                       input=pixels, stderr=subprocess.DEVNULL, check=True)
    if not path.is_file():
        raise ValueError("Missing video frame")


def link_marks(rows, marks):
    for number, mark in enumerate(marks, 1):
        mark.update(id=number, image=f"mark-{number:03}.jpg")
        ms = mark.get("press_ms", mark["ms"])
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


REPORT_VERSION = 3


def mark_label(mark):
    kind = "Frame" if mark.get("kind") == "frame" else "Drawing" if "strokes" in mark else "Mark"
    return f"{kind} {mark['id']}"


def spread(items, count):
    """Keep both ends of a long sequence and sample evenly in between."""
    if len(items) <= count:
        return items
    if count <= 1:
        return items[:count]
    return [items[round(i * (len(items) - 1) / (count - 1))] for i in range(count)]


def highlights(marks, scenes):
    # Reserve room for screen changes that the speaker didn't mark.
    seen = {m["frame_ms"] for m in marks}
    other = [s for s in scenes if s["frame_ms"] not in seen]
    chosen = spread(marks, 12 - min(4, len(other)))
    items = [(m["ms"], mark_label(m), m["image"]) for m in chosen]
    items.extend((s["frame_ms"], "Scene", s["image"]) for s in spread(other, 12 - len(items)))
    return sorted(items)


def contact_sheet(dest, items):
    """A single timestamped image for a first look. Individual files stay full size."""
    n = len(items)
    if n < 2 or not all((dest / name).is_file() and (dest / name).stat().st_size for _, _, name in items):
        return None
    cols = 2 if n in (2, 4) else 3
    w, h, top = 480, 288, 40
    inputs, filters, boxes = [], [], []
    for i, (ms, label, name) in enumerate(items):
        inputs.extend(("-threads", "1", "-i", dest / name))
        # Only internally generated labels and numbers go into FFmpeg syntax.
        stamp = timestamp(ms).replace(":", r"\:")
        color = "0xffcc48" if label.startswith(("Mark ", "Drawing ", "Frame ", "Selected")) else "0x81daca"
        filters.append(
            f"[{i}:v]scale={w-16}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
            f"pad={w}:{h+top+8}:(ow-iw)/2:{top}+({h}-ih)/2:0x102529,setsar=1,"
            f"drawbox=x=12:y=13:w=4:h=15:color={color}:t=fill,"
            f"drawtext=font=sans:text='{label}':x=24:y=12:fontsize=16:fontcolor={color},"
            f"drawtext=font=monospace:text='{stamp}':x=w-text_w-14:y=12:fontsize=16:fontcolor=white[s{i}]")
        boxes.append(f"{(i % cols) * w}_{(i // cols) * (h + top + 8)}")
    filters.append("".join(f"[s{i}]" for i in range(n)) +
                   f"xstack=inputs={n}:layout={'|'.join(boxes)}:fill=0x102529[sheet]")
    target = dest / "contact.jpg"
    try:
        ffmpeg(*inputs, "-filter_complex_threads", "1", "-filter_complex", ";".join(filters),
               "-map", "[sheet]", "-frames:v", "1", "-q:v", "3", target)
    except subprocess.CalledProcessError:
        target.unlink(missing_ok=True)  # Some FFmpeg builds ship without drawtext.
    if target.is_file():
        return {"image": target.name, "items": [name for _, _, name in items]}


def write_report(dest, rows, marks, overview, engine="small", requested="small", transcript_version=0,
                 *, edit=0, scenes=(), track=(), take=None, sheet=None):
    report = {"format": REPORT_VERSION, "segments": rows, "marks": marks, "overview": overview,
              "engine": engine, "requested_engine": requested, "transcript_version": transcript_version}
    if edit:
        report["edit"] = edit
    if scenes:
        report["scenes"] = scenes
    if track:
        report["pointer"] = track
    if take:
        report["take"] = take
    if sheet:
        report["contact_sheet"] = sheet
    (dest / "timeline.json").write_text(json.dumps(report, indent=2, ensure_ascii=False))
    lines = ["# Walkthrough", ""]
    if take:
        lines += [f"Local recording `{take}`. Inspect speech, marks and nearby frames at any time "
                  f"with `pointtake context {take} --at MM:SS` or `pointtake context {take} --find \"words\"`. "
                  f"For motion and audio use `pointtake clip {take} --from MM:SS --to MM:SS --annotated`.", ""]
    if scenes:
        lines += ["## Visual timeline", ""]
    if sheet:
        lines += [f"[Open the timestamped contact sheet]({sheet['image']})", ""]
    if scenes:
        lines += [" · ".join(f"[{timestamp(s['frame_ms'])}]({s['image']})" for s in scenes), ""]
    lines += ["## Speech", ""]
    if not rows:
        lines += ["No speech detected."]

    for i, row in enumerate(rows, 1):
        links = " ".join(f"[{mark_label(marks[n-1])}]({marks[n-1]['image']})" for n in row["marks"])
        start, end = timestamp(row["start_ms"]), timestamp(row["end_ms"])
        # Keep recognized speech literal even in a Markdown preview.
        speech = html.escape(" ".join(row["text"].split())).replace("[", "&#91;").replace("]", "&#93;")
        lines.append(f"{i}. **{start} – {end}** {speech} {links}".rstrip())
    lines.extend(["", "## Selected frames", "",
                  "Positions are percentages from the left and top. Speech links are approximate.", ""])
    for m in marks:
        ref = f"speech {m['segment']}" if "segment" in m else "no nearby speech"
        location = ("whole frame" if m.get("kind") == "frame" else
                    f"at ({m['x']:.1%}, {m['y']:.1%})")
        lines.append(f"- [{timestamp(m['ms'])} · {mark_label(m)}]({m['image']}) {location} · {ref}")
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


def distinct_scenes(samples, limit):
    """Prefer visually different states over many copies of one static page.

    Compare tiny RGB pictures. A change of roughly one percent of the page
    can matter (a menu or an error), while minor codec noise usually doesn't.
    """
    def difference(a, b):
        return sum(abs(x - y) for x, y in zip(a, b)) / len(a)

    states = []
    for ms, image in samples:
        if not states or difference(states[-1][2], image) >= 1.5:
            states.append([ms, ms, image])
        else:
            states[-1][1] = ms
    if not states:
        return []

    # Greedy farthest-point sampling. Reward a view that remained visible
    # and parts of the take we haven't covered, without dropping short views.
    selected = []
    candidates = [list(state) + [float("inf"), float("inf")] for state in states]
    pick = candidates[0]
    while len(selected) < limit:
        start, end, image = pick[:3]
        selected.append(start + min(250, (end - start) // 2))
        remaining = []
        for item in candidates:
            distance = min(item[3], difference(image, item[2]))
            if distance < 1.5:
                continue
            item[3] = distance
            item[4] = min(item[4], abs(start - item[0]))
            remaining.append(item)
        if not remaining:
            break
        candidates = remaining

        def rank(item):
            begin, end, _, distance, gap = item
            return distance * (1 + min(end - begin, 1000) / 1500) * (1 + min(gap, 5000) / 5000)

        pick = max(candidates, key=rank)
    return sorted(selected)


def scene_times(video, times, limit):
    # Bound thumbnail analysis to about 21 MB, even for long recordings.
    # Only use packet-to-image correspondence if the decoder agrees.
    step = (len(times) + 11999) // 12000
    size = 32 * 18 * 3
    try:
        images = run("ffmpeg", "-nostdin", "-v", "error", "-i", video, "-map", "0:v:0",
                     "-vf", f"select='not(mod(n,{step}))',scale=32:18:flags=area,format=rgb24",
                     "-fps_mode", "passthrough", "-f", "rawvideo", "-")
        if len(images) == len(times[::step]) * size:
            samples = ((ms, images[i*size:(i+1)*size]) for i, ms in enumerate(times[::step]))
            return distinct_scenes(samples, limit)
    except subprocess.CalledProcessError:
        pass  # Older FFmpeg builds may not support -fps_mode.
    count = min(limit, max(2, 1 + times[-1] // 5000))
    return [times[-1] * (i + .5) / count for i in range(count)]


def storyboard(video, times, dest, limit=8):
    """Include changes even if nobody marked them or spoke."""
    if len(times) < 3 or times[-1] < 1000:
        return []
    chosen = sorted({select_frame(times, ms) for ms in scene_times(video, times, limit)})
    scenes = []
    for i, ms in enumerate(chosen, 1):
        name = f"scene-{i:02}.jpg"
        ffmpeg(*frame_input(video, ms), "-vf", "scale='min(720,iw)':-2", "-q:v", "3", dest / name)
        if not (dest / name).is_file():
            raise ValueError("Missing timeline frame")
        scenes.append({"frame_ms": ms, "image": name})
    return scenes


def export(folder, marks, requested):
    marks = annotations.normalized(marks)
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
        track = annotations.read_track(folder)
        for scene in scenes:
            if point := annotations.pointer_at(track, scene["frame_ms"]):
                scene["pointer"] = point
        sheet = contact_sheet(dest, highlights(marks, scenes))
        write_report(dest, rows, marks, overview, speech["engine"], speech["requested_engine"], version,
                     edit=edit_number(folder), scenes=scenes, track=track, take=folder.name, sheet=sheet)
        target = folder / export_name(exported + 1)
        rename_new(dest, target)
        return target
