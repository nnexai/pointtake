"""Isolated UI check. Only a generated canvas and tone reach MediaRecorder."""
import json
import shutil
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

        for source, actual in [("browser", "browser"), ("window", "window"),
                               ("browser", None), ("monitor", "monitor"), ("window", "monitor")]:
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
            with page.context.expect_page() as popup:
                page.click("#float")
            mini = popup.value
            mini.wait_for_selector("#stop")
            if screen:
                assert not mini.locator("video").count()
                mini.click("#saveTime")
                if source == "monitor":
                    mini.click("#saveTime")
            else:
                wait_for(mini, "document.querySelector('video').readyState >= 2")
                mini.click("video")
            count = 2 if source == "monitor" else 1
            wait_for(page, f"current.marks.length === {count}")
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
                mini.click("#stop")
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
                expect(page.locator("#export")).to_have_text("Export locally")
                assert page.evaluate("current.marks") == [dict(mark, kind="frame")]
                expect(page.locator("#marks button")).to_contain_text("Frame 1")
                take = root / "library" / page.evaluate("current.id")
            else:
                assert abs(mark["x"] - .5) < .01 and abs(mark["y"] - .5) < .01
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")
        # A supplied local transcript lets this check exercise FFmpeg and links
        # without requiring installed speech models.
        row = dict(start_ms=0, end_ms=3000, text="Sample", marks=[])
        (take / "transcript-1.json").write_text(json.dumps(dict(segments=[row], engine="small")))
        page.reload()
        open_latest(page)
        assert page.evaluate("current.surface === 'monitor' && current.marks.length === 1")
        page.click("#export")
        page.wait_for_selector("#openExport:visible")
        report = json.loads((take / "export/timeline.json").read_text())
        frame, = report["marks"]
        assert frame["kind"] == "frame" and frame["ms"] == mark["ms"] and frame["segment"] == 1
        assert (take / "export" / frame["image"]).stat().st_size > 0
        assert not errors, errors


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp).resolve(), browser.new_context().new_page())
        browser.close()
        print("Source picker, cancellation, floating preview, stop and replay passed")
