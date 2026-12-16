"""Isolated UI check. Only a generated canvas and tone reach MediaRecorder."""
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from browser_checks import copy_app, open_latest, server, wait_for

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
  const draw = () => {
    ctx.fillStyle = '#186588';
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.fillStyle = 'white';
    ctx.fillRect(474, 84, 12, 12);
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
  tone.stop(audio.currentTime + 1);
  tone.onended = () => audio.close();
  streams.push(out.stream);
  return out.stream;
};
"""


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


def float_controls(page, errors):
    with page.context.expect_page() as popup:
        page.click("#float")
    mini = popup.value
    mini.on("pageerror", lambda e: errors.append(str(e)))
    mini.wait_for_selector("#stop")
    expect(page.locator("#float")).to_be_disabled()
    return mini


def check_screen_marks(page, mini, errors):
    expect(page.locator("#hint")).to_contain_text("another display")
    expect(mini.locator(".previewHelp")).to_contain_text("repeating image")
    for width in (260, 300, 390):
        mini.set_viewport_size({"width": width, "height": 110})
        assert mini.evaluate("document.body.scrollHeight <= innerHeight && document.body.scrollWidth <= innerWidth")
    mini.click("#togglePreview")
    wait_for(mini, "document.querySelector('video').readyState >= 2")
    assert page.is_visible("#shield")
    assert page.evaluate("capture.mini.document.querySelector('video').srcObject === capture.screen")
    mini.close()
    page.wait_for_selector("#float:enabled")
    assert page.evaluate("capture.recorder.state === 'recording'")
    mini = float_controls(page, errors)
    expect(mini.locator("video")).to_be_hidden()
    expect(mini.locator(".bar")).to_contain_text("1 mark")
    # Drive the actual theme poll. An inline override races the next poll
    # and can disappear before the floating window has seen it.
    theme = "dark"
    page.route("**/theme", lambda route: route.fulfill(json=theme))
    for theme in ("dark", "light"):
        expect(page.locator("html")).to_have_css("color-scheme", theme, timeout=12000)
        expect(mini.locator("html")).to_have_css("color-scheme", theme)
    page.unroute("**/theme")

    # Click the white target (480, 90) with bars above/below, then left/right.
    for width, height in [(320, 400), (560, 230)]:
        mini.get_by_role("button", name="Show preview").click()
        mini.set_viewport_size({"width": width, "height": height})
        video = mini.locator("video")
        wait_for(mini, "document.querySelector('video').readyState >= 2")
        box = video.bounding_box()
        w, h = box["width"], box["height"]
        if width == 320:
            assert h > w * 9 / 16 + 20
            x, y = w * .75, h / 2 - w * 9 / 64
        else:
            assert w > h * 16 / 9 + 20
            x, y = w / 2 + h * 4 / 9, h * .25
        before = page.evaluate("current.marks.length")
        video.click(position={"x": 4, "y": 4})
        assert page.evaluate("current.marks.length") == before
        video.click(position={"x": x, "y": y})
        expect(mini.locator(".pin").last).to_have_text(str(before + 1))
        mark = page.evaluate("current.marks.at(-1)")
        assert abs(mark["x"] - .75) < .01 and abs(mark["y"] - .25) < .01, mark
        mini.get_by_role("button", name="Hide preview").click()
        expect(video).to_be_hidden()
        assert page.evaluate("capture.screen.active && capture.mic.active")
    return mini


def check_native_preview(root, page):
    # Ask for two frames over real pipes. Hide Chrome's preview, verify the
    # pixels came from the selected source and mark the sample's white square.
    helper = """
import base64, json, subprocess, time
from pathlib import Path

def receive(key):
    while True:
        packet = json.loads(input())
        if key in packet:
            return packet

options = receive("frame")
assert options["frame"] == [640, 360] and options["live"]
print("ready", flush=True)
deadline = time.monotonic() + 15
while not Path(__file__).with_name("preview-hidden").exists():
    if time.monotonic() > deadline:
        raise TimeoutError("Preview was never hidden")
    time.sleep(.02)
for serial in (1, 2):
    print(json.dumps({"preview": serial}), flush=True)
    frame = receive("preview")
    assert frame["preview"] == serial
    rgb = subprocess.check_output(["ffmpeg", "-v", "error", "-i", "pipe:0",
                                   "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                                  input=base64.b64decode(frame["jpeg"], validate=True))
    center = (90 * 640 + 480) * 3
    assert len(rgb) == 640 * 360 * 3 and min(rgb[center:center + 3]) > 220 and rgb[0] < 60
print(json.dumps(dict(output="sample", frame=options["frame"], at=time.time()*1000,
                      x=.75, y=.25)), flush=True)
assert receive("reply")["reply"] == "p"
print("stop", flush=True)
"""
    with server(root, panel=helper) as url:
        page.goto(url)
        for source in ("window", "browser"):
            page.evaluate("v => { window.actual = v }", source)
            page.click(f'[data-surface="{source}"]')
            expect(page.locator("#hint")).to_contain_text("Choose Mark")
            page.click("#togglePreview")
            expect(page.locator("#shield")).to_be_visible()
            (root / "preview-hidden").touch()
            page.wait_for_selector("#newTake:enabled")
            (root / "preview-hidden").unlink()
            expect(page.locator("#status")).to_have_text("Replay")
            mark, = page.evaluate("current.marks")
            assert (mark["x"], mark["y"]) == (.75, .25)
            assert page.evaluate("streams.length") == (2 if source == "window" else 4)
            assert page.evaluate("streams.every(stream => !stream.active)")
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")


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
        wait_for(shortcut, "performance.now() - capture.start >= 1200")
        shortcut.click("#stop")
        expect(shortcut.locator("#status")).to_have_text("Replay")
        shortcut.close()

        for source, actual in [("browser", "browser"), ("window", "window"),
                               ("browser", None), ("monitor", "monitor"), ("window", "monitor")]:
            streams = page.evaluate("streams.length")
            page.evaluate("v => { window.actual = v }", actual)
            page.click(f'[data-surface="{source}"]')
            page.wait_for_selector("#float:visible")
            assert page.evaluate("requested") == source
            assert page.evaluate("current.surface") == actual
            # With no surface metadata even a preferred tab could be a display.
            screen = actual in ("monitor", None)
            assert page.is_visible("#shield") == screen
            assert page.is_visible("#video") != screen
            page.click("#togglePreview")
            assert page.is_visible("#video") == screen
            page.click("#togglePreview")
            mini = float_controls(page, errors)
            count = 1
            if screen:
                expect(mini.locator("video")).to_be_hidden()
                expect(mini.locator("#togglePreview")).to_have_text("Show preview")
                mini.click("#saveTime")
                if source == "monitor":
                    mini.click("#saveTime")
                    count = 2
                elif source == "window":
                    mini = check_screen_marks(page, mini, errors)
                    count = 3
            else:
                wait_for(mini, "document.querySelector('video').readyState >= 2")
                mini.click("video")
            wait_for(page, f"current.marks.length === {count}")
            assert page.evaluate("streams.length") == streams + 2
            if source == "window" and not screen:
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
            if screen:
                assert set(mark) == {"ms"}
                expect(page.locator("#export")).to_have_text("Resolve saved times")
                page.click("#export")
                page.click("#whole")
                if count == 2:
                    expect(page.locator("#hint")).to_contain_text("place mark 2")
                    page.click("#skip")
                    count -= 1
                expect(page.locator("#export")).to_have_text("Export locally")
                assert page.evaluate("current.marks[0]") == dict(mark, kind="frame")
                assert page.evaluate("current.marks.length") == count
                expect(page.locator("#marks button").first).to_contain_text("Frame 1")
                take = root / "library" / page.evaluate("current.id")
            else:
                assert abs(mark["x"] - .5) < .01 and abs(mark["y"] - .5) < .01
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")
        # A supplied local transcript lets this check exercise FFmpeg and links
        # without requiring installed speech models.
        last = json.loads((take / "info.json").read_text())["marks"][-1]
        row = dict(start_ms=0, end_ms=last["ms"] + 1000, text="Sample", marks=[])
        (take / "transcript-1.json").write_text(json.dumps(dict(segments=[row], engine="small")))
        page.reload()
        open_latest(page)
        assert page.evaluate("current.surface === 'monitor' && current.marks.length === 3")
        marks = page.evaluate("current.marks")
        page.locator("#marks button").nth(1).click()
        pin = page.locator("#overlay .pin").first
        expect(pin).to_have_text("2")
        assert abs(page.evaluate("video.currentTime") * 1000 - marks[1]["ms"]) < 2
        bounds = page.locator("#video").bounding_box()
        scale = min(bounds["width"] / 640, bounds["height"] / 360)
        ring = pin.bounding_box()
        for axis, size, offset in [("x", "width", 160), ("y", "height", -90)]:
            target = bounds[axis] + bounds[size] / 2 + offset * scale
            assert abs(ring[axis] + ring[size] / 2 - target) < 4
        page.click("#export")
        page.wait_for_selector("#openExport:visible")
        report = json.loads((take / "export/timeline.json").read_text())
        frame, *points = report["marks"]
        assert frame["kind"] == "frame" and frame["ms"] == mark["ms"] and frame["segment"] == 1
        assert (take / "export" / frame["image"]).stat().st_size > 0
        assert len(points) == 2
        for saved, point in zip(marks[1:], points):
            assert all(point[k] == saved[k] for k in ("ms", "x", "y")) and point["segment"] == 1
            # The export's yellow outline should surround the white square.
            image = take / "export" / point["image"]
            rgb = subprocess.check_output(["ffmpeg", "-v", "error", "-i", image,
                                           "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
            center = 3 * (90 * 640 + 480)
            assert min(rgb[center:center + 3]) > 220
            assert any(r > 200 and g > 150 and b < 100
                       for r, g, b in (rgb[i:i + 3] for i in range(center - 75, center - 36, 3)))
    check_native_preview(root, page)
    assert not errors, errors


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp).resolve(), browser.new_context().new_page())
        browser.close()
        print("Source picker, cancellation, floating marks, stop, replay and export passed")
