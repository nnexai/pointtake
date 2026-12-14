# Pointtake

Record a narrated walkthrough of a desktop window or browser tab. Mark a control from the preview or, on niri, point at it and press a shortcut. Play it back with timed marks, then export linked screenshots and a timestamped transcript. Capture, processing and storage stay on your computer.

## Install

Use current Google Chrome, Python 3.10+, FFmpeg with ffprobe, curl, tar, CMake, Make and a C++17 compiler. Install Chrome separately. For Linux window sharing on Wayland, enable PipeWire and the screen-sharing portal for your desktop. Tab capture can work even when window sharing is unavailable.

- Fedora example — `sudo dnf install python3 ffmpeg-free curl tar cmake make gcc-c++ xdg-utils`
- macOS **untested** — install Xcode Command Line Tools, then `brew install python ffmpeg cmake`. Allow Chrome under System Settings → Privacy & Security → Microphone and Screen & System Audio Recording. Restart Chrome if prompted.

Download and unpack the source or clone the repository. From its top-level directory, run

```sh
./install.sh
~/.local/bin/pointtake
```

The installer builds [whisper.cpp](https://github.com/ggml-org/whisper.cpp) v1.9.6 and downloads the [multilingual small model](https://huggingface.co/ggerganov/whisper.cpp) (~488 MB). It checks both SHA-256 digests and installs the app under `~/.local/opt/pointtake`. Internet access is needed for setup only. Run the installer again to refresh the app files. Stop an existing server first.

For additional local models, see [Parakeet and Whisper Turbo setup and the German and English speech comparison](docs/asr.md). Whisper small stays installed as the fallback.

## Record and review

1. Launch **Pointtake** from the Linux application menu or run `~/.local/bin/pointtake`. For preview clicks, keep the recorder and the app you're showing side by side.
2. Select **Record**, share just the intended window or tab, then allow the default microphone. Wait for **Recording · Mic** and check the level meter. The app records microphone narration only. Use headphones to avoid feedback.
3. Speak and click the live preview to mark a target, or use the [optional niri shortcut](#point-and-mark-on-niri). Clicks in the preview select screenshots. Interact with the original window to operate the app. Avoid resizing the source or minimizing it while recording.
4. Choose **Stop & save** or stop sharing in Chrome. Wait for **Replay**. Use the player controls to seek or choose a mark to pause there. A numbered ring appears for 1.8 seconds per mark. The marks are a separate layer, visible in Pointtake.
5. If multiple models are installed, choose a **Speech** model. Choose **Export locally** to transcribe on your machine. This can take a while. Select transcript timestamps to seek. **Open folder** shows the export once ready. Reopen earlier takes from the recordings menu.

## Point and mark on niri

The optional Linux shortcut works over a focused **window**. For a web app, use a dedicated browser window with just the intended page. You can leave Pointtake in the background. The installer does not change key bindings.

1. Use niri 26.04, GTK 4, GTK4 Layer Shell and the system Python with PyGObject and Cairo. On Fedora, install with `sudo dnf install gtk4-layer-shell python3-gobject python3-cairo`. Run `./install.sh` to install the helper.
2. Choose a free shortcut in your niri config. For example, put the following inside the existing `binds` block, then check with `niri validate`. Remove the line to unbind it. If using a custom `POINTTAKE_HOME`, set it identically for the shortcut and recorder.

   ```kdl
   Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }
   ```

3. Make the target full-screen **before** starting capture. Return to Pointtake, choose **Record** and share that one window through the system picker. Wait for the niri hint, focus the shared window and let any animation settle.
4. Hold the pointer still over a control and press the shortcut once as you speak. A yellow ring flashes at the sampled position. No click or keystroke is sent to the control. Check the numbered marks in Pointtake before stopping. If there is no ring, check focus and use the preview.

niri reports the active cast and focused window geometry, but omits the pointer position. A cursor in the video can be hidden or change shape, so Pointtake samples the position directly on demand. A temporary Wayland layer over that window receives one pointer entry, takes no keyboard focus and turns off pointer input for the flash. This can briefly interrupt hover effects. Avoid dragging, overlapping panels, menus and popups. The layer is separate from the shared window. No extension, global input listener, extra screen capture or input-device access is needed. A private local socket in the library connects the helper to the recording.

- Use a single fixed PipeWire window share. Whole displays, browser **tabs**, dynamic targets, concurrent casts and other desktops use preview clicks. Chrome can describe a portal window as a monitor, so the helper checks niri's actual cast type and window ID. Never switch to a display share to enable the shortcut.
- Full-screen windows use the output's logical size. Floating windows can work when niri supplies their offset and the video aspect ratio matches. Ordinary scrolling tiles have no reliable viewport position in niri 26.04. A change of focus, cast or geometry during sampling cancels the mark. After a video resize, continue with the preview or start a new take. Shadows or surfaces extending beyond the window can prevent alignment.
- Keep the pointer steady until the flash. The mark uses shortcut launch time, so moving before sampling can put the ring in the wrong place. Preview clicks always remain available.

## Files and privacy

The library defaults to `~/.local/share/pointtake`. To choose another private local directory, set `POINTTAKE_HOME` before launch. Keep it outside source control and synced folders. Each take has its own directory with `take.webm`, `info.json` and, after export,

- `export/walkthrough.md` — timestamped speech with relative links to marked JPEGs and a complete list of marks.
- `export/timeline.json` — speech intervals, mark IDs, positions normalized from the top left, click and frame times in milliseconds, image filenames and one-based segment references.
- `export/mark-*.jpg` — one outlined frame per click. A take without marks gets a midpoint image instead.

Keep the export directory together for local review. Speech recognition can make mistakes. Links use the nearest speech interval within two seconds, favoring a phrase starting within 350 ms of a click. Check ambiguous boundaries in replay. Review everything before sharing. The files are private to your user by default and are not encrypted by Pointtake.

The launcher serves the UI on a random IPv4 loopback port with a private session URL. Keep the URL private. Use a trusted browser profile and extensions. The app has no hosted API, analytics or remote transcription. Closing the recorder ends capture. The local server can stay idle for relaunch. For terminal control, start with `~/.local/bin/pointtake --no-browser`, open the printed URL in Chrome and press Ctrl+C in the original server terminal after saving to exit.

## Limits

- Chrome requests at most 1920×1080 at 15 fps. WebM uses VP9 (VP8 fallback) and Opus with targets of 1.1 Mbit/s video and 48 kbit/s audio. Size varies with motion. Small text and fast motion can lose detail.
- Keep the tab awake and the server running. Media chunks are saved about once a second. Stopping builds a seek index without re-encoding. An interrupted take may offer **Recover recording**. Use that only after capture stops. Missing final chunks, a very short take or a full disk can prevent recovery. Leave room for a second copy during finalization and temporary PCM audio during export.
- Tested on Linux using an isolated Chrome tab and a synthetic microphone. Physical microphone quality, the desktop window picker, macOS and other browsers remain unverified.

## Shortcut verification

Tested with nested niri 26.04, a native GTK sample and a dedicated Chrome web app, using simulated pointer and shortcut input and a synthetic microphone. The recorder ran in the background. The nested compositor has no PipeWire casting backend, so the test captured its isolated window in Chrome and supplied the matching cast ID and type through a test IPC proxy. The shortcut, layer, focus and geometry checks ran against the real nested compositor. The web sample used software rendering. A separate 2× check tested position and focus.

In one-minute 1280×720 runs, all 24 marks hit their intended centers without activating a control. Each linked to the expected spoken target. Seeking and export showed the same clock for every mark.

| Sample | Recording MB/min | Export MB | Max mark to speech | Max replay ring to speech | Max gesture to frame |
| --- | ---: | ---: | ---: | ---: | ---: |
| GTK | 0.600 | 0.191 | 19.56 ms | 31.06 ms | 34.60 ms |
| Web | 0.946 | 0.392 | 19.56 ms | 29.01 ms | 44.33 ms |

Before relying on the shortcut in a live Wayland session, verify the portal picker and window bounds with a sample app. Try three distinct controls, change focus to check rejection, then seek each mark and compare the linked frames. The live portal path, physical input and multiple outputs remain unverified.

## Sample results

A one-minute Linux test with a 1280×720 Chrome tab, moving clock and synthetic narration used **0.766 MB** for the recording and **0.319 MB** for the export. All 12 clicks matched the expected spoken targets and produced the same frames in replay and export. The largest differences were 13.44 ms between the saved mark and speech onset, 13.64 ms between the replay ring and speech onset, and 25 ms between a click and the visible clock in replay or export.

This was a mostly static interface with short spoken phrases. Continuous scrolling, video or dense speech can increase storage or reduce accuracy. The timings measure synchronization with the audio waveform and visual clock. Whisper timestamps are approximate.

## Checks

```sh
python3 -m unittest discover -s tests -v
node --check web/app.js
sh -n install.sh
sh -n setup-parakeet.sh
python3 -m py_compile setup-turbo.py tests/benchmark_asr.py tests/workflow.py
```

For the optional one-minute installed-app test on Linux, also install eSpeak NG and, in a Python virtual environment, `pip install playwright numpy 'pillow>=12.1'`. Run `python tests/workflow.py` with Google Chrome installed. It uses a fresh headless browser, a synthetic tab with a moving indicator and binary clock, and a WAV-backed synthetic microphone. A temporary library holds all media. The test restarts the server, seeks and plays across each mark, correlates decoded sound against the input waveform, decodes visual clocks from replay and JPEGs, and checks local Whisper results and links. It prints aggregate metrics. Results vary with hardware, load and browser version.
