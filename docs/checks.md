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
- **Capture** feeds a generated canvas and tone into Chrome’s MediaRecorder. It checks all three source choices, a changed choice in the picker, cancellation, microphone denial, preview visibility, floating controls, closing the mini window, stopping via Chrome, and whole-frame export with a sample transcript. Neither test asks for access to real devices.

For the installed application on Linux, also install eSpeak NG and run

```sh
python -m pip install numpy 'pillow>=12.1'
python tests/workflow.py
POINTTAKE_TEST_MARK=1 python tests/workflow.py
```

Each run records a one-minute generated Chrome tab with moving content and a visual clock. A synthetic WAV supplies the microphone. The second run alternates background shortcut launches with preview clicks, stubs notifications, disconnects niri IPC, restarts the server and places the pending marks. The tests use a fresh browser profile and a temporary library. They correlate decoded audio with the input waveform, time the replay overlay during playback, compare clocks in replay and exported JPEGs, and check local Whisper speech links.

For [optional models](asr.md), set `POINTTAKE_TEST_ENGINE=parakeet` or `POINTTAKE_TEST_ENGINE=turbo` to require that engine without fallback. With both installed in the default locations, `python tests/transcription.py` checks all three models, fallback, repeated transcription, preservation of earlier exports, seeking, legacy replay and Trash recovery.

## Sample results on Linux

Five one-minute runs used a mostly static interface with moving indicators and twelve synthetic phrases each. All **60 of 60** marks linked to the expected spoken target. Times below are maximum absolute differences in milliseconds. Size is decimal MB. The recording column is the video with microphone audio. The export column includes the text, timeline and images.

| Source and controls | Recording MB/min | Export MB | Mark to speech | Replay ring to speech | Gesture to exported frame | Replay vs export frame |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Chrome tab, preview | 0.771 | 0.320 | 13.44 | 10.45 | 49 | 0 |
| Chrome tab, shortcut and preview | 0.794 | 0.320 | 32.56 | 44.42 | 77 | 0 |
| Chrome tab, niri floating bar | 0.590 | 0.270 | 19.56 | 28.20 | 77 | 64 |
| GTK window, floating preview | 0.819 | 0.303 | 13.44 | 10.13 | 51 | 0 |
| Entire virtual screen, floating Save time | 1.156 | 0.530 | 17.56 | 32.43 | 42 | 0 |

The last three checks used isolated desktops and simulated input. In nested niri 26.04, the recorder moved to another workspace and the native bar handled six direct marks, six saved times and **Stop & save**. The tab was 864×756. For the other two desktop checks, Chrome captured a native GTK window and a full 1280×720 X11 display with Pointtake minimized and the Chrome controls floating. Saved times were placed in replay. Target clicks left the sample app’s controls untouched.

These figures measure synchronization against a waveform and clock. Recognition timestamps can differ by much more. Load, motion, browser version, display size and microphone hardware can affect the results.

## Checking a desktop manually

1. Open a sample with three distinct controls. Choose each share type in turn and check the actual source and microphone meter. On a screen share, verify that the preview starts hidden.
2. Keep the recorder out of the way. Press **Mark**, align if needed and point to each control while saying its name. Verify the source receives no click. Cancel a mark, then move or resize the source and check the next alignment. Try **Save time** during a general comment.
3. Stop from the bar. Confirm it disappears, Chrome stops sharing and Pointtake reaches **Replay**. Listen across each mark, compare the ring with the spoken target and check that **Use whole frame** preserves the unboxed moment. Open the local export and compare each linked picture.
4. On macOS, check Finder launch, display changes and **Next display** on matching screens. On niri, check the desktop portal, focus, automatic workspace move and its opt-out. On other desktops, close and reopen **Float controls** while recording the sample.

The manual [macOS build check](../.github/workflows/macos.yml) runs the fast checks, installs into a temporary home, starts both AppKit layouts with sample dimensions and runs the isolated Chrome checks. Real MacBook permissions and picker behavior, physical microphones, multiple physical displays and live Wayland portal sharing need hardware checks. The [original macOS patch report](https://github.com/nnexai/pointtake/issues/1) describes separate Apple Silicon tests of that version.
