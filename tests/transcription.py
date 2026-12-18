"""Offline replay check with installed models, temporary app and generated media."""
import json
import os
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright

from browser_checks import copy_app, files, open_latest, server, wait_for


def check(root, page):
    installed = Path.home() / ".local/opt/pointtake"
    copy_app(root)
    for name in ("ffmpeg", "ffprobe"):
        (root / name).symlink_to(shutil.which(name))
    for name in ("whisper-cli", "ggml-small.bin", "ggml-large-v3-turbo-q5_0.bin", "ggml-silero-v6.2.0.bin"):
        (root / name).symlink_to(installed / name)
    os.environ["POINTTAKE_PARAKEET"] = str(installed.parent / "pointtake-parakeet")
    take = root / "library" / ("a" * 32)
    take.mkdir(parents=True)
    info = take / "info.json"
    info.write_text('{"created": 1000, "marks": [{"ms": 1000}]}')
    wav = root / "sample.wav"
    subprocess.run(["espeak-ng", "-s", "130", "-w", wav,
                    "Choose the first option. Now press the green button to save the example."],
                   check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180",
                    "-i", wav, "-shortest", "-c:v", "libvpx", "-c:a", "libopus",
                    take / "take.webm"], check=True)
    page.set_default_timeout(120000)

    def perform(action, model):
        page.select_option("#engine", model)
        page.click("#" + action)
        page.wait_for_selector("#transcribe:enabled")
        assert page.is_hidden("#error")

    def snapshot(folder):
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    with server(root) as url:
        page.goto(url)
        open_latest(page)
        expect(page.locator("#transcribe")).to_have_text("Transcribe")
        perform("transcribe", "small")
        expect(page.locator("#saved")).to_contain_text("Whisper small")
        assert page.locator("#speech button").count() and not (take / "export").exists()
        page.click("#marks button")
        expect(page.locator("#marks button")).to_contain_text("Frame")
        expect(page.locator("#export")).to_have_text("Export locally")
        perform("export", "parakeet")
        first = snapshot(take / "export")
        assert json.loads(first["timeline.json"])["engine"] == "small"
        assert "mark-001.jpg" in first and "scene-01.jpg" in first
        # Simulate the old format where only the export stores speech.
        (take / "transcript-1.json").rename(root / "original.json")

    with server(root) as url:
        page.goto(url)
        open_latest(page)
        page.wait_for_selector("#speech button")
        expect(page.locator("#transcribe")).to_have_text("Retranscribe")
        page.evaluate(r"""Object.defineProperty(navigator, 'clipboard', {value: {
          writeText: async value => { window.hasTimestamp = /^\d+:\d+/.test(value) }
        }})""")
        page.click("#viewText")
        page.click("#copyText")
        assert page.evaluate("window.hasTimestamp")
        page.fill("#search", "not-a-word-in-the-sample")
        expect(page.locator("#matches")).to_have_text("0 matches")
        expect(page.locator("#speech button:visible")).to_have_count(0)
        words = page.evaluate("saved.speech.segments[0].text.toUpperCase()")
        page.fill("#search", words)
        page.press("#search", "Enter")
        wait_for(page, """video.paused && !video.seeking &&
          Math.abs(video.currentTime * 1000 - saved.speech.segments[0].start_ms) < 10""")
        expect(page.locator("#speech button").first).to_have_class("active")
        page.fill("#search", "")
        for width, theme in [(320, "dark"), (1280, "light")]:
            page.emulate_media(color_scheme=theme)
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        other = page.context.new_page()
        other.goto(url)
        open_latest(other)
        other.wait_for_selector("#transcribe:enabled")
        perform("transcribe", "parakeet")
        expect(page.locator("#saved")).to_contain_text("Parakeet v3")
        expect(page.locator("#hint")).to_contain_text("New changes")
        other.click("#transcribe")
        expect(other.locator("#error")).to_contain_text("Another window saved changes")
        expect(other.locator("#saved")).to_contain_text("Parakeet v3")
        page.select_option("#engine", "turbo")
        expect(page.locator("#hint")).to_contain_text("Retranscribe to use Whisper Turbo")
        page.click("#transcribe")
        page.wait_for_selector("#transcribe:disabled")
        wait_for(page, "document.querySelector('#status').textContent.includes('1 s')")
        other.click("#export")
        expect(other.locator("#error")).to_contain_text("Another job is running")
        other.close()
        page.evaluate("video.muted = true; video.play()")
        wait_for(page, "video.currentTime > .1")
        page.locator("#speech button").last.click()
        wait_for(page, """video.paused && !video.seeking &&
          Math.abs(video.currentTime * 1000 - saved.speech.segments.at(-1).start_ms) < 50""")
        page.wait_for_selector("#transcribe:enabled")
        expect(page.locator("#saved")).to_have_text("Saved · Whisper Turbo")
        perform("export", "small")
        second = snapshot(take / "export-2")
        report = json.loads(second["timeline.json"])
        assert report["engine"] == report["requested_engine"] == "turbo"
        for row in report["segments"]:
            row["marks"] = []
        assert report["segments"] == json.loads((take / "transcript-2.json").read_text())["segments"]
        expect(page.locator("#openExport")).to_contain_text("export-2")
        # Only break the temporary links. Exercise real small fallback and total failure.
        (root / "ggml-large-v3-turbo-q5_0.bin").unlink()
        perform("transcribe", "turbo")
        expect(page.locator("#saved")).to_contain_text("Fallback saved · Whisper small")
        (root / "whisper-cli").unlink()
        page.click("#transcribe")
        page.wait_for_selector("#error:visible")
        assert page.locator("#speech button").count()
    with server(root) as url:
        page.goto(url)
        open_latest(page)
        expect(page.locator("#saved")).to_contain_text("Fallback saved · Whisper small")
        expect(page.locator("#openExport")).to_contain_text("export-2")
        files(page)
        page.click("#remove")
        page.click("#move")
        page.click("#undo")
        expect(page.locator("#saved")).to_contain_text("Fallback saved · Whisper small")
        assert snapshot(take / "export") == first and snapshot(take / "export-2") == second
        assert len(list(take.glob("transcript-*.json"))) == 3


if __name__ == "__main__":
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=True)
        check(Path(temp), browser.new_context().new_page())
        browser.close()
        print("Offline transcription, three models, replay, export and recovery passed")
