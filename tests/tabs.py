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


def check_layouts(pw, root):
    """Keep the live target, replay ring and exported picture on the same layout."""
    copy_app(root)
    for tool in ("ffmpeg", "ffprobe"):
        (root / tool).symlink_to(shutil.which(tool))
    ctx = context_with_helper(pw, root, root, ["--auto-select-tab-capture-source-by-title=Changing-Tab-3542"])
    sizes = [(1280, 720), (730, 920), (1700, 530), (2200, 1400), (930, 720)]
    try:
        page = sample_page(ctx, "resize", """<!doctype html><title>Changing-Tab-3542</title>
          <style>body{background:white;margin:0}i{position:absolute;background:blue;top:20%;left:75%;
          width:30px;height:30px;transform:translate(-50%,-50%)}</style><i></i>""")
        ui = ctx.new_page()
        with server(root) as url:
            ui.add_init_script("""window.blue = (image, x, y) => {
                const ctx = document.createElement('canvas').getContext('2d')
                ctx.drawImage(image, x - 1, y - 1, 2, 2, 0, 0, 2, 2)
                const [r, g, b] = ctx.getImageData(1, 1, 1, 1).data
                return b > 175 && r < 80 && g < 80
            }""")
            ui.goto(url)
            ui.click("#record")
            ui.wait_for_selector("#stop")
            page.bring_to_front()
            for i, (w, h) in enumerate(sizes):
                page.set_viewport_size(dict(width=w, height=h))
                # The largest input is scaled down by the capture track.
                wait_for(ui, f"""video.readyState >= 2 &&
                    Math.abs(video.videoWidth / video.videoHeight - {w/h}) < .005 &&
                    blue(video, .75 * video.videoWidth, .2 * video.videoHeight)""")
                activate(ctx, page)
                page.wait_for_selector("[popover] canvas")
                page.mouse.click(w * .75, h * .2)
                wait_for(ui, f"current.marks.length === {i+1}")
            assert page.evaluate("hits") == 0
            ui.click("#stop")
            ui.wait_for_selector("#newTake:enabled")
            take = root / "library" / ui.evaluate("current.id")
            # Keep the test independent of a speech model.
            (take / "transcript-1.json").write_text(json.dumps(dict(
                engine="small", requested_engine="small", segments=[])))
            ui.reload()
            ui.wait_for_selector("#library:enabled")
            ui.select_option("#library", take.name)
            ui.wait_for_selector("#newTake:enabled")
            # A resize can produce intermediate encoded sizes. Compare
            # against every decoded picture, independently of the recorder's
            # fast keyframe scan. Require a real layout change between targets.
            pictures = json.loads(subprocess.check_output([
                "ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                "frame=pts_time,width,height", "-of", "json", take / "take.webm"]))["frames"]
            layouts = []
            for frame in pictures:
                size = (frame["width"], frame["height"])
                if not layouts or layouts[-1][1] != size:
                    layouts.append((round(float(frame["pts_time"]) * 1000), size))
            boundaries = ui.evaluate("current.resizes || []")
            targets = ui.evaluate("current.marks.map(m => m.ms)")
            assert boundaries == [ms for ms, _ in layouts[1:]], (boundaries, layouts)
            assert len(targets) == len(sizes)
            assert all(any(a < ms <= b for ms in boundaries) for a, b in zip(targets, targets[1:])), (
                targets, layouts)
            for i, (w, h) in enumerate(sizes):
                ui.locator("#marks button").nth(i).click()
                wait_for(ui, """!video.seeking && video.readyState >= 2 && document.querySelector('.pin') &&
                  (!still.hidden || decoded === frameTimes[Math.max(0,
                    indexAt(frameTimes, Math.round(video.currentTime * 1000)))])""")
                assert ui.evaluate("""ratio => {
                  const image = still.hidden ? video : still
                  const w = image.videoWidth || image.naturalWidth, h = image.videoHeight || image.naturalHeight
                  const mark = document.querySelector('.pin').getBoundingClientRect()
                  const stage = video.getBoundingClientRect(), box = picture(video)
                  const x = (mark.x + mark.width / 2 - stage.x - box.left) * w / box.w
                  const y = (mark.y + mark.height / 2 - stage.y - box.top) * h / box.h
                  return Math.abs(w/h - ratio) < .005 && blue(image, x, y)
                }""", w / h), (i, w, h, targets, layouts)
            ui.click("#export")
            ui.wait_for_selector("#newTake:enabled", timeout=60000)
            assert ui.is_hidden("#error")
            dest = take / "export"
            marks = json.loads((dest / "timeline.json").read_text())["marks"]
            assert len(marks) == len(sizes)
            for (w, h), mark in zip(sizes, marks):
                image = subprocess.check_output(["ffmpeg", "-v", "error", "-i", dest / mark["image"],
                                                 "-vcodec", "ppm", "-f", "image2pipe", "-"])
                _, dims, _, rgb = image.split(b"\n", 3)
                width, height = map(int, dims.split())
                assert abs(width / height - w / h) < .005
                at = (round(width * mark["x"]) + round(height * mark["y"]) * width) * 3
                red, green, blue = rgb[at:at+3]
                assert blue > 175 and red < 80 and green < 80, (width, height, mark)
    finally:
        ctx.close()


def check(pw, root):
    copy_app(root)
    for tool in ("ffmpeg", "ffprobe"):
        (root / tool).symlink_to(shutil.which(tool))
    ctx = context_with_helper(pw, root, root, ["--auto-select-tab-capture-source-by-title=Sample-Tab-5524"])
    try:
        # Even two tabs with an identical title and geometry must never be
        # linked by a guess. Open the decoy only after the real selection.
        content = """<!doctype html><title>Sample-Tab-5524</title><h1>Sample workspace</h1>
          <script>
            window.hits = 0;
            document.addEventListener('pointerdown', () => hits++, true);
            document.addEventListener('pointerup', () => hits++, true);
            document.onclick = () => hits++;
          </script>"""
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
            page.wait_for_timeout(100)
            # Confirmation must never cover the target or any other part of
            # the recorded picture, including the first frame after a click.
            assert not page.locator("[popover]").count()
            page.mouse.click(240, 360, click_count=2)
            assert page.evaluate("hits") == 0
            page.mouse.move(640, 360)

            def command(name):
                subprocess.run([sys.executable, root / "pointer.py", "--" + name], check=True,
                               env=dict(os.environ, PATH=str(root), POINTTAKE_HOME=str(root / "library")))

            command("mark")
            assert ui.evaluate("current.marks[1].x===.5 && current.marks[1].y===.5")
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            page.keyboard.press("Escape")
            assert not page.locator("[popover]").count()
            # The captured tab can stay "visible" to the page while Chrome
            # shows a different tab in its window. Never arm it from there.
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            activate(ctx, decoy)
            wait_for(ui, "capture.linked && !capture.tabActive")
            assert ui.is_hidden("#drawLive") and "Return to the shared tab" in ui.inner_text("#shieldHint")
            page.wait_for_selector("[popover]", state="detached")
            assert not decoy.locator("[popover]").count()
            page.bring_to_front()
            wait_for(ui, "capture.tabActive")
            assert ui.is_visible("#drawLive") and not page.locator("[popover]").count()
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            started = ui.evaluate("performance.now() - capture.start")
            for x, y, u, v in [(1050, 250, 1040, 360), (1040, 360, 1070, 340), (1040, 360, 1010, 338)]:
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(u, v, steps=6)
                page.mouse.up()
            assert ui.evaluate("current.marks.length") == 2
            decoy.bring_to_front()
            wait_for(ui, "capture.linked && !capture.tabActive")
            wait_for(ui, "current.marks.length===3")
            page.bring_to_front()
            wait_for(ui, "capture.tabActive")
            drawing = ui.evaluate("current.marks[2]")
            assert len(drawing["strokes"]) == 3 and abs(drawing["ms"] - started) < 250
            assert drawing["strokes"][0][0][2] == 0 and drawing["strokes"][-1][-1][2] > 100
            assert page.evaluate("hits") == 0

            # A shortcut received just after a move can refer to an earlier
            # point between two throttled updates. Use the tab's input history.
            page.mouse.move(160, 180)
            pressed = page.evaluate("Date.now()")
            page.wait_for_timeout(6)
            page.mouse.move(740, 410)
            ui.evaluate("at => capture.hover(at)", pressed)
            wait_for(ui, "current.marks.length===4")
            assert ui.evaluate("current.marks[3].x===.125 && current.marks[3].y===.25")

            def line():
                page.wait_for_selector("[popover] canvas")
                page.mouse.move(230, 150)
                page.mouse.down()
                page.mouse.move(360, 150, steps=4)
                page.mouse.up()

            # A reload during debounce saves the stroke. With the existing
            # same-origin grant the new document must prove a fresh handle,
            # without silently arming the next click on the reloaded page.
            command("mark-mode")
            line()
            old = ui.evaluate("capture.screen.getVideoTracks()[0].getCaptureHandle().handle")
            page.reload()
            wait_for(ui, "current.marks.length===5 && capture.tabActive && " +
                     f"capture.screen.getVideoTracks()[0].getCaptureHandle()?.handle !== {json.dumps(old)}")
            assert ui.evaluate("!!capture.screen.getVideoTracks()[0].getCaptureHandle()?.handle")
            assert ui.evaluate("!!current.marks[4].strokes")
            assert not page.locator("[popover]").count()
            command("mark-mode")
            page.wait_for_selector("[popover] canvas")
            page.keyboard.press("Escape")
            # The fixture has permission for both origins. A site change
            # still needs a new, explicit toolbar gesture from the user.
            other = "http://127.0.0.1:12372/another"
            page.route(other, lambda route: route.fulfill(content_type="text/html", body=content))
            page.goto(other)
            wait_for(ui, "!capture.linked")
            page.wait_for_timeout(300)
            assert not ui.evaluate("capture.linked") and not page.locator("[popover]").count()
            activate(ctx, page)
            page.wait_for_selector("[popover] canvas")
            # Using hover + key straight after linking is also a complete mark.
            page.mouse.move(320, 540)
            wait_for(ui, "capture.linked")
            command("mark")
            assert ui.evaluate("current.marks[5].x===.25 && current.marks[5].y===.75")
            assert not page.locator("[popover] canvas").count()
            # A complete final stroke must also survive an immediate stop.
            command("mark-mode")
            line()
            page.wait_for_timeout(80)
            command("stop-recording")
            ui.wait_for_selector("#newTake:enabled")
            assert ui.evaluate("current.marks.length===7 && !!current.marks[6].strokes")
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
        with TemporaryDirectory() as layouts:
            check_layouts(pw, Path(layouts).resolve())
    print("Verified tab identity, hover, click, drawing, stop and projection across five layouts")
