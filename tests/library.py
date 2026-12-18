"""Optional isolated Chrome smoke check. No real capture, viewer or transcription."""
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from browser_checks import copy_app, files, open_latest, server, wait_for


def check(root, page):
    copy_app(root)
    (root / "ffprobe").symlink_to(shutil.which("ffprobe"))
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
            "created": 1700000000000, "marks": [{"ms": 250}, {"ms": 860}]}))
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180",
                        "-t", "1", "-c:v", "libvpx", take / "take.webm"], check=True)
        page.reload()
        open_latest(page)
        # Legacy cues already represent complete frames. Add a new mark at
        # an entirely different moment after trash and restore.
        expect(page.locator("#marks button").first).to_contain_text("Frame")
        expect(page.locator("#export")).to_have_text("Export locally")
        files(page)
        page.click("#remove")
        page.click("#move")
        page.click("#undo")
        expect(page.locator("#marks button").first).to_contain_text("Frame")
        page.wait_for_selector("#thumbnails canvas")
        page.locator("#marks button").first.click()
        wait_for(page, "video.paused && !video.seeking && !video.controls && video.readyState >= 2")
        expect(page.locator("#play")).to_be_visible()
        assert abs(page.evaluate("video.currentTime") - .25) < .002
        page.locator("#scrub").evaluate("el => {el.value=550; el.dispatchEvent(new Event('input'))}")
        wait_for(page, "!video.seeking && Math.abs(video.currentTime-.55)<.002")
        page.click("#addMark")
        page.keyboard.press("Escape")
        expect(page.locator("#ink")).to_be_hidden()
        page.click("#addMark")
        page.click("#ink")
        expect(page.locator("#library option:checked")).to_contain_text("3 marks")
        before, mark, after = json.loads((take / "info.json").read_text())["marks"]
        assert before == {"ms": 250} and after == {"ms": 860}
        assert mark["ms"] == 550 and abs(mark["x"] - .5) < .01 and abs(mark["y"] - .5) < .01
        page.locator("#marks button").nth(1).click()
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
        page.click("#agent")
        expect(page.locator("#handoff")).to_contain_text("Local command copied")
        assert page.evaluate("copiedPath") == "pointtake context " + take.name
        page.locator("#marks button").first.click()
        wait_for(page, "video.paused && !video.seeking && video.currentTime === .25")
        page.click("#copyMoment")
        assert page.evaluate("copiedPath") == "pointtake context " + take.name + " --at 0.250"
        # The decoder can seek a few ms into the frame, never across it.
        page.click("#nextFrame")
        wait_for(page, "!video.seeking && indexAt(frameTimes,video.currentTime*1000)===7")
        page.keyboard.press(",")
        wait_for(page, "!video.seeking && indexAt(frameTimes,video.currentTime*1000)===6")
        page.keyboard.press(".")
        wait_for(page, "!video.seeking && indexAt(frameTimes,video.currentTime*1000)===7")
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
