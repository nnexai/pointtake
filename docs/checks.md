# Checking Pointtake

[Back to Pointtake](../README.md)

Use generated sample content in a temporary local directory outside the checkout. Keep private recordings, transcripts and images out of test runs. Finish each check by stopping capture and closing the test windows and server.

## Fast checks

Run `./check.sh` with Python 3.10+ and Node.js. This checks the Python suite, JavaScript and shell syntax, and type-checks the AppKit helper with Swift on macOS. NumPy enables the optional audio chunking test. No browser, microphone or speech model is needed for these checks.

## Isolated Chrome checks

Install Google Chrome and FFmpeg with ffprobe. In a Python virtual environment with Playwright, run

```sh
python -m pip install playwright
python tests/library.py
python tests/capture.py
```

- **Library** uses a generated clip and a stub file opener. It checks replay, placement, file actions, Trash, Undo, restore after restart, interrupted takes, narrow layouts and theme switching.
- **Capture** feeds a generated canvas and tone into Chrome’s MediaRecorder. It checks app window sizing, all three source choices, a changed or unreported choice in the picker, cancellation, microphone denial, preview visibility, reopening floating controls and stopping via Chrome. It clicks a target in tall and wide mini windows, ignores clicks in the margins and checks placement in replay and exported images. A sample transcript covers speech links and whole-frame export. Neither test asks for access to real devices.
- A test helper also requests frames over the actual desktop control pipes. It checks pixels from the shared window and tab with the recorder preview hidden, sends a mark and stops the recording. The native helpers themselves have separate gesture tests.

For the installed application on Linux, also install eSpeak NG and run

```sh
python -m pip install numpy 'pillow>=12.1'
python tests/workflow.py
POINTTAKE_TEST_MARK=1 python tests/workflow.py
```

Each run records a one-minute generated Chrome tab with moving content and a visual clock. A synthetic WAV supplies the microphone. The second run alternates background shortcut launches with preview clicks, stubs notifications, disconnects niri IPC, restarts the server and places the pending marks. The tests use a fresh browser profile and a temporary library. They correlate decoded audio with the input waveform, time the replay overlay during playback, compare clocks in replay and exported JPEGs, and check local Whisper speech links.

For [optional models](asr.md), set `POINTTAKE_TEST_ENGINE=parakeet` or `POINTTAKE_TEST_ENGINE=turbo` to require that engine without fallback. With both installed in the default locations, `python tests/transcription.py` checks all three models, fallback, repeated transcription, preservation of earlier exports, seeking, legacy replay and Trash recovery.

## Sample results on Linux

Eight one-minute runs used a mostly static interface with moving indicators and twelve synthetic phrases each. All **96 of 96** marks linked to the expected spoken target. Times below are maximum absolute differences in milliseconds. Size is decimal MB. The recording column is the video with microphone audio. The export column includes the text, timeline and images.

| Source and controls | Recording MB/min | Export MB | Mark to speech | Replay ring to speech | Gesture to exported frame | Replay vs export frame |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Chrome tab, preview | 0.761 | 0.319 | 15.44 | 13.09 | 34 | 0 |
| Chrome tab, shortcut and preview | 0.761 | 0.317 | 43.56 | 54.57 | 78 | 0 |
| Chrome tab, niri floating bar | 0.590 | 0.270 | 19.56 | 28.20 | 77 | 64 |
| GTK window on X11, floating preview | 0.819 | 0.303 | 13.44 | 10.13 | 51 | 0 |
| Entire X11 screen, floating Save time | 1.156 | 0.530 | 17.56 | 32.43 | 42 | 0 |
| GTK window on Wayland, floating preview | 1.070 | 0.397 | 19.44 | 19.06 | 65 | 0 |
| Tiled GTK window, niri Mark preview | 0.891 | 0.401 | 11.44 | 15.80 | 45 | 0 |
| Chrome tab, niri Mark preview | 0.660 | 0.315 | 6.44 | 8.60 | 44 | 0 |

The last six checks used isolated desktops and simulated input. Target clicks left the sample app’s controls untouched.

- In nested niri 26.04, the recorder moved to another workspace and the native bar handled six direct marks, six saved times and **Stop & save**. The tab was 864×756.
- On X11, Chrome captured a native GTK window and a full 1280×720 display with Pointtake minimized and the Chrome controls floating. Saved times were placed in replay.
- On GNOME Wayland, Chrome and the desktop portal shared the 1366×736 GTK window over PipeWire. Two additional short runs selected each of two virtual displays (1366×768 and 1280×720). Both previews stayed hidden during screen capture. All four saved times exported as whole frames with speech links.
- The final two runs used an isolated niri 26.04 session with a virtual display, Chrome app mode, a generated microphone track and the native bar. The desktop portal shared the 1066×944 GTK window over PipeWire. Chrome shared the 1066×800 tab directly. Each run used **Mark** and one target click per phrase, with the recorder on another workspace. The largest horizontal error was below one pixel on the 1280-wide test pattern. The moving clock kept advancing underneath the guide.
- Short niri runs also covered right-click cancellation, resizing the tile while pointing, direct marking after switching to a floating window, double clicks, the bar’s former location, **Save time** and the portal’s entire 1440×960 display. Changing scale from 125% to 150% dismissed the open guide. Marks before and after the change exported at the right positions. Stopping cleared the casts and control layers.

Separate multi-display checks exercised two isolated Wayland outputs at 100% and 150% scaling with simulated niri IPC, plus nested niri 26.04. They covered switching displays, cancellation, duplicate clicks, scaling changes and reconnection. A generated 60.063-second Chrome recording linked all 12 marks to the expected speech. It used 0.829 MB/min with a 0.551 MB export. Maximum differences were 14.44 ms from mark to speech, 13.12 ms from replay ring to speech and 45 ms from gesture to exported frame.

These figures measure synchronization against a waveform and clock. Recognition timestamps can differ by much more. Load, motion, browser version, display size and microphone hardware can affect the results.

## Checking a desktop manually

1. Open a sample with three distinct controls. Choose each share type in turn and check the actual source and microphone meter. On a screen share, verify that the preview starts hidden.
2. Keep the recorder out of the way. Press **Mark** and click each control while saying its name. Verify the source receives no click and a moving clock in the picture keeps updating while the guide is open. Cancel a mark, then move or resize the source and check the next target. Try **Save time** during a general comment.
3. Stop from the bar. Confirm it disappears, Chrome stops sharing and Pointtake reaches **Replay**. Listen across each mark, compare the ring with the spoken target and check that **Use whole frame** preserves the unboxed moment. Open the local export and compare each linked picture.
4. On macOS, check Finder launch and leave the bar on another display. Try two screens with matching proportions, move a tab between displays and disconnect a display while the guide is open.
5. On niri, check the portal, automatic workspace move and its opt-out. Press **Mark** on a different display from the shared app. Check the border, cancel from the other display and repeat with a tab moved between displays.
6. Without a native bar, move **Float controls** to an unshared display, show the screen preview, mark a target and reopen the controls. The preview should start hidden again.

## macOS verification

The manual [macOS build check](https://github.com/nnexai/pointtake/actions/workflows/macos.yml) runs the fast checks, installs and updates the app in a temporary home, checks the Homebrew link, exercises the installed helper over pipes and runs the isolated Chrome checks. A separate AppKit test drives the buttons and sends synthetic events directly to the guides. It uses the host display and simulated layouts with different scales, negative origins and matching screens. It checks the rendered preview against a generated image, coordinate conversion, press timestamps, moving the instructions, stale frames, disconnection, acknowledgements, cancellation and stopping.

To run just that test in a graphical macOS session, use the commands below. The guide briefly covers the display. It captures no media.

```sh
build=$(mktemp -d)
swiftc macos/Guide.swift tests/macos/main.swift -o "$build/check-controls"
"$build/check-controls"
```

MacBook permissions and picker behavior, physical microphones and multiple physical displays still need hardware checks. The [original macOS patch report](https://github.com/nnexai/pointtake/issues/1) describes separate Apple Silicon tests of that version.

For [macOS shortcuts](controls.md#global-keyboard-shortcuts), Chrome tests simulate the trusted start key, cancel the picker, then choose a different source and stop in replayable form. The AppKit test arms the guide over its command channel. Physical global key delivery, focus switching and Accessibility setup still need manual verification. The [shortcut patch report](https://github.com/nnexai/pointtake/issues/2) covers the original helper on Apple Silicon.
