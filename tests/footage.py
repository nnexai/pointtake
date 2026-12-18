"""End-to-end agent commands on generated local footage. Requires FFmpeg only."""
import array
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

SOURCE = Path(__file__).resolve().parents[1]


def run(*args, **kwargs):
    return subprocess.check_output(args, timeout=60, **kwargs)


def ffmpeg(*args):
    return run("ffmpeg", "-nostdin", "-v", "error", *args)


def rgb(path, at=0):
    seek = ["-ss", str(at)] if at else []
    frame = ffmpeg(*seek, "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    assert len(frame) == 320 * 180 * 3

    def pixel(x, y):
        index = (x + y * 320) * 3
        return tuple(frame[index:index+3])

    return pixel


def audio_start(path):
    data = ffmpeg("-i", path, "-vn", "-af", "aresample=16000:async=1:first_pts=0",
                  "-ar", "16000", "-ac", "1", "-f", "s16le", "-")
    return next(i / 16 for i, sample in enumerate(array.array("h", data)) if abs(sample) > 900)


def check(home, mp4):
    def query(*args):
        return json.loads(run(sys.executable, SOURCE / "pointtake.py", *args,
                              env=dict(os.environ, POINTTAKE_HOME=str(home))))

    folder = home / ("1" * 32)
    folder.mkdir(parents=True)
    name = "take.mp4" if mp4 else "take.webm"
    # A red dialog appears briefly during a static blue page. No mark or
    # narration coincides with the transition. A second page follows later.
    codec = ("-c:v", "mpeg4", "-c:a", "aac") if mp4 else ("-c:v", "libvpx", "-c:a", "libopus")
    ffmpeg("-f", "lavfi", "-i", "color=blue:s=320x180:r=10:d=5",
           "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2",
           "-vf", "drawbox=x=30:y=30:w=260:h=120:c=red:t=fill:enable='eq(n,13)',"
                  "drawbox=x=0:y=0:w=320:h=180:c=white:t=fill:enable='gte(n,40)',"
                  "select='eq(n,0)+eq(n,13)+eq(n,16)+eq(n,40)'",
           "-af", "adelay=2200:all=1,apad=whole_dur=5", "-fps_mode", "vfr", *codec, folder / name)
    info = {"created": 1234, "marks": [], "surface": "window"}
    (folder / "info.json").write_text(json.dumps(info))
    (folder / "pointer.jsonl").write_text("[1200,0.5,0.5]\n[1600]\n")
    speech = dict(segments=[dict(start_ms=2200, end_ms=4000, marks=[], text="That dialog flashed by.")],
                  requested_engine="small", engine="small")
    (folder / "transcript-1.json").write_text(json.dumps(speech))
    assert query("list")[0]["marks"] == 0
    assert Path(query("summary", "111")["video"]).name == name
    report = query("context", "latest")
    assert report == query("context", "111") and report["marks"] == 0
    assert report["segments"] == 1 and report["scenes"] == 3, report
    timeline = json.loads(Path(report["timeline"]).read_text())
    scene = timeline["scenes"][1]
    assert 1290 <= scene["frame_ms"] < 1600 and scene["pointer"] == [.5, .5], scene
    if "contact_sheet" in report:  # FFmpeg's drawtext filter is optional.
        sheet = Path(report["contact_sheet"])
        assert sheet.is_file() and sheet.name in Path(report["walkthrough"]).read_text()
        assert len(timeline["contact_sheet"]["items"]) == 3
    assert query("transcript", "latest", "--find", "flashed")["segments"] == speech["segments"]
    unmarked = query("context", "latest", "--find", "DIALOG")
    assert unmarked["at_ms"] == 3100 and unmarked["matches"][0]["text"] == "That dialog flashed by."
    refs = query("context", "latest", "--at", "1.40")
    before, during, after = refs["frames"]
    assert before["ms"] == 0 and during["ms"] == 1400 and after["ms"] == 2900
    assert during["frame_ms"] == scene["frame_ms"] and during["pointer"] == [.5, .5]
    assert refs["segments"] == speech["segments"]
    root = Path(refs["directory"])
    assert rgb(root / before["image"])(160, 90)[2] > 220
    assert rgb(root / during["image"])(160, 90)[1] > 150  # pointer
    clean = query("frame", "latest", "--at", "00:01.400", "--clean")
    r, g, b = rgb(Path(clean["directory"]) / clean["frames"][0]["image"])(160, 90)
    assert r > 210 and g < 40 and b < 40
    still = query("clip", "latest", "--from", "0.25", "--to", "0.5")
    assert rgb(Path(still["directory"]) / still["clip"])(160, 90)[2] > 220
    drawing = dict(ms=2300, x=.25, y=.25, strokes=[[[.25, .25, 0], [.75, .25, 500]]])
    info.update(marks=[drawing], edit=1)
    (folder / "info.json").write_text(json.dumps(info))
    moment = query("context", "latest", "--mark", "1")
    assert moment["at_ms"] == 2300 and moment["marks"][0]["strokes"] == drawing["strokes"]
    r, g, b = rgb(Path(moment["directory"]) / moment["frames"][1]["image"])(160, 45)
    assert r > 180 and g > 120 and b < 110, (r, g, b)
    clip = query("clip", "latest", "--from", "1.4", "--to", "3.5")
    movie = Path(clip["directory"]) / clip["clip"]
    assert clip["marks"][0]["clip_ms"] == 900
    assert rgb(movie)(160, 90)[0] > 210
    offset = abs(audio_start(movie) - (audio_start(folder / name) - 1400))
    assert offset < 30, offset
    ink = query("clip", "latest", "--from", "1.4", "--to", "3.5", "--annotated")
    rendered = Path(ink["directory"]) / ink["clip"]
    assert ink["annotated"] and not clip["annotated"]
    assert rgb(rendered)(160, 90)[1] > 150  # pointer over the red dialog
    assert rgb(rendered, 0.6)(160, 90)[1] < 60  # pointer gone
    assert rgb(rendered, 1)(160, 45)[0] < 80  # line is still growing
    r, g, b = rgb(rendered, 1.5)(160, 45)
    assert r > 165 and g > 120 and b < 120, (r, g, b)
    assert rgb(movie, 0)(160, 90)[1] < 60  # plain clip was not modified
    ink_offset = abs(audio_start(rendered) - (audio_start(folder / name) - 1400))
    assert ink_offset < 30, ink_offset
    print(name, "unmarked dialog, pointer, drawing, speech and clips passed. Audio offsets", offset, ink_offset, "ms")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        for mp4 in (False, True):
            check(Path(temp) / str(mp4), mp4)
