# Pointtake

Record a walkthrough, talk through a problem and point at what you mean. Pointtake keeps the full video, microphone narration and timed gestures on your machine. A local agent can read the transcript, look at marked and unmarked moments, or extract a short video with the pointer and drawings in motion.

## One walkthrough

1. Open **Pointtake** and choose **App window**, **Entire screen** or **Web page**. Approve the source in the picker and allow the microphone.
2. Check the recording timer and microphone level. Work normally and narrate. For a point, hover over the target and use your [mark shortcut](docs/controls.md#shortcuts). For a gesture, choose **Mark** on the floating bar, then **click to point or drag to draw** on the shared source. Draw the shaft and tip of an arrow in quick succession.
3. Choose **Stop & save**. In replay, **Copy for agent** copies a command for this recording. Paste it into a local agent with your request. **Copy moment** narrows the command to the playhead.

No area selection, separate picture to aim at or placement step in replay. **Save frame** keeps the entire picture with its time. A recording with no marks is useful too.

| What you're describing | Choose | How it works |
| --- | --- | --- |
| A native app, editor or browser window | **App window** | System capture on niri or macOS. Point and draw directly on the window, including its toolbar. No browser extension needed. |
| A flow through several apps or separate dialogs | **Entire screen** | Choose one display. Everything visible there can appear in the video, including notifications and controls. |
| A single Chrome tab without the browser toolbar | **Web page** | Share the tab in Chrome. For live points and drawings, [link the tab](docs/controls.md#chrome-tabs) with the optional extension. |

Prefer the terminal? On supported desktops these commands go directly to the system picker. The floating controls and shortcuts work without opening Chrome.

```sh
pointtake record window --copy
pointtake record screen
```

Choose one command per recording. Stop from the bar or with **Ctrl+C**. `--copy` puts only the local inspection command on the clipboard after saving. See [desktop actions and shortcuts](docs/controls.md).

## Install

Run the installer from this directory. The launcher is `~/.local/bin/pointtake`. Add `~/.local/bin` to your shell's PATH for the short commands in this guide. Install current **Google Chrome** separately for the compact library, replay window and tab recording. Native recording and the local agent commands can run independently.

### Linux

Use Python 3.10+, FFmpeg with ffprobe, curl, tar, CMake, Make, a C++17 compiler and xdg-utils. For native window and screen recording, use niri on Wayland, a working screen-sharing portal with cursor metadata, PipeWire with PulseAudio compatibility and the GTK and GStreamer components below. The native helpers use the system Python. Tested on niri 26.04.

On Fedora with niri, install the following packages.

```sh
sudo dnf install python3 ffmpeg-free curl tar cmake make gcc-c++ xdg-utils
sudo dnf install xdg-desktop-portal xdg-desktop-portal-gnome pipewire-pulseaudio \
    pipewire-gstreamer gstreamer1-plugins-base gstreamer1-plugins-good mesa-libgbm \
    gtk4-layer-shell python3-gobject python3-cairo wl-clipboard libnotify
./install.sh
~/.local/bin/pointtake doctor
```

Open **Pointtake** from the application menu. On niri, launchers that support desktop actions also offer direct window and screen recording. If the system picker reports no sources, see [portal recovery](docs/controls.md#screen-sharing-on-niri). Other Linux desktops can use Chrome capture.

### macOS

Install Xcode Command Line Tools with `xcode-select --install` and install [Homebrew](https://brew.sh/). Native capture uses **macOS 15.2 or newer** and the **15.2 or newer SDK**. Older setups can use Chrome capture.

```sh
brew install python ffmpeg whisper.cpp
./install.sh
~/.local/bin/pointtake doctor
```

Open **Pointtake** from Spotlight or `~/Applications/Pointtake.app`. Choose a single window or display in the system picker. Allow microphone and screen recording access for the app requesting it. See [permissions and shortcuts](docs/controls.md#macos). The Mac build and simulated gestures run in CI. Physical Mac capture and synchronization still need hardware verification.

### Local speech models

Setup needs internet access. The installer puts the app in `~/.local/opt/pointtake`, checks the Whisper small model (about 488 MB) and installs a small Silero voice detector when available. It links Homebrew's `whisper-cli` on macOS or builds whisper.cpp v1.9.6 from verified source if needed. [Optional models and speech comparison](docs/asr.md) covers Whisper Turbo and Parakeet.

## Revisit any moment

Select **Saved recordings**, then a take. Scrub the thumbnail strip, click a mark or step through frames with **,** and **.** Press **F** for full screen. Press **O** to see the original picture under the overlays. **Transcribe** lets you search the narration and jump to a phrase. **Mark or draw** in replay can add a new observation anywhere in the video. The original recording stays intact.

Missed a disappearing error? Jump to where you mentioned it and choose **Find changes**. Pointtake checks four seconds on either side for different views, including small changes. Select a thumbnail to see the full frame. **Copy moment** gives your agent a way to inspect the surrounding video and narration.

For a local walkthrough with speech and pictures, choose **Export locally** or run the first command below. The other examples inspect individual moments without requiring an export first.

```sh
pointtake context latest
pointtake context latest --find "save button"
pointtake context latest --mark 2
pointtake context latest --at 00:18.250
pointtake clip latest --from 16 --to 21 --annotated
```

Use the specific recording ID from **Copy for agent** when sharing a command. `latest` follows the newest saved recording. See the [local agent guide](docs/local-agent.md) for what to read, clean images, cursor data, video and the file format.

## Files and privacy

The library defaults to `~/.local/share/pointtake`. Set `POINTTAKE_HOME` before launch to choose another private local folder. Keep it outside source control and synced storage. Use the same setting for shortcuts and the agent. **Recording files** opens the original or its folder. Pointtake's **Trash** keeps the whole folder until you remove it yourself.

Capture, replay, transcription and export run locally. The app uses a private session URL on a random loopback port. Use a trusted browser profile and extensions. Files are private to your user by default and Pointtake does not encrypt them. Check the destination before giving an agent access. An agent, clipboard manager or synced directory can send local content elsewhere.

Recordings target up to 1920 × 1080 at 15 fps. Motion and the encoder affect size. Leave room for a second copy while saving, temporary audio during transcription and each export. See [checks, storage and sync measurements](docs/checks.md) and [updates and interrupted recordings](docs/controls.md#updates-and-interrupted-recordings).
