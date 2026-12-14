"""Isolated UI check. Only a generated canvas and tone reach MediaRecorder."""
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from library import copy_app, open_latest, server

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
  track.getSettings = () => ({displaySurface: window.actual || requested});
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


def check(root, page):
    copy_app(root)
    (root / "ffmpeg").symlink_to(shutil.which("ffmpeg"))
    page.add_init_script(SAMPLE)
    page.set_default_timeout(9000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    with server(root) as url:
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
                               ("monitor", "monitor"), ("window", "monitor")]:
            page.evaluate("v => { window.actual = v }", actual)
            page.click(f'[data-surface="{source}"]')
            page.wait_for_selector("#float:visible")
            assert page.evaluate("requested") == source
            assert page.evaluate("current.surface") == actual
            screen = actual == "monitor"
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
            else:
                mini.wait_for_function("document.querySelector('video').readyState >= 2")
                mini.click("video")
            page.wait_for_function("current.marks.length === 1")
            if source == "window" and not screen:
                mini.close()
                page.wait_for_selector("#float:enabled")
                assert page.evaluate("capture.recorder.state === 'recording'")
                page.click("#stop")
            else:
                mini.click("#stop")
            page.wait_for_selector("#newTake:enabled")
            assert page.evaluate("streams.every(s => !s.active)") and mini.is_closed()
            expect(page.locator("#status")).to_have_text("Replay")
            assert page.is_hidden("#error")
            mark, = page.evaluate("current.marks")
            if screen:
                assert set(mark) == {"ms"}
                expect(page.locator("#export")).to_have_text("Resolve saved times")
            else:
                assert abs(mark["x"] - .5) < .01 and abs(mark["y"] - .5) < .01
            page.click("#newTake")
            page.wait_for_selector("#record:enabled")
        page.reload()
        open_latest(page)
        assert page.evaluate("current.surface === 'monitor' && current.marks.length === 1")
        assert not errors, errors


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp), browser.new_page())
        browser.close()
        print("Source picker, cancellation, floating preview, stop and replay passed")
