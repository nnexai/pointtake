# Pointtake

Record a narrated walkthrough of a desktop window or browser tab. Click the preview as you speak to identify a control. Play it back with timed marks, then export linked screenshots and a timestamped transcript. Capture, processing and storage stay on your computer.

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

## Record and review

1. Launch **Pointtake** from the Linux application menu or run `~/.local/bin/pointtake`. Keep the recorder and the app you're showing side by side.
2. Select **Record**, share just the intended window or tab, then allow the default microphone. Wait for **Recording · Mic** and check the level meter. The app records microphone narration only. Use headphones to avoid feedback.
3. Speak and click the live preview to mark a target. Clicks in the preview select screenshots. Interact with the original window to operate the app. Avoid resizing the source or minimizing it while recording.
4. Choose **Stop & save** or stop sharing in Chrome. Wait for **Replay**. Use the player controls to seek or choose a mark to pause there. A numbered ring appears for 1.8 seconds per mark. The marks are a separate layer, visible in Pointtake.
5. Choose **Export locally**. Whisper detects the language and runs on your machine, which can take a while. Select transcript timestamps to seek. **Open folder** shows the export once ready. Reopen earlier takes from the recordings menu.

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

## Sample results

A one-minute Linux test with a 1280×720 Chrome tab, moving clock and synthetic narration used **0.766 MB** for the recording and **0.319 MB** for the export. All 12 clicks matched the expected spoken targets and produced the same frames in replay and export. The largest differences were 13.44 ms between the saved mark and speech onset, 13.64 ms between the replay ring and speech onset, and 25 ms between a click and the visible clock in replay or export.

This was a mostly static interface with short spoken phrases. Continuous scrolling, video or dense speech can increase storage or reduce accuracy. The timings measure synchronization with the audio waveform and visual clock. Whisper timestamps are approximate.

## Checks

```sh
python3 -m unittest discover -s tests -v
node --check web/app.js
sh -n install.sh
```

For the optional one-minute installed-app test on Linux, also install eSpeak NG and, in a Python virtual environment, `pip install playwright numpy 'pillow>=12.1'`. Run `python tests/workflow.py` with Google Chrome installed. It uses a fresh headless browser, a synthetic tab with a moving indicator and binary clock, and a WAV-backed synthetic microphone. A temporary library holds all media. The test restarts the server, seeks and plays across each mark, correlates decoded sound against the input waveform, decodes visual clocks from replay and JPEGs, and checks local Whisper results and links. It prints aggregate metrics. Results vary with hardware, load and browser version.
