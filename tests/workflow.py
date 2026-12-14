"""Optional installed-app check. Generate and process only local synthetic data."""

import json
import os
import subprocess as sp
import sys
import tempfile
import time
import wave
from contextlib import contextmanager
from pathlib import Path

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

from library import open_latest


@contextmanager
def server(home):
    p = sp.Popen(
        [str(Path.home() / ".local/bin/pointtake"), "--no-browser"],
        stdout=sp.PIPE,
        env={**os.environ, "POINTTAKE_HOME": str(home)},
        text=True,
    )
    try:
        yield p.stdout.readline().strip()
    finally:
        p.terminate()
        p.wait()


sample = """<!doctype html><title>Walkthrough-Test-4384</title>
<style>body{margin:0}</style><canvas width="1280" height="720"></canvas>
<script>
const ctx=document.querySelector('canvas').getContext('2d')
ctx.fillStyle='#eeeeee'
ctx.fillRect(0,0,1280,720)
ctx.font='bold 34px sans-serif'
ctx.fillStyle='#202020'
ctx.fillText('Example workspace',55,180)
ctx.font='26px sans-serif'
ctx.fillText('Choose an action to continue',55,235)
for (let [i,action] of ['Save','Cancel','Open'].entries()){
 ctx.fillStyle=['#427d61','#863a51','#496592'][i]
 ctx.fillRect(100+400*i,320,280,80)
 ctx.fillStyle='white'
 ctx.fillText(action,200+i*400,370)
}
setInterval(()=>{
 let t=Date.now()
 for(let i=0;i<16;i++){
   ctx.fillStyle=t>>i&1?'white':'black'
   ctx.fillRect(i*60,10,60,55)
 }
 ctx.fillStyle='#eeeeee'
 ctx.fillRect(0,500,1280,120)
 ctx.fillStyle='#789'
 ctx.fillRect((t/10)%1150,540,125,40)
},32)
</script>"""


def speech(root, n):
    audio = np.zeros(48000 * (5 * n + 6), dtype=np.int16)
    cues = []
    for i in range(n):
        word = ["save", "cancel", "open"][i % 3]
        phrase = (
            "This "
            + word
            + " button "
            + ["should be green.", "can be removed.", "needs a better name."][i % 3]
        )
        out = root / "spoken.wav"
        sp.run(["espeak-ng", "-v", "en-us", "-s", "145", "-w", out, phrase], check=True)
        s = np.frombuffer(
            sp.check_output(
                ["ffmpeg", "-v", "error", "-i", out, "-ar", "48000", "-f", "s16le", "-"]
            ),
            dtype="<i2",
        )
        start = 2 + i * 5
        cues.append((start, s, word))
        audio[start * 48000 : start * 48000 + len(s)] = s
    with wave.open(str(root / "microphone.wav"), "wb") as wav:
        wav.setparams((1, 2, 48000, len(audio), "NONE", "NONE"))
        wav.writeframes(audio.tobytes())
    return cues


def code(bits):
    return sum(int(bit) << i for i, bit in enumerate(bits))


def delta(t, v):
    return abs((t - v + 32768) % 65536 - 32768)


def analyse(take, cues, clicks, replay, shown):
    dest = take / "export"
    data = json.loads((dest / "timeline.json").read_text())
    md = (dest / "walkthrough.md").read_text()
    audio = np.frombuffer(
        sp.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                take / "take.webm",
                "-vn",
                "-af",
                "aresample=16000:async=1:first_pts=0",
                "-ar",
                "16000",
                "-ac",
                "1",
                "-f",
                "s16le",
                "-",
            ]
        ),
        dtype="<i2",
    )
    marks = data["marks"]
    assert len(marks) == len(cues) == len(clicks) == len(replay)
    playing = []
    sound = []
    picture = []
    seek = []
    asr = []
    offsets = []
    scores = []
    centers = []
    interval = []
    for i, (start, s, word) in enumerate(cues):
        mark = marks[i]
        # Correlate with the source waveform, independently of recognition.
        ref = s[::3].astype(float)
        chunk = audio[(start - 1) * 16000 : (start + 4) * 16000].astype(float)
        n = len(chunk) + len(ref)
        corr = np.fft.irfft(np.fft.rfft(chunk, n) * np.fft.rfft(ref[::-1], n), n)[
            len(ref) - 1 : len(chunk)
        ]
        peak = np.argmax(corr)
        scores.append(
            float(
                corr[peak]
                / np.sqrt((ref**2).sum() * (chunk[peak : peak + len(ref)] ** 2).sum())
            )
        )
        onset = (start - 1) * 1000 + peak / 16
        sound.append(abs(mark["ms"] - onset))
        playing.append(abs(shown[i] - onset))
        assert "](" + mark["image"] + ")" in md
        image = Image.open(dest / mark["image"]).convert("RGB")
        w, h = image.size
        stamp = code(
            image.getpixel((int((30 + 60 * j) * w / 1280), int(35 * h / 720)))[0] > 127
            for j in range(16)
        )
        picture.append(delta(clicks[i], stamp))
        seek.append(delta(clicks[i], replay[i]))
        offsets.append(delta(stamp, replay[i]))
        centers.append(abs(mark["x"] * 1280 - (240 + i % 3 * 400)))
        assert any(
            r > 190 and g > 145 and b < 100
            for r, g, b in image.crop(
                (
                    int(mark["x"] * w) - 22,
                    int(mark["y"] * h) - 22,
                    int(mark["x"] * w) + 22,
                    int(mark["y"] * h) + 22,
                )
            ).get_flattened_data()
        )
        row = data["segments"][mark["segment"] - 1] if "segment" in mark else None
        asr.append(bool(row and word in row["text"].lower()))
        if row:
            assert mark["id"] in row["marks"]
            interval.append(
                max(row["start_ms"] - mark["ms"], mark["ms"] - row["end_ms"], 0)
            )
    duration = float(
        sp.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "csv=p=0",
                take / "take.webm",
            ]
        )
    )
    print(
        "duration s",
        duration,
        "media MB/min",
        round((take / "take.webm").stat().st_size / 1e6 * 60 / duration, 3),
        "export MB",
        round(sum(p.stat().st_size for p in dest.iterdir()) / 1e6, 3),
        "resolution",
        image.size,
        "n",
        len(marks),
        "segments",
        len(data["segments"]),
        "ASR target in linked row",
        sum(asr),
        "linked",
        len(interval),
    )
    print(
        "max errors ms audio, export, replay, frame mismatch, ASR interval gap",
        *[
            round(max(v, default=-1), 2)
            for v in [sound, picture, seek, offsets, interval]
        ],
        "min corr",
        round(min(scores), 2),
        "position max px",
        round(max(centers), 2),
    )
    print(
        "median errors ms audio, export, replay",
        *[round(float(np.median(v)), 2) for v in [sound, picture, seek]],
    )

    print("max playing overlay vs speech ms", round(max(playing), 2))
    assert min(scores) > 0.35 and max(playing) < 250 and max(sound) < 200
    assert max(picture) < 250 and max(seek) < 250 and max(offsets) < 150
    assert max(centers) < 3 and len(interval) == len(cues)
    assert sum(asr) >= 0.8 * len(cues)


def wait_for(ui, condition):
    limit = time.monotonic() + 10
    while not ui.evaluate(condition):
        assert time.monotonic() < limit
        ui.wait_for_timeout(20)


def run(root, count):
    (root / "sample.html").write_text(sample)
    cues = speech(root, count)
    args = [
        "--auto-select-tab-capture-source-by-title=Walkthrough-Test-4384",
        "--use-fake-device-for-media-stream",
        "--use-file-for-fake-audio-capture=" + str(root / "microphone.wav"),
        "--disable-background-timer-throttling",
        "--disable-renderer-backgrounding",
        "--disable-backgrounding-occluded-windows",
        "--disable-background-networking",
    ]
    home = root / "library"
    os.environ.pop("WAYLAND_DISPLAY", None)
    os.environ.pop("NIRI_SOCKET", None)
    shortcut = os.environ.get("POINTTAKE_TEST_MARK") == "1"
    if shortcut:
        # Never reach the desktop notification service or a live compositor.
        stub = root / "notify-send"
        stub.write_text('#!/bin/sh\necho "$@" >> "$POINTTAKE_HOME/feedback"\n')
        stub.chmod(0o700)
        os.environ["NIRI_SOCKET"] = str(root / "absent.sock")
        os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True, args=args)
        context = browser.new_context(
            viewport={"width": 1280, "height": 720}, permissions=["microphone"]
        )
        page = context.new_page()
        page.goto((root / "sample.html").as_uri())
        ui = context.new_page()
        ui.set_default_timeout(12000)
        with server(home) as url:
            ui.goto(url)
            ui.evaluate("""() => {
              window.streams=[]; window.clicks=[];
              for (let method of ['getDisplayMedia','getUserMedia']){
                const get=navigator.mediaDevices[method].bind(navigator.mediaDevices)
                navigator.mediaDevices[method]=async(...args)=>{
                  let stream=await get(...args)
                  if(method=='getUserMedia')window.originMic=performance.now()
                  streams.push(stream)
                  return stream
                }
              }
              document.querySelector('video').addEventListener('click',()=>clicks.push(Date.now()))
            }""")
            ui.click("#record")
            ui.wait_for_selector("#stop:visible")
            assert ui.evaluate(
                "streams[0].getVideoTracks()[0].getSettings().displaySurface==='browser'"
            )
            measure = """() => {
              let v=document.querySelector('video'),b=v.getBoundingClientRect()
              const w=Math.min(b.width,b.height*v.videoWidth/v.videoHeight)
              return [b.x+(b.width-w)/2,b.y+b.height/2,w]
            }"""
            bounds = ui.evaluate(measure)
            if shortcut:
                page.evaluate("() => { window.hits=0; document.onclick=()=>hits++; }")
                page.bring_to_front()
            for i, (start, *_) in enumerate(cues):
                ui.evaluate(
                    "t=>new Promise(r=>setTimeout(r,t-performance.now()+originMic))",
                    start * 1000,
                )
                if shortcut and i % 2 == 0:
                    page.bring_to_front()
                    ui.evaluate("clicks.push(Date.now())")
                    sp.run([str(Path.home() / ".local/bin/pointtake"), "--mark"],
                           env={**os.environ, "POINTTAKE_HOME": str(home)}, check=True)
                    assert "Time saved" in (home / "feedback").read_text()
                    continue
                if shortcut:
                    ui.bring_to_front()
                ui.mouse.click(
                    bounds[0] + bounds[2] * (240 + 400 * (i % 3)) / 1280, bounds[1]
                )
            ui.evaluate(
                "t=>new Promise(r=>setTimeout(r,t-performance.now()+originMic))",
                count * 5000,
            )
            if shortcut:
                assert page.evaluate("hits") == 0
                ui.bring_to_front()
                # Model a recovered stream that ends before its last shortcut.
                ui.evaluate("ms => api(current.id + '/mark', JSON.stringify({ms}))",
                            count * 5000 + 3000)
            ui.click("#stop")
            ui.wait_for_selector("#newTake:enabled")
            if shortcut:
                ui.wait_for_selector("#export:visible")
                assert ui.inner_text("#export") == "Resolve saved times"
            clicks = ui.evaluate("clicks")
            assert ui.evaluate("streams.every(s=>!s.active)")
            print("record and stop passed", flush=True)
        with server(home) as url:
            ui.goto(url)
            open_latest(ui)
            wait_for(ui, 'document.querySelector("video").readyState>=2')
            if shortcut:
                ui.click("#export")
                ui.get_by_text("Skip this time", exact=True).wait_for()
                ui.keyboard.press("Escape")
                ui.locator("#marks button").last.click()
                ui.get_by_text("Skip this time", exact=True).click()
                wait_for(ui, f"video.controls && current.marks.length === {count}")
                for i in range(0, count, 2):
                    ui.locator("#marks button").nth(i).click()
                    wait_for(ui, 'video.paused && !video.seeking && video.readyState>=2 && !video.controls')
                    assert not ui.locator(".pin").count()
                    bounds = ui.evaluate(measure)
                    ui.mouse.click(bounds[0] + bounds[2] * (240 + 400 * (i % 3)) / 1280, bounds[1])
                    wait_for(ui, 'video.controls && document.querySelector(".pin")')
            ui.wait_for_selector("#export:visible")
            replay = []
            shown = []
            for mark in ui.locator("#marks button").all():
                mark.click()
                ui.wait_for_selector(".pin")
                wait_for(ui, '!document.querySelector("video").seeking')
                replay.append(
                    ui.evaluate("""() => {
                  const video=document.querySelector('video')
                  const c=document.createElement('canvas')
                  c.width=1280;c.height=720
                  const ctx=c.getContext('2d')
                  ctx.drawImage(video,0,0,1280,720)
                  let bits=0
                  for(let j=0;j<16;j++) if(ctx.getImageData(j*60+30,35,1,1).data[0]>127)bits+=1<<j
                  return bits
                }""")
                )
                # Start just before each cue and time the first visible overlay
                # on the media clock during continuous playback at normal speed.
                ui.evaluate("""() => {
                  const video=document.querySelector('video')
                  video.currentTime-=0.45
                }""")
                wait_for(
                    ui,
                    '!document.querySelector("video").seeking && !document.querySelector(".pin")',
                )
                shown.append(
                    ui.evaluate("""async () => {
                  const video=document.querySelector('video')
                  await video.play()
                  const limit=performance.now()+3000
                  while (!document.querySelector('.pin')) {
                    if (performance.now()>limit) throw Error('Replay mark missing')
                    await new Promise(requestAnimationFrame)
                  }
                  video.pause()
                  return video.currentTime*1000
                }""")
                )
            engine = os.environ.get("POINTTAKE_TEST_ENGINE")
            if engine:
                ui.select_option("#engine", engine)
            ui.click("#export")
            ui.wait_for_selector("#transcript:visible, #error:visible", timeout=240000)
            assert not ui.locator("#error").is_visible()
            print("restart, replay and export passed", flush=True)
        browser.close()
    take = next(home.glob("*/take.webm")).parent
    if engine:
        report = json.loads((take / "export/timeline.json").read_text())
        assert report["engine"] == report["requested_engine"] == engine
    analyse(take, cues, clicks, replay, shown)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp), int(sys.argv[1]) if len(sys.argv) > 1 else 12)
