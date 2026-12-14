"""Optional isolated Chrome smoke check. No real capture, viewer or transcription."""
import json
import os
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


@contextmanager
def server(root):
    env = dict(os.environ, POINTTAKE_HOME=str(root / "library"),
               PATH=str(root))
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("NIRI_SOCKET", None)
    with subprocess.Popen([sys.executable, root / "pointtake.py", "--no-browser"],
                          env=env, stdout=subprocess.PIPE, text=True) as process:
        try:
            yield process.stdout.readline().strip()
        finally:
            process.terminate()


def copy_app(root):
    source = Path(__file__).resolve().parents[1]
    for name in ("pointtake.py", "pointer.py", "media.py", "workspace.py", "controls.py"):
        shutil.copy(source / name, root)
    shutil.copytree(source / "web", root / "web")


def open_latest(page):
    # Opening Pointtake never exposes a recording until the user chooses one.
    page.wait_for_selector("#library:enabled")
    assert page.is_visible("#welcome") and page.is_hidden("#video")
    page.select_option("#library", index=1)
    page.wait_for_selector("#newTake:enabled")


def files(page):
    if not page.locator("#files").evaluate("el => el.open"):
        page.click("#files summary")


def check(root, page):
    copy_app(root)
    opener = root / ("open" if sys.platform == "darwin" else "xdg-open")
    opener.write_text('#!/bin/sh\necho "${1##*/}" >> "$POINTTAKE_HOME/opened"\n')
    opener.chmod(0o700)
    home = root / "library"
    page.set_default_timeout(9000)
    with server(root) as url:
        page.goto(url)
        page.wait_for_selector("#record:enabled")
        assert page.is_visible("#welcome") and page.is_disabled("#library")
        page.click("#trash")
        page.wait_for_selector("#binStatus:text('Trash is empty.')")
        page.click("#closeBin")
        take = home / ("1" * 32)
        take.mkdir()
        (take / "info.json").write_text(json.dumps({
            "created": 1700000000000, "marks": [{"ms": 250}, {"ms": 1300}]}))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180",
                        "-t", "1", "-c:v", "libvpx", take / "take.webm"], check=True)
        page.reload()
        open_latest(page)
        # A saved time must remain placeable after a library move.
        expect(page.locator("#marks button").first).to_contain_text("Place")
        expect(page.locator("#export")).to_have_text("Resolve saved times")
        files(page)
        page.click("#remove")
        page.click("#move")
        page.click("#undo")
        expect(page.locator("#marks button").first).to_contain_text("Place")
        page.wait_for_function("document.querySelector('video').readyState >= 2")
        page.locator("#marks button").last.click()
        page.get_by_text("Skip this time", exact=True).click()
        expect(page.locator("#library option:checked")).to_contain_text("1 mark ·")
        page.click("#export")
        page.wait_for_function("""() => {
          const v = document.querySelector('video')
          return v.paused && !v.seeking && !v.controls && v.readyState >= 2
        }""")
        page.click("#video")
        expect(page.locator("#export")).to_have_text("Export locally")
        mark, = json.loads((take / "info.json").read_text())["marks"]
        assert mark["ms"] == 250 and abs(mark["x"] - .5) < .01 and abs(mark["y"] - .5) < .01
        page.click("#marks button")
        page.wait_for_selector(".pin")
        files(page)
        page.click("#original")
        page.wait_for_selector("#newTake:enabled")
        (take / "export").mkdir()
        (take / "export/timeline.json").write_text('{"segments":[]}')
        page.wait_for_selector("#newTake:enabled")
        page.reload()
        open_latest(page)
        page.wait_for_selector("#transcript:visible")
        files(page)
        page.click("#original")
        page.click("#openExport")
        page.click("#folder")
        page.wait_for_selector("#newTake:enabled")
        assert (home / "opened").read_text().splitlines() == [
            "take.webm", "take.webm", "export", take.name]
        assert page.text_content("#location") == str(take / "take.webm")
        # Never touch the machine's clipboard in a smoke test.
        page.evaluate("""Object.defineProperty(navigator, 'clipboard', {value: {
          writeText: async value => { window.copiedPath = value }
        }})""")
        page.click("#copyPath")
        expect(page.locator("#copyPath")).to_have_text("Copied")
        assert page.evaluate("window.copiedPath") == str(take / "take.webm")
        files(page)
        page.click("#remove")
        page.click("#cancel")
        assert take.exists()
        files(page)
        page.click("#remove")
        page.click("#move")
        page.wait_for_selector("#welcome:visible")
        assert page.is_hidden("#files") and page.is_hidden("#transcript")
        page.click("#undo")
        page.wait_for_selector("#transcript:visible")
        files(page)
        page.click("#remove")
        page.click("#move")
        page.wait_for_selector("#welcome:visible")

    with server(root) as url:
        page.goto(url)
        page.click("#trash")
        page.click("#restore")
        page.wait_for_selector("#transcript:visible")
        assert take.exists()
        opener.write_text("#!/bin/sh\nexit 1\n")
        files(page)
        page.click("#original")
        page.wait_for_selector("#error:visible")
        assert "take.webm" in page.text_content("#error")
        # A separate client owns the take until it stops or the server exits.
        other = page.context.new_page()
        other.goto(url)
        other.wait_for_selector("#record:enabled")
        other.evaluate("api('new', 'record').then(t => { window.pendingTake = t; })")
        page.reload()
        open_latest(page)
        page.wait_for_selector("#unfinished:visible")
        assert page.is_hidden("#remove") and page.is_hidden("#recover")
        assert page.evaluate("api(current.id + '/trash', '').catch(e => e.status)") == 409
        other.evaluate("api(pendingTake.id + '/release', pendingTake.owner)")
        other.close()
        page.reload()
        open_latest(page)
        page.wait_for_selector("#recover:visible")
        files(page)
        page.click("#remove")
        page.click("#move")
        open_latest(page)
        page.wait_for_selector("#transcript:visible")
        interrupted = home / ("2" * 32)
        interrupted.mkdir()
        (interrupted / "info.json").write_text('{"created": 1700000000001, "marks":[]}')
        page.reload()
        open_latest(page)
        page.wait_for_selector("#recover:visible")
        assert page.is_hidden("#original")
        page.select_option("#library", take.name)
        page.wait_for_selector("#transcript:visible")
        for width in (320, 768, 1024, 1440):
            page.set_viewport_size({"width": width, "height": 720})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        # Simulate both portal overrides and live browser changes without a portal.
        theme = "dark"
        page.route("**/theme", lambda route: route.fulfill(json=theme) if theme else
                   route.fulfill(body="null", content_type="application/json"))
        page.emulate_media(color_scheme="light")
        page.reload()
        body = expect(page.locator("body"))
        dark, light = "rgb(16, 24, 24)", "rgb(245, 247, 246)"
        body.to_have_css("background-color", dark, timeout=9000)
        theme = "light"
        body.to_have_css("background-color", light, timeout=9000)
        theme = None
        expect(page.locator("html")).to_have_css("color-scheme", "light dark", timeout=9000)
        page.emulate_media(color_scheme="dark")
        body.to_have_css("background-color", dark, timeout=9000)
        page.emulate_media(color_scheme="light")
        body.to_have_css("background-color", light, timeout=9000)


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp).resolve(), browser.new_context(color_scheme=None).new_page())
        browser.close()
        print("Library, restart, file actions and theme switching passed")
