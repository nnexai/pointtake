# Pointtake

Record a narrated walkthrough of a desktop window or browser tab. Mark a control from the preview or use the floating Mark button on niri. Play it back with timed marks, then export linked screenshots and a timestamped transcript. Capture, processing and storage stay on your computer.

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

1. Launch **Pointtake** from the Linux application menu or run `~/.local/bin/pointtake`.
2. Select **Record**, share just the intended window or tab, then allow the default microphone. Wait for **Recording · Mic** and check the level meter. The app records microphone narration only. Use headphones to avoid feedback.
3. On niri, choose **Move recorder aside**, focus your app and click [floating Mark](#floating-mark). Drag around the shared picture if prompted, then click the target as you speak. Return via the niri overview → Pointtake. On any desktop, you can also click the recorder’s live preview to mark targets. Avoid resizing the source or minimizing it while recording.
4. Choose **Stop & save** or stop sharing in Chrome. Wait for **Replay**. Use the player controls to seek or choose a mark to pause there. A numbered ring appears for 1.8 seconds per mark. The marks are a separate layer, visible in Pointtake.
5. If multiple models are installed, choose a **Speech** model. Choose **Export locally** to transcribe on your machine. This can take a while. Select transcript timestamps to seek. **Open export folder** shows the report and images. **Open take.webm** opens the original video in your default player even after export. **Show recording folder** opens its containing folder. Use **Copy path** to copy the full local path shown below the buttons.

### Manage recordings

Choose **Saved recordings** to switch takes. The menu shows local date and time, mark count, media size, export or interruption status and a short folder ID, newest first. The size excludes exports. On Linux, file actions use `xdg-open`. On macOS they use `open`. If opening fails, check your default applications and the displayed location.

**Move to Trash…** asks before moving the entire recording folder, including marks, unfinished chunks and any export. Choose **Undo** immediately or open **Trash**, select the recording and choose **Restore recording** even after restarting Pointtake. Pointtake keeps its own private `Trash/` inside the library. It has no purge or permanent deletion function. **Moving to Trash does not free disk space.** Moves require exclusive atomic rename support and fail if the destination exists. If a folder is in use, wait for saving or export to finish and reload before retrying.

An active recording is protected across tabs. Stop and save in the original tab. If that tab crashed and the recording still appears in use, finish any other recordings and exports, then restart the **server** (reopening a tab alone does not reset protection). You can then recover saved chunks or move the interrupted take to Trash.

The interface follows Chrome’s light or dark preference. On Linux an explicit desktop portal preference takes priority when available via `gdbus`, checked about every five seconds. No desktop settings are changed. macOS appearance, file opening and exclusive rename remain untested.

## Move the recorder aside on niri

Start Pointtake with the launcher on niri 26.04 or later. Once recording, choose **Move recorder aside** in the dedicated Chrome app window. The recorder moves to an empty, unnamed workspace on the same display. You stay on your current workspace. To finish, open the niri overview (default **Mod+O**), choose **Pointtake**, click **Stop & save** and wait for **Replay**. You can also stop sharing in Chrome, then return to check Replay. Keep Pointtake open until saving finishes.

The button is hidden in ordinary browser tabs. On click, a temporary random title and Chrome app ID identify the focused recorder. If verification fails, there is no spare workspace, or the recorder shares a column with another tile, keep recording in place. No niri configuration changes are needed. Workspace numbers can change. Avoid rearranging windows during the move because niri checks and moves are separate operations.

Tested in isolated nested niri 26.04 with Chrome on Wayland, a synthetic tab share and a synthetic microphone. Native GTK and browser tiles retained their sizes and the recording continued out of sight. A live portal window share, multiple displays and other Chrome app IDs remain unverified.

## Point and mark on niri

### Floating Mark

Use a normal-sized window, scrolling tile or browser tab. The **REC · Mark** control floats in the bottom right during recording, even when Pointtake is on another workspace. It reserves no desktop space. Use **↕** to move it to the other corner.

1. On niri 26.04, install GTK 4, GTK4 Layer Shell, PyGObject and Cairo for the system Python. On Fedora run `sudo dnf install gtk4-layer-shell python3-gobject python3-cairo`. Stop any old Pointtake server before running `./install.sh`. Closing the browser alone can leave it running.
2. Choose **Record**, share just the intended window or tab, then focus it. Keep the whole picture visible on one monitor. Click **Mark**. If prompted, drag between opposite corners of the shared picture. For a **window**, include its title bar and browser controls if visible in the preview. For a **tab**, include only page content, excluding the browser toolbar and sharing banner.
3. Check the yellow border. Click the intended target as you speak. Pointtake intercepts that click, records the time of the press, then shows a yellow ring and **Mark saved** after saving. Next time, click **Mark** and the target. For a different border, cancel and use **Align** to draw it again. Right-click or choose **Cancel** to exit without marking. The layer times out after 15 seconds.
4. Use **Align** whenever the window moves, the desktop scrolls or the shared area changes. The border is the final check. niri omits scrolling offsets, and the browser does not identify a shared tab to desktop apps. Pointtake cannot detect every move, tab switch, shadow or popup. Keep the intended tab visible and avoid overlapping windows and menus.

The panel takes no keyboard focus. Only explicitly arming Mark or Align opens a temporary pointer-catching layer on that display. It briefly interrupts hover effects. No global input listener, input-device access, additional screen capture or key binding is required. Preview clicks remain available on every desktop.

### Feedback and recovery

- **No control** — Check for **Recording · Mic** and the hint below the preview. The server needs the niri session environment and the GTK components above. After updating, save work and restart the server. Use just one active recording.
- **Wrong focus or shape** — Close overview, refocus the shared app and align the complete picture. Pointtake checks a known fixed cast against the focused window or display. It can automatically locate some floating and full-screen windows. When location is uncertain, align manually. Whole-display capture may include the control, border, feedback and unrelated content.
- **Save unconfirmed** — Check Marks before repeating. A lost connection or muted stream can prevent confirmation.
- **Time saved** — A shortcut or a resize during marking can leave a time without a position. In replay, use **Resolve saved times** or choose **Place** beside a time, then click the paused picture. Escape cancels placement. **Skip this time** removes a stray unresolved time, including one past the last available frame. Resolve each pending time before export. Placement preserves the original timestamp.

### Optional keyboard shortcut

The installer leaves bindings alone. For desktop notifications install `notify-send` (Fedora package `libnotify`). An example inside the niri `binds` block is

```kdl
Mod+Shift+M repeat=false { spawn "sh" "-c" "exec ~/.local/bin/pointtake --mark"; }
```

With default Mod this is **Super (logo) + Shift + the key that types M in the active layout**. Tested examples are physical **M** on US and physical **H** on Colemak-DH ISO. The Marks panel recognizes this launcher in the standard config. Remaps, includes and per-window layouts can differ. Use `niri validate` after editing and keep `POINTTAKE_HOME` identical for both processes.

The shortcut samples a stationary pointer over a focused fixed share with known bounds. Unlike floating Mark, it saves only the time for ordinary scrolling tiles, tabs and uncertain geometry. A separate binding to `--mark-time` always saves just the time. Shortcut timing uses helper launch time. Desktop notification suppression can hide feedback.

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

## Floating Mark verification

In nested niri 26.04, the recorder stayed on another workspace during two one-minute runs. Both used normal scrolling tiles, simulated pointer input, synthetic speech and 960×624 video. Each run used one initial alignment and 12 intercepted target clicks. All 24 rings appeared, no source controls activated and all 24 marks linked to the expected speech. The web run captured a Chrome tab. For the native GTK run a local tab mirrored the sample’s own drawing buffer because the nested compositor lacks a PipeWire casting backend. This tests live GTK interaction and timing but leaves the real window picker unverified.

| Source | Recording MB/min | Export MB | Max mark to speech | Max replay ring to speech | Max click to export frame | Max replay to export clock difference |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| GTK sample via local mirror | 0.540 | 0.185 | 32.44 ms | 31.34 ms | 102.36 ms | 80 ms |
| Chrome tab | 0.590 | 0.267 | 14.44 ms | 14.29 ms | 46.44 ms | 64 ms |

To check a local installation with sample content, put the recorder on another workspace after starting a share. Mark three controls in different corners, checking the border and confirmation each time. Verify that only ordinary clicks operate the controls. Try Cancel and right-click, resize the source, then align again. Stop and confirm the panel closes, replay each mark and compare the linked frames. Repeat for a native window and a tab. Physical input, multiple monitors and the live portal remain unverified.

## Shortcut verification

Tested with nested niri 26.04, a native GTK sample and a dedicated Chrome web app, using simulated pointer and shortcut input and a synthetic microphone. The recorder ran in the background. The nested compositor has no PipeWire casting backend, so the test captured its isolated window in Chrome and supplied the matching cast ID and type through a test IPC proxy. The shortcut, layer, focus and geometry checks ran against the real nested compositor. The web sample used software rendering. A separate 2× check tested position and focus.

In one-minute 1280×720 runs, all 24 marks hit their intended centers without activating a control. Each linked to the expected spoken target. Seeking and export showed the same clock for every mark.

| Sample | Recording MB/min | Export MB | Max mark to speech | Max replay ring to speech | Max gesture to frame |
| --- | ---: | ---: | ---: | ---: | ---: |
| GTK | 0.600 | 0.191 | 19.56 ms | 31.06 ms | 34.60 ms |
| Web | 0.946 | 0.392 | 19.56 ms | 29.01 ms | 44.33 ms |

Before relying on the shortcut in a live Wayland session, verify the portal picker and window bounds with a sample app. Try three distinct controls, change focus to check rejection, then seek each mark and compare the linked frames. The live portal path, physical input and multiple outputs remain unverified.

## Sample results

A 59.94-second Chrome tab test alternated six background shortcut timestamps and six preview clicks. After a server restart, all six timestamps could be positioned in replay. All 12 marks linked to the intended speech, with no clicks on the source. Recording used **0.773 MB/min** and export used **0.318 MB**. Maximum differences were 26.56 ms from mark to speech onset, 34.71 ms from replay ring to onset and 44 ms from gesture to displayed frame. Replay and export clocks matched for every mark.

Separate nested niri checks with simulated key positions triggered the installed launcher on physical H for Colemak-DH ISO and M for US. The notification command was stubbed. Three pointer samples each over native GTK and Chrome hit their intended coordinates without activation or focus changes, using simulated cast metadata.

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

For a library smoke test, install Playwright in a Python virtual environment (`pip install playwright`) and run `python tests/library.py` with Chrome and FFmpeg. It copies the app to a temporary directory, uses generated video, stubs the file opener and simulates browser and portal theme changes. It checks replay, file actions, confirmation, Undo, restore across server restart, interrupted takes and narrow layouts.

For the optional one-minute installed-app test on Linux, also install eSpeak NG and, in a Python virtual environment, `pip install playwright numpy 'pillow>=12.1'`. Run `python tests/workflow.py` with Google Chrome installed. It uses a fresh headless browser, a synthetic tab with a moving indicator and binary clock, and a WAV-backed synthetic microphone. A temporary library holds all media. The test restarts the server, seeks and plays across each mark, correlates decoded sound against the input waveform, decodes visual clocks from replay and JPEGs, and checks local Whisper results and links. It prints aggregate metrics. Results vary with hardware, load and browser version.

To exercise timestamp placement, run `POINTTAKE_TEST_MARK=1 python tests/workflow.py` with the updated installation. The test alternates background shortcut launches with preview clicks, stubs notifications, disconnects niri IPC, checks for source clicks, skips an extra unresolved time beyond the last frame and places saved times after restarting the server. It uses no live portal or physical keys.
