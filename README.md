# Pointtake

Record a walkthrough, talk through what you see and mark the things you mean. Pointtake saves the video, a timestamped transcript and linked screenshots locally. It opens in a compact app window. Once recording starts, the floating controls let you stay with the app you’re describing.

## Install

Install current **Google Chrome** separately. Pointtake uses Chrome for the share picker, microphone and video recording on both platforms. Keep the Pointtake window open while recording. You can minimize it once the controls appear.

### macOS

Install the Xcode Command Line Tools with `xcode-select --install` and install [Homebrew](https://brew.sh/). Then run these commands from the source directory.

```sh
brew install python ffmpeg whisper.cpp
./install.sh
```

Open **Pointtake** from Spotlight or `~/Applications/Pointtake.app`. Allow Google Chrome under **System Settings → Privacy & Security → Microphone** and **Screen & System Audio Recording**. Restart Chrome if prompted. The launcher finds Homebrew tools when opened from Finder.

### Linux

Use Python 3.10+, FFmpeg with ffprobe, curl, tar, CMake, Make, a C++17 compiler and xdg-utils. On Wayland, window and screen sharing need PipeWire and your desktop’s screen-sharing portal. Chrome tabs can work independently. For example, on Fedora run

```sh
sudo dnf install python3 ffmpeg-free curl tar cmake make gcc-c++ xdg-utils
# Optional native controls on niri
sudo dnf install gtk4-layer-shell python3-gobject python3-cairo
./install.sh
```

Open **Pointtake** from the application menu or run `~/.local/bin/pointtake`.

### What gets installed

The installer puts the app in `~/.local/opt/pointtake` and verifies the [Whisper small model](https://huggingface.co/ggerganov/whisper.cpp) (about 488 MB). On macOS it links an existing `whisper-cli`. Otherwise it builds [whisper.cpp](https://github.com/ggml-org/whisper.cpp) v1.9.6 from verified source if needed. Internet access is needed for setup. See [optional models and speech comparison](docs/asr.md) for Whisper Turbo and Parakeet.

## Record

1. Open the source you want to show. Choose one of the three options in Pointtake, confirm the actual source in Chrome’s picker, then allow the default microphone. Chrome can offer other categories in the same picker. Pointtake follows your final choice.
2. Wait for **Recording · Mic** and check the level meter. Describe what you see. Pointtake records microphone narration only.
3. Choose **Mark** on the floating bar, check the yellow border and click a target as you speak. The guide intercepts the click, so it won’t press the underlying control. You can also click in the live preview. Use **Save time** when you want to keep talking and decide where to point later.
4. Choose **Stop & save** on the bar or in Pointtake, or stop sharing in Chrome. Wait for **Replay** before closing Pointtake.

| Choose | Useful for | How to mark |
| --- | --- | --- |
| **Web page** | A page or web app in one Chrome tab | If prompted, drag around the page, excluding the toolbar and sharing banner. |
| **App window** | A native app, editor or browser window | Include all the window edges and controls shown in the preview. Separate dialogs may need a screen share. |
| **Entire screen** | Switching apps or showing the whole desktop | Check the shared display. Use **Save time** for general layout feedback. The preview starts hidden to avoid repeating the screen. |

A screen share can include notifications, the floating bar and the guide. Close private windows first. Keep the source visible and on one display. If you move or resize it, check the border and use **Redraw area** as needed.

### Using two or more displays

Chrome records one source at a time. Choose the screen, window or tab you want to discuss, even if Pointtake is on another display.

- **macOS** — Leave the floating bar where it’s convenient. Press **Mark** and point on the shared display. If several displays have yellow borders, use the one you selected in Chrome.
- **niri** — Press **Mark** on any bar. Follow the yellow border to a verified share or drag around the picture on the display where you see it. On niri 26.04+ Pointtake can move itself to a spare workspace.
- **Without a native bar** — Choose **Float controls** in supported Chrome versions. For an entire screen, move the mini window to an unshared display, choose **Show preview** and click the target in that preview.

See [floating controls, alignment and shortcuts](docs/controls.md).

## Replay, transcribe and export

- Select a mark to pause there. A numbered ring highlights a pointed target for 1.8 seconds. These marks are a replay layer. The original video stays unchanged.
- Choose **Resolve saved times** to step through each pending moment. Click the paused picture to place a mark, choose **Use whole frame** for an unboxed screenshot or **Skip this time** to discard that cue. **Escape** cancels placement. Each kept cue retains its original time.
- For text alone, choose a **Model** and select **Transcribe**. You can do this before resolving marks. **View text** jumps to the transcript. Select a timestamp to seek or **Copy text** for timestamped text. **Retranscribe** saves another version. Changing the picker alone preserves the saved text.
- For text and pictures, choose **Export locally**. It reuses saved speech or transcribes once if needed. **Export again** creates a fresh folder. **Open export folder** opens the latest result.

Use **New recording** to return to the start, or **Saved recordings** to revisit a take. Pointtake opens without displaying your last recording. **Recording files** lets you open the original, copy its path, find older exports or move the entire take to **Trash**. Choose **Undo** or restore it later from **Trash**. Pointtake’s Trash keeps everything on disk until you remove it yourself.

## Files and privacy

The library defaults to `~/.local/share/pointtake`. Set `POINTTAKE_HOME` before launch to choose a different private, local folder. Keep it outside source control and synced storage. Each take contains `take.webm`, `info.json`, any numbered transcripts and its own `export/`, `export-2/` and later folders. Keep each export together.

| File | Contents |
| --- | --- |
| `walkthrough.md` | Timestamped speech, relative image links and the list of marks |
| `timeline.json` | Speech intervals, mark and frame times in milliseconds, one-based references and any positions normalized from the top left |
| `mark-*.jpg` | One frame per mark, with an outline for a specific target. A take without marks gets `overview.jpg` from the midpoint. |

Check the speech and pictures before sharing. Recognition is approximate. Links favor phrases starting within 350 ms of a mark and omit speech more than two seconds away.

The launcher starts a local server on a random loopback port. Its session URL is private. Use a trusted Chrome profile and extensions. Pointtake has no hosted API, analytics or remote transcription. Files are private to your user by default and are stored without encryption by Pointtake.

## Limits and checks

Chrome records up to 1920×1080 at 15 fps using WebM with VP9 or VP8 and Opus. A mostly static sample took about **0.6–1.2 MB per minute**. Motion can increase size and reduce detail. Chunks save about once a second. Leave room for a second copy during finalization and temporary audio during transcription.

See [controls and recovery](docs/controls.md) for updates or interrupted recordings and [checks and measurements](docs/checks.md) for reproducible tests, timing results and unverified hardware. Run `./check.sh` for the fast local checks.
