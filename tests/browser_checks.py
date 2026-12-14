"""Shared helpers for Chrome checks using a temporary local library."""
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def server(root, *, installed=False):
    env = dict(os.environ, POINTTAKE_HOME=str(root / "library"))
    if installed:
        command = [Path.home() / ".local/bin/pointtake"]
    else:
        # Only the test's own stubs and requested tools can run.
        command = [sys.executable, root / "pointtake.py"]
        env["PATH"] = str(root)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("NIRI_SOCKET", None)
    with subprocess.Popen([*command, "--no-browser"], env=env,
                          stdout=subprocess.PIPE, text=True) as process:
        try:
            yield process.stdout.readline().strip()
        finally:
            process.terminate()


def wait_for(page, condition):
    # Playwright's wait_for_function can trip the app's ban on eval().
    deadline = time.monotonic() + 15
    while not page.evaluate(condition):
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {condition}")
        page.wait_for_timeout(20)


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
