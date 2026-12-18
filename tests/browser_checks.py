"""Shared helpers for Chrome checks using a temporary local library."""
import os
import shutil
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def server(root, *, installed=False, panel=None, desktop=None):
    env = dict(os.environ, POINTTAKE_HOME=str(root / "library"))
    if installed:
        command = [Path.home() / ".local/bin/pointtake"]
    else:
        # Only the test's own stubs and requested tools can run.
        command = [sys.executable, root / "pointtake.py"]
        env["PATH"] = str(root)
        env.pop("WAYLAND_DISPLAY", None)
        env.pop("NIRI_SOCKET", None)
        if desktop:
            # Only the synthetic producer can be selected in this process.
            (root / "sample_desktop.py").write_text(desktop)
            entry = root / "sample_server.py"
            entry.write_text("""import native, pointtake, sys
native.command = lambda: [sys.executable, str(native.APP / 'sample_desktop.py')]
native.status = lambda: 'ready'
pointtake.main()
""")
            command = [sys.executable, entry]
        if panel:
            # Run a fixture through the real desktop pipes, without opening GTK or AppKit.
            helper = root / ("pointtake-mark" if sys.platform == "darwin" else "controls.py")
            helper.write_text(f"#!{sys.executable}\n" + panel)
            helper.chmod(0o700)
            env.update(WAYLAND_DISPLAY="isolated", NIRI_SOCKET=str(root / "absent.sock"))
    with subprocess.Popen([*command, "--no-browser"], env=env,
                          stdout=subprocess.PIPE, text=True) as process:
        try:
            yield process.stdout.readline().strip()
        finally:
            process.terminate()


def h264_encoder():
    # Some Linux packages can advertise a codec without its runtime library.
    for codec in ("libx264", "libopenh264"):
        if not subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                               "color=s=320x180", "-frames:v", "1", "-c:v", codec, "-f", "null", "-"],
                              stderr=subprocess.DEVNULL, timeout=10).returncode:
            return codec


def wait_for(page, condition):
    # Playwright's wait_for_function can trip the app's ban on eval().
    deadline = time.monotonic() + 15
    while not page.evaluate(condition):
        if time.monotonic() > deadline:
            raise AssertionError(f"Timed out waiting for {condition}")
        page.wait_for_timeout(20)


def copy_app(root):
    source = Path(__file__).resolve().parents[1]
    for name in ("pointtake.py", "pointer.py", "media.py", "workspace.py", "controls.py", "annotations.py", "native.py", "linux_capture.py"):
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
