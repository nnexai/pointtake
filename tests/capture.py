"""Isolated UI check. Only a generated canvas and tone reach MediaRecorder."""
import json
import shutil
import subprocess
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from browser_checks import copy_app, h264_encoder, open_latest, server, wait_for

# Returning a different surface from the requested preference models the user
# switching categories inside Chrome's picker. Never prompt for real devices.
SAMPLE = """
window.streams = [];
const devices = navigator.mediaDevices;
devices.getDisplayMedia = async options => {
  window.requested = options.video.displaySurface;
  if (options.audio || options.selfBrowserSurface !== 'exclude') throw Error('Bad capture options');
  if (window.cancelPicker) throw new DOMException('Cancelled', 'NotAllowedError');
  const canvas = document.createElement('canvas');
  canvas.width = 640;
  canvas.height = 360;
  const ctx = canvas.getContext('2d');
  const stream = canvas.captureStream(15);
  const track = stream.getVideoTracks()[0];
  let step = 0;
  const draw = () => {
    ctx.fillStyle = '#186588';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = 'white';
    ctx.fillRect(474, 84, 12, 12);
    ctx.fillRect(10 + (step++ % 120), 330, 12, 12);
    if (track.readyState === 'live') setTimeout(draw, 50);
  };
  draw();
  track.getSettings = () => ({displaySurface: window.actual});
  streams.push(stream);
  return stream;
};
devices.getUserMedia = async () => {
  if (window.denyMic) throw new DOMException('Blocked', 'NotAllowedError');
  const audio = new AudioContext();
  const out = audio.createMediaStreamDestination();
  const tone = audio.createOscillator();
  tone.connect(out);
  tone.start();
  await audio.resume();
  const cleanup = setInterval(() => {
    if (out.stream.active) return;
    clearInterval(cleanup);
    tone.stop();
    audio.close();
  }, 100);
  streams.push(out.stream);
  return out.stream;
};
"""


def stop_shortcut(page, root, *, last_click=False):
    # A slow or backgrounded browser may not have encoded a single WebM
    # chunk after one second. Wait for output from the actual recorder.
    page.bring_to_front()
    take = root / "library" / page.evaluate("current.id")
    saved = take / "stream.part"
    deadline = time.monotonic() + 10
    while not saved.exists() or not saved.stat().st_size:
        if time.monotonic() > deadline:
            raise AssertionError("The recorder delivered no saved bytes")
        page.wait_for_timeout(25)
    if last_click:
        page.evaluate("""() => {
          addMark(capture, performance.now() - capture.start, .99, .01);
          $('stop').click();
        }""")
    else:
        page.click("#stop")
    page.wait_for_selector("#newTake:enabled")
    if page.inner_text("#status") == "Interrupted":
        probe = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                                "stream=codec_name,codec_type", saved], capture_output=True, text=True)
        raise AssertionError(f"Interrupted after {saved.stat().st_size} bytes, streams {probe.stdout!r}")
    expect(page.locator("#status")).to_have_text("Replay")
    if last_click:
        page.click("#marks button")
        page.wait_for_selector(".pin b")
        wait_for(page, "video.readyState >= 2 && !video.seeking && video.paused")
        assert page.evaluate("""() => {
          const label = document.querySelector('.pin b').getBoundingClientRect();
          const box = $('overlay').getBoundingClientRect();
          return current.marks[0].ms <= Math.round(video.duration * 1000)
              && label.top >= box.top && label.right <= box.right;
        }""")


def check_desktop_window(context, url):
    # Model a compositor undoing Chrome's first resize during launch.
    page = context.new_page()
    page.add_init_script("""
        const media = window.matchMedia.bind(window);
        window.matchMedia = query => query === '(display-mode: standalone)' ? {matches: true} : media(query);
        window.bounds = [1040, 670];
        Object.defineProperties(window, {
          outerWidth: {get: () => bounds[0]}, outerHeight: {get: () => bounds[1]}
        });
        window.requests = 0;
        window.resizeTo = (w, h) => { if (++requests > 1) window.bounds = [w, h] };
    """)
    page.goto(url)
    wait_for(page, "requests === 2")
    assert page.evaluate("bounds[0] === compact.width && bounds[1] === compact.height")
    page.evaluate("fitWindow(true)")
    assert page.evaluate("bounds[0] === expanded.width && bounds[1] === expanded.height")
    page.evaluate("window.bounds = [780, 660]; fitWindow(false)")
    assert page.evaluate("bounds") == [780, 660]
    page.close()


def check_stale_picker(context, url):
    page = context.new_page()
    state = {"status": "stale", "shortcuts": "niri", "help": "The portal reports no sources."}
    page.route("**/desktop", lambda route: route.fulfill(json=state))
    page.goto(url)
    page.wait_for_selector("#record:enabled")
    expect(page.locator("#repair")).to_be_visible()
    page.click("#repair summary")
    expect(page.locator("#repairHelp")).to_contain_text("no sources")
    page.click("#recheck")
    expect(page.locator("#recheckResult")).to_contain_text("unavailable")
    state.update(status="ready")
    page.click("#recheck")
    expect(page.locator("#repair")).to_be_hidden()
    expect(page.locator("#prepare")).to_contain_text("System capture is ready")
    assert page.evaluate("!capture && !document.getElementById('desktopOption').hidden")
    page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
        writeText: async value => { window.copied = value }
    }})""")
    page.click("#setup summary")
    page.click("#copyBinding")
    assert page.evaluate("window.copied") == 'Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }'
    page.click("#copyDirect")
    assert page.evaluate("window.copied") == "~/.local/bin/pointtake record window --copy --notify"
    page.evaluate("configureCapture({status: 'ready', shortcuts: 'macos'})")
    page.click("#copyBinding")
    assert page.evaluate("window.copied") == "~/.local/bin/pointtake --mark"
    page.set_viewport_size({"width": 320, "height": 640})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.close()


def float_controls(page, errors):
    with page.context.expect_page() as popup:
        page.click("#float")
    mini = popup.value
    mini.on("pageerror", lambda e: errors.append(str(e)))
    mini.wait_for_selector("#stop")
    expect(page.locator("#float")).to_be_disabled()
    return mini


def check_visible_controls(page, mini):
    # A floating window must never contain a copy of the captured content.
    assert not mini.locator("video, img, canvas").count()
    for width in (260, 300, 390):
        mini.set_viewport_size({"width": width, "height": 110})
        assert mini.evaluate("document.body.scrollHeight <= innerHeight && document.body.scrollWidth <= innerWidth")
    page.route("**/theme", lambda route: route.fulfill(json=theme))
    for theme in ("dark", "light"):
        expect(page.locator("html")).to_have_css("color-scheme", theme, timeout=12000)
        expect(mini.locator("html")).to_have_css("color-scheme", theme)
    page.unroute("**/theme")


def check_native_bar(root, page):
    # Exercise actual pipes. The panel only needs the timeline for a frame.
    helper = """
import json, time
options = json.loads(input())
assert options["frame"] == [640, 360] and options["source"] is None
print("ready", flush=True)
time.sleep(.7)
print(json.dumps(dict(output="sample", frame=options["frame"], at=time.time()*1000)), flush=True)
while True:
    packet = json.loads(input())
    assert "jpeg" not in packet
    if "reply" in packet:
        assert packet["reply"] == "t"
        break
print("stop", flush=True)
"""
    with server(root, panel=helper) as url:
        page.goto(url)
        for source in ("window", "browser"):
            page.evaluate("v => { window.actual = v }", source)
            page.click(f'[data-surface="{source}"]')
            expect(page.locator("#shield")).to_be_visible()
            expect(page.locator("#video")).to_be_hidden()
            page.wait_for_selector("#newTake:enabled")
            expect(page.locator("#status")).to_have_text("Replay")
            mark, = page.evaluate("current.marks")
            assert mark["kind"] == "frame" and mark["ms"] >= 600
            assert page.evaluate("streams.length") == (2 if source == "window" else 4)
            assert page.evaluate("streams.every(stream => !stream.active)")
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")


def check_native_movie(root, page):
    # Exercise the native session protocol all the way to Chrome playback.
    # Same container and codecs as the Mac worker, without using any device.
    codec = h264_encoder()
    if not codec:
        print("Skipping H.264 playback check. Install an FFmpeg H.264 encoder.")
        return
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=black:s=320x180:r=15",
                    "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000",
                    "-vf", "drawbox=x=96:y=41:w=8:h=8:color=white:t=fill", "-t", "3",
                    "-c:v", codec, "-c:a", "aac", root / "sample.mp4"], check=True)
    producer = """
import json, shutil, sys, time
from pathlib import Path
assert sys.argv[-1] == "window"
shutil.copy(Path(__file__).with_name('sample.mp4'), 'stream.mp4')
print(json.dumps(dict(started=round(time.time()*1000)-1000, frame=[320,180])), flush=True)
for ms in (0, 900):
    print(json.dumps(dict(ms=ms, size=[800,600], cursor=[200,150], rect=[-800,0,800,600],
                          content=[40,0,240,180,1], level=.65)), flush=True)
sys.stdin.read()
"""
    panel = """
import json, sys
opts = json.loads(input())
assert opts['native']
print('ready', flush=True)
for line in sys.stdin:
    event = json.loads(line)
    if 'arm' in event:
        print(json.dumps(dict(output='mac', frame=opts['frame'], at=opts['started']+500,
                              size=[800,600], x=.25, y=.25)), flush=True)
    if 'flush' in event:
        print('flushed', flush=True)
"""
    with server(root, panel=panel, desktop=producer) as url:
        page.goto(url)
        page.click('[data-surface="window"]')
        page.wait_for_selector("#drawLive:visible")
        assert page.is_hidden("#video") and page.evaluate("capture.native && current.native")
        page.click("#drawLive")
        page.wait_for_selector("#marks button")
        page.click("#stop")
        page.wait_for_selector("#newTake:enabled")
        assert page.is_hidden("#error")
        wait_for(page, "video.readyState >= 2 && frameTimes.length > 10")
        assert page.evaluate("current.video==='take.mp4' && !capture && video.duration>2.9")
        assert page.evaluate("current.marks") == [dict(ms=500, x=.3125, y=.25)]
        page.click("#marks button")
        page.wait_for_selector(".pin")
        page.wait_for_selector("#playhead:visible")
        wait_for(page, "video.paused && !video.seeking && video.readyState>=2")
        assert page.evaluate("""() => {
            const canvas = document.createElement('canvas');
            canvas.width = video.videoWidth; canvas.height = video.videoHeight;
            const c = canvas.getContext('2d');
            c.drawImage(video, 0, 0);
            const m = current.marks[0];
            return c.getImageData(m.x * canvas.width, m.y * canvas.height, 1, 1).data[0] > 210;
        }""")
        page.click("#play")
        wait_for(page, "video.currentTime > .75")
        page.click("#play")
        assert not (root / "library/pointer.sock").exists()
    print("Native H.264/AAC save, projection and replay passed with", codec)


def check(root, page):
    copy_app(root)
    for tool in ("ffmpeg", "ffprobe"):
        (root / tool).symlink_to(shutil.which(tool))
    page.add_init_script(SAMPLE)
    page.set_default_timeout(9000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    with server(root) as url:
        check_desktop_window(page.context, url)
        check_stale_picker(page.context, url)
        page.goto(url)
        for width in (320, 600, 1280):
            page.set_viewport_size({"width": width, "height": 720})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.evaluate("window.cancelPicker = true")
        page.click("#record")
        expect(page.locator("#prepare")).to_contain_text("Nothing shared")
        page.evaluate("window.cancelPicker = false; window.denyMic = true")
        page.click("#record")
        expect(page.locator("#error")).to_contain_text("Microphone")
        assert page.evaluate("streams.length === 1 && !streams[0].active")
        assert not list((root / "library").glob("*/info.json"))
        page.evaluate("window.denyMic = false")

        # A trusted desktop start key asks for screen capture, but Chrome's
        # picker remains authoritative and cancellation starts no recording.
        shortcut = page.context.new_page()
        shortcut.add_init_script(SAMPLE)
        shortcut.add_init_script("""const media = window.matchMedia.bind(window);
          window.matchMedia = query => query === '(display-mode: standalone)' ? {matches: true} : media(query);""")
        shortcut.goto(url)
        expect(shortcut.locator("#record")).to_be_enabled()
        shortcut.evaluate("window.cancelPicker = true")
        keys = page.context.new_cdp_session(shortcut)
        def start_key():
            for kind in ("keyDown", "keyUp"):
                keys.send("Input.dispatchKeyEvent", dict(type=kind, key="F20", code="F20",
                          windowsVirtualKeyCode=131, nativeVirtualKeyCode=90, modifiers=11))
        start_key()
        expect(shortcut.locator("#prepare")).to_contain_text("Nothing shared")
        assert shortcut.evaluate("requested") == "monitor"
        shortcut.evaluate("window.cancelPicker = false; window.actual = 'browser'")
        start_key()
        expect(shortcut.locator("#status")).to_have_text("Recording · Mic")
        assert shortcut.evaluate("current.surface") == "browser"
        # A second recorder window must not prompt again or take the first
        # window's marks. This window was already open before recording began.
        page.click("#record")
        expect(page.locator("#error")).to_contain_text("Another window")
        assert page.evaluate("streams.length === 1 && !capture")
        assert shortcut.evaluate("capture.recorder.state === 'recording'")
        stop_shortcut(shortcut, root, last_click=True)
        # The next trusted shortcut can come from replay. Don't leave
        # the previous recording, stills or file locations on display.
        shortcut.wait_for_selector("#thumbnails canvas")
        shortcut.wait_for_selector("#newTake:enabled")
        shortcut.click("#files summary")
        assert shortcut.is_visible("#location")
        first_take = shortcut.evaluate("current.id")
        start_key()
        expect(shortcut.locator("#status")).to_have_text("Recording · Mic")
        assert shortcut.evaluate("current.id") != first_take
        for stale in ("#review", "#still", "#files", "#model", "#transcript", "#agent", "#handoff"):
            assert shortcut.is_hidden(stale), stale
        assert not shortcut.locator("#thumbnails canvas").count()
        stop_shortcut(shortcut, root)
        shortcut.close()

        for source, actual in [("browser", "browser"), ("window", "window"),
                               ("browser", None), ("monitor", "monitor"), ("window", "monitor")]:
            streams = page.evaluate("streams.length")
            page.evaluate("v => { window.actual = v }", actual)
            page.click(f'[data-surface="{source}"]')
            page.wait_for_selector("#float:visible")
            assert page.evaluate("requested") == source
            assert page.evaluate("current.surface") == actual
            assert page.is_visible("#shield") and page.is_hidden("#video")
            mini = float_controls(page, errors)
            if source == "monitor":
                check_visible_controls(page, mini)
            assert not mini.locator("video, img, canvas").count()
            mini.click("#saveTime")
            wait_for(page, "current.marks.length === 1 && performance.now() - capture.start >= 650")
            assert page.evaluate("streams.length") == streams + 2
            if source == actual == "window":
                mini.close()
                page.wait_for_selector("#float:enabled")
                assert page.evaluate("capture.recorder.state === 'recording'")
                page.click("#stop")
            elif source != actual:
                # The browser's own Stop sharing button ends the selected track.
                page.evaluate("""() => {
                  const track = streams.at(-2).getVideoTracks()[0];
                  track.stop();
                  track.dispatchEvent(new Event('ended'));
                }""")
            else:
                # Stop closes its own PiP window synchronously. Check that the
                # button can be clicked, then dispatch from the surviving page
                # so the browser can't close Playwright's target mid-command.
                mini.locator("#stop").click(trial=True)
                page.evaluate("capture.mini.document.getElementById('stop').click()")
            page.wait_for_selector("#newTake:enabled")
            assert page.evaluate("streams.every(s => !s.active)") and mini.is_closed()
            expect(page.locator("#status")).to_have_text("Replay")
            assert page.is_hidden("#error")
            mark = page.evaluate("current.marks[0]")
            assert mark["kind"] == "frame"
            expect(page.locator("#export")).to_have_text("Export locally")
            expect(page.locator("#marks button").first).to_contain_text("Frame 1")
            take = root / "library" / page.evaluate("current.id")
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")
        # A supplied local transcript lets this check exercise FFmpeg and links
        # without requiring installed speech models.
        last = json.loads((take / "info.json").read_text())["marks"][-1]
        row = dict(start_ms=0, end_ms=last["ms"] + 1000, text="Sample", marks=[])
        (take / "transcript-1.json").write_text(json.dumps(dict(segments=[row], engine="small")))
        page.reload()
        open_latest(page)
        assert page.evaluate("current.surface === 'monitor' && current.marks.length === 1")
        page.wait_for_selector("#thumbnails canvas")
        page.evaluate("jump(500)")
        wait_for(page, "video.paused && !video.seeking && video.readyState >= 2")
        # Click the white target in replay with both vertical and horizontal bars.
        for index, width in enumerate((520, 1320), 2):
            page.set_viewport_size({"width": width, "height": 790})
            page.click("#addMark")
            page.wait_for_selector("#ink:visible")
            coords = page.evaluate("""() => {
              const {w,h,left,top}=picture(video);
              return {x:left+w*.75,y:top+h*.25};
            }""")
            page.locator("#ink").click(position={"x": 4, "y": 4})
            expect(page.locator("#ink")).to_be_visible()
            page.locator("#ink").click(position=coords)
            wait_for(page, f"current.marks.length === {index} && !busy")
            added = page.evaluate("current.marks.filter(m=>m.x !== undefined).at(-1)")
            assert abs(added["x"] - .75) < .01 and abs(added["y"] - .25) < .01
        marks = page.evaluate("current.marks")
        frame_index = next(i for i, m in enumerate(marks) if "x" not in m)
        point_index = next(i for i, m in enumerate(marks) if "x" in m)
        page.locator("#marks button").nth(point_index).click()
        pin = page.locator("#overlay .pin").first
        expect(pin).to_have_text(str(point_index + 1))
        # A paused decoder can need a seek just inside the selected frame.
        delay = page.evaluate("video.currentTime") * 1000 - marks[point_index]["ms"]
        assert -1 <= delay <= 5.01
        assert page.evaluate("""ms => indexAt(frameTimes, ms) ===
            indexAt(frameTimes, Math.round(video.currentTime * 1000))""", marks[point_index]["ms"])
        bounds = page.locator("#video").bounding_box()
        scale = min(bounds["width"] / 640, bounds["height"] / 360)
        ring = pin.bounding_box()
        for axis, size, offset in [("x", "width", 160), ("y", "height", -90)]:
            target = bounds[axis] + bounds[size] / 2 + offset * scale
            assert abs(ring[axis] + ring[size] / 2 - target) < 4
        page.click("#export")
        page.wait_for_selector("#openExport:visible")
        report = json.loads((take / "export/timeline.json").read_text())
        frame = report["marks"][frame_index]
        points = [pt for pt in report["marks"] if "x" in pt]
        assert frame["kind"] == "frame" and frame["ms"] == mark["ms"] and frame["segment"] == 1
        assert (take / "export" / frame["image"]).stat().st_size > 0
        assert len(points) == 2
        for saved, point in zip((m for m in marks if "x" in m), points):
            assert all(point[k] == saved[k] for k in ("ms", "x", "y")) and point["segment"] == 1
            # The export's yellow outline should surround the white square.
            image = take / "export" / point["image"]
            rgb = subprocess.check_output(["ffmpeg", "-v", "error", "-i", image,
                                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            center = 3 * (90 * 640 + 480)
            assert min(rgb[center:center + 3]) > 220
            assert any(r > 200 and g > 150 and b < 100
                       for r, g, b in (rgb[i:i + 3] for i in range(center - 75, center - 36, 3)))
    check_native_bar(root, page)
    check_native_movie(root, page)
    assert not errors, errors


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp).resolve(), browser.new_context().new_page())
        browser.close()
        print("Source picker, cancellation, floating marks, stop, replay and export passed")
