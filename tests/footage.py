"""End-to-end agent commands on generated local footage. Requires FFmpeg only."""
import array
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from browser_checks import h264_encoder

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
    codec = ("-c:v", h264_encoder() or "mpeg4", "-c:a", "aac") if mp4 else ("-c:v", "libvpx", "-c:a", "libopus")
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
    # The speech starts *after* the dialog disappeared. Before, selected
    # and after all miss it. The nearby visual scan should still find it.
    assert all(f["frame_ms"] != scene["frame_ms"] for f in unmarked["frames"])
    assert [s["frame_ms"] for s in unmarked["scenes"]] == [scene["frame_ms"]], unmarked
    assert "detail" not in unmarked
    refs = query("context", "latest", "--at", "1.40")
    before, during, after = refs["frames"]
    assert before["ms"] == 0 and during["ms"] == 1400 and after["ms"] == 2900
    assert during["frame_ms"] == scene["frame_ms"] and during["pointer"] == [.5, .5]
    assert refs["segments"] == speech["segments"]
    root = Path(refs["directory"])
    assert refs["detail"]["pointer"] and refs["detail"]["mark"] is None
    assert refs["detail"]["rect_px"] == [80, 45, 160, 90]
    crop = ffmpeg("-i", root / refs["detail"]["image"], "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    center = (45 * 160 + 80) * 3
    assert len(crop) == 160 * 90 * 3 and crop[center] > 210 and crop[center+1] < 40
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
    assert moment["detail"] == dict(image="detail.jpg", rect_px=[40, 0, 240, 90],
                                    frame_size=[320, 180], mark=1, pointer=False)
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
    print(name, codec[1], "unmarked dialog, pointer, drawing, speech and clips passed. Audio offsets",
          offset, ink_offset, "ms")


def small_error(home):
    # A 267 ms toast occupies about half a percent of a 16:9 screen.
    # The speaker only mentions it after it has disappeared.
    folder = home / ("e" * 32)
    folder.mkdir(parents=True)
    ffmpeg("-f", "lavfi", "-i", "color=white:s=960x540:r=15:d=5",
           "-f", "lavfi", "-i", "anullsrc=cl=mono:d=5",
           "-vf", "drawbox=x=822:y=488:w=110:h=26:c=0x842c28:t=fill:enable='between(n,20,23)',"
                  "select='eq(n,0)+eq(n,20)+eq(n,24)+eq(n,74)'",
           "-fps_mode", "vfr", "-c:v", "libvpx", "-c:a", "libopus", folder / "take.webm")
    (folder / "info.json").write_text(json.dumps(dict(created=1234, marks=[], surface="monitor")))
    speech = dict(segments=[dict(start_ms=3850, end_ms=4350, marks=[], text="What was that error?")],
                  requested_engine="small", engine="small")
    (folder / "transcript-1.json").write_text(json.dumps(speech))
    return folder


def check_small_error(home):
    small_error(home)

    def context(*args):
        return json.loads(run(sys.executable, SOURCE / "pointtake.py", "context", "latest", *args,
                              env=dict(os.environ, POINTTAKE_HOME=str(home))))

    result = context("--find", "error")
    assert not result["marks"] and "detail" not in result
    scene, = result["scenes"]
    assert 1300 <= scene["frame_ms"] < 1600
    change = scene["change"]
    assert change["compared_ms"] in [f["frame_ms"] for f in result["frames"]]
    assert change["frame_size"] == [960, 540] and change["rect_px"] == [480, 270, 480, 270]
    crop = ffmpeg("-i", Path(result["directory"]) / change["image"],
                  "-f", "rawvideo", "-pix_fmt", "rgb24", "-")
    i = ((500 - 270) * 480 + 880 - 480) * 3
    assert len(crop) == 480 * 270 * 3 and crop[i] > 100 and crop[i + 1] < 65
    # A full overview also calls out the change, without a search or a mark.
    report = context()
    timeline = json.loads(Path(report["timeline"]).read_text())
    brief, = [s for s in timeline["scenes"] if "change" in s]
    assert brief["frame_ms"] == scene["frame_ms"]
    assert brief["change"]["rect_px"] == change["rect_px"]
    name = brief["change"]["image"]
    assert report["brief_change"]["frame_ms"] == brief["frame_ms"]
    assert Path(report["brief_change"]["image"]) == Path(report["timeline"]).parent / name
    inspect = report["brief_change"]["inspect"].split()
    assert context(*inspect[-2:])["at_ms"] == brief["frame_ms"]
    assert name in Path(report["walkthrough"]).read_text()
    if "contact_sheet" in report:
        assert name in timeline["contact_sheet"]["items"]
    assert context() == report
    (Path(report["timeline"]).parent / name).unlink()
    assert context()["timeline"] != report["timeline"]
    print("Unmarked error toast found and cropped in both the moment and the full overview")


if __name__ == "__main__":
    with TemporaryDirectory() as temp:
        check_small_error(Path(temp) / "toast")
        for mp4 in (False, True):
            check(Path(temp) / str(mp4), mp4)
