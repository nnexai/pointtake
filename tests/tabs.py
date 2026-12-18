"""Use an isolated Chromium profile, two generated pages and only a fake mic."""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

from browser_checks import copy_app, server, wait_for


def context_with_helper(pw, root, source, args):
    extension = root / "extension"
    shutil.copytree(source / "web/tab-helper", extension)
    # Headless browsers have no toolbar to click. Restrict the fixture's
    # stand-in for an activeTab grant to the generated loopback pages.
    file = extension / "manifest.json"
    manifest = json.loads(file.read_text())
    assert manifest["permissions"] == ["activeTab", "scripting"]
    assert "host_permissions" not in manifest
    manifest["host_permissions"] = ["http://127.0.0.1/*"]
    file.write_text(json.dumps(manifest))
    return pw.chromium.launch_persistent_context(
        root / "profile", channel="chromium", headless=True,
        viewport={"width": 1280, "height": 720}, permissions=["microphone"],
        args=[f"--load-extension={extension}", f"--disable-extensions-except={extension}",
              "--use-fake-device-for-media-stream", "--disable-background-networking",
              "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
              "--disable-backgrounding-occluded-windows", *args])


def sample_page(ctx, name, content):
    page = ctx.new_page()
    address = "http://127.0.0.1:12371/" + name
    page.route(address, lambda route: route.fulfill(content_type="text/html", body=content))
    page.goto(address)
    page.evaluate("() => {window.hits=0; document.onclick=()=>hits++}")
    return page


def activate(ctx, page):
    page.bring_to_front()
    worker = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker")
    worker.evaluate("""async url => {
      const [tab] = await chrome.tabs.query({url});
      if (!tab || !recorder) throw Error('Missing recorder or fixture tab');
      await activate(tab);
    }""", page.url)


def check(pw, root):
    copy_app(root)
    for tool in ("ffmpeg", "ffprobe"):
        (root / tool).symlink_to(shutil.which(tool))
    ctx = context_with_helper(pw, root, root, ["--auto-select-tab-capture-source-by-title=Sample-Tab-5524"])
    try:
        # Even two tabs with an identical title and geometry must never be
        # linked by a guess. Open the decoy only after the real selection.
        content = "<!doctype html><title>Sample-Tab-5524</title><h1>Sample workspace</h1>"
        page = sample_page(ctx, "source", content)
        ui = ctx.new_page()
        errors = []
        for view in (ui, page):
            view.on("pageerror", lambda exc: errors.append(str(exc)))
        with server(root) as url:
            ui.goto(url)
            ui.click("#record")
            ui.wait_for_selector("#stop")
            assert ui.is_hidden("#video")
            decoy = sample_page(ctx, "decoy", content)
            activate(ctx, decoy)
            decoy.wait_for_timeout(350)
            assert not ui.evaluate("capture.linked") and not decoy.locator("[popover]").count()
            activate(ctx, page)
            page.wait_for_selector("[popover]")
            page.mouse.click(240, 360)
            wait_for(ui, "current.marks.length===1")
            assert ui.evaluate("current.marks[0].x===.1875 && current.marks[0].y===.5")
            page.mouse.move(640, 360)
            page.wait_for_timeout(160)

            def command(name):
                subprocess.run([sys.executable, root / "pointer.py", "--" + name], check=True,
                               env=dict(os.environ, PATH=str(root), POINTTAKE_HOME=str(root / "library")))

            command("mark")
            assert ui.evaluate("current.marks[1].x===.5 && current.marks[1].y===.5")
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            page.keyboard.press("Escape")
            assert not page.locator("[popover]").count()
            activate(ctx, decoy)
            assert not decoy.locator("[popover]").count()
            activate(ctx, page)
            page.wait_for_selector("[popover] canvas")
            started = ui.evaluate("performance.now() - capture.start")
            for x, y, u, v in [(1050, 250, 1040, 360), (1040, 360, 1070, 340), (1040, 360, 1010, 338)]:
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(u, v, steps=6)
                page.mouse.up()
            assert ui.evaluate("current.marks.length") == 2
            wait_for(ui, "current.marks.length===3")
            drawing = ui.evaluate("current.marks[2]")
            assert len(drawing["strokes"]) == 3 and abs(drawing["ms"] - started) < 250
            assert drawing["strokes"][0][0][2] == 0 and drawing["strokes"][-1][-1][2] > 100
            assert page.evaluate("hits") == 0
            # Stop before the 650 ms timer. A complete final stroke must survive.
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            page.mouse.move(230, 150)
            page.mouse.down()
            page.mouse.move(360, 150, steps=4)
            page.mouse.up()
            page.wait_for_timeout(80)
            command("stop-recording")
            ui.wait_for_selector("#newTake:enabled")
            assert ui.evaluate("current.marks.length===4 && !!current.marks[3].strokes")
            assert ui.evaluate("current.pointer && current.ready && !capture")
            assert not page.locator("[popover]").count()
            assert page.evaluate("hits") == 0
            ui.locator("#marks button").nth(2).click()
            ui.wait_for_selector(".drawing")
            ui.wait_for_selector("#thumbnails canvas")
            assert not errors, errors
    finally:
        ctx.close()


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        check(pw, Path(temp).resolve())
    print("Verified tab identity, hover, click, drawing, stop and replay")
