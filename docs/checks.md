# Checking Pointtake

[Back to Pointtake](../README.md)

Use generated sample content in a private local directory outside the checkout. Finish by stopping capture, closing the test windows and shutting down the test server. Keep personal recordings and their contents out of test runs.

## Fast checks

Run `./check.sh` with Python 3.10+ and Node.js. This checks the Python suite, JavaScript and shell syntax. NumPy enables the optional audio chunking test. On macOS it also type-checks the AppKit and shortcut helpers, plus ScreenCaptureKit when the SDK supports it. The fast checks need no microphone, browser or installed speech model.

## Isolated browser and media checks

Install Google Chrome and FFmpeg with ffprobe. Use a virtual environment outside the checkout. Playwright's full Chromium build supports the unpacked test extension in headless mode.

```sh
python -m pip install playwright numpy 'pillow>=12.1'
python -m playwright install --no-shell chromium
python tests/library.py
python tests/capture.py
python tests/tabs.py
python tests/footage.py
```

- **Library** exercises replay, full screen, overlay visibility, frame stepping, drawing, finding an unmarked error message, file actions, Trash, Undo, restore after restart, interrupted takes, narrow layouts and theme switching.
- **Capture** feeds a generated moving canvas and tone into Chrome's MediaRecorder. It covers the three source choices, a changed choice, cancellation, microphone denial, floating controls and stopping immediately after a mark. A simulated desktop producer and control pipes cover startup, source loss, recording, replay and export without sharing a real screen.
- **Tabs** records a generated page. It checks an unrelated tab, switching away and back, relinking, a hover shortcut, a click, a three-stroke arrow, stopping during the drawing delay and projection across five viewport sizes. The temporary test extension has access to a local fixture so Playwright can simulate pressing its toolbar icon.
- **Footage** runs the agent commands on generated clips. It checks sparse frames, a brief unmarked dialog, a small error message, clean crops, an animated drawing, the pointer and audio timing in clips. H.264 checks run when the local FFmpeg installation has a working encoder.

To check the installed application on Linux, also install eSpeak NG and run the following. Both runs use temporary libraries, a generated tab and a synthetic microphone. The second alternates clicks with background shortcut launches.

```sh
python tests/workflow.py
POINTTAKE_TEST_MARK=1 python tests/workflow.py
```

Each run records one minute with a visual clock, moving content and twelve spoken cues. After a server restart, the test correlates decoded sound with the input waveform, times the first visible mark during playback, compares the displayed clock in paused replay and exported images, and checks that the linked speech contains the expected button name.

For [optional models](asr.md), set `POINTTAKE_TEST_ENGINE=parakeet` or `POINTTAKE_TEST_ENGINE=turbo` to require that engine without fallback. With both installed, `python tests/transcription.py` checks all three models, fallback, repeated transcription, preservation of earlier exports, seeking, legacy replay and Trash recovery.

## Sample results on Linux

These four one-minute samples used the same three button names, a moving clock and synthetic speech. All **48 of 48** marks linked to the expected spoken target using Whisper small with voice activity detection. The recording column measures video with microphone audio in decimal MB per minute. The export column measures one set of text, timeline and images in decimal MB. Timing columns give maximum absolute differences in milliseconds.

| Source and controls | Recording MB/min | Export MB | Mark to speech | Playing overlay to speech | Gesture to exported frame | Replay vs export clock |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Chromium tab, clicks | 0.842 | 0.917 | 15.44 | 16.00 | 56 | 0 |
| Chromium tab, hover shortcut and clicks | 0.831 | 0.763 | 13.56 | 30.82 | 47 | 0 |
| niri, GTK app window | 1.331 | 0.784 | 59.69 | 92.05 | 106 | 0 |
| niri, entire screen | 2.519 | 1.370 | 88.69 | 80.59 | 105 | 0 |

The tab measured 1280 × 720. The two desktop runs used an isolated niri 26.04 session with a virtual display, the system picker, PipeWire, a simulated microphone and synthetic input. The app window measured 900 × 944 and the screen 1440 × 960. Each desktop run repeated a hover shortcut, click, arrow and circle three times. Horizontal error stayed below one pixel on the 1280-wide test pattern. The sample app received no annotation clicks. Stopping cleared the casts and control layers.

Shorter checks on niri covered two virtual displays, changing scale, window shadows, resizing, cancellation, quick double clicks, the terminal launcher and stopping during the drawing delay. The running server also recovered from a stale compositor socket and recorded a hover point, a click and a three-stroke arrow. With `--notify`, killing or suspending the floating controls while recording caused the recorder to stop and save, including on an idle screen.

These checks cover virtual displays. Physical hardware, motion, load and encoder settings can change timing and size. Speech recognition timestamps can be less precise than the waveform measurements.

An additional Chrome check placed a point in the upper-right corner and issued Stop in the same browser task. Before adjusting for the last encoded picture, five of thirteen generated recordings ended 9–14 ms before the point. In a repeat with the adjustment, all thirteen showed the point and its label.

A separate generated error lasting 267 ms appeared in replay and in the agent's nearby views even when the speaker reacted later. In five one-minute trials with twenty page states, moving progress bars and a spinner, a 106 × 25 message flashed at different times on a 960 × 540 page. Sampling eight scenes by overall visual difference missed it in all five trials. Reserving one slot for a small region that changed and changed back found it in all five. This is a pixel comparison. Repeated messages, subtle changes and busy backgrounds can still defeat it.

## Try a real desktop with sample content

1. Show three distinct sample controls and a moving clock. Use a separate test library. Try an app window, an entire display and a [linked Chrome tab](controls.md#chrome-tabs). Check the source, recording timer and microphone meter.
2. Hover and use the shortcut. Then choose **Mark** and click, circle, strike through and draw a multi-stroke arrow while saying the names. The guide should stay on the original source. Check that the source keeps updating and receives no annotation clicks. Cancel a mark, move or resize the source and try again. Use **Save frame** for a general comment.
3. Switch displays, move a tab and try the bar on the other display. Test equal-sized displays, mixed scaling, a negative origin and disconnecting a display with the guide open. On niri also check moving the recorder aside and opting out of the move.
4. Trigger a short-lived message without marking it. Stop from the bar. Check that sharing, microphone use and the guide end. In replay, compare gestures with speech and the exported images. Try **Find changes** near the message. Use **Copy moment** and [inspect the nearby frames and clip](local-agent.md#follow-one-observation) locally.
5. Check the [shortcuts](controls.md#shortcuts) with no browser window open for native capture. On macOS, also check the focused Chrome app shortcut, picker cancellation and Accessibility permission.

## macOS verification

The manually dispatched [macOS build](https://github.com/nnexai/pointtake/actions/workflows/macos.yml) installs and updates the app in a temporary home. It checks the Homebrew Whisper link, builds the native helpers, exercises their startup checks and runs the fast, browser and media tests. A separate AppKit test drives buttons and guide events on simulated layouts. To run it in a graphical macOS session, use the commands below. The guide briefly covers the display and captures no media.

```sh
build=$(mktemp -d)
swiftc macos/Guide.swift tests/macos/main.swift -o "$build/check-controls"
"$build/check-controls"
```

The [original macOS patch](https://github.com/nnexai/pointtake/issues/1) and [shortcut patch](https://github.com/nnexai/pointtake/issues/2) include separate Apple Silicon reports for those versions. Current ScreenCaptureKit permissions, picker behavior, physical shortcuts and microphones, multiple physical displays and capture synchronization still need Mac hardware checks.
