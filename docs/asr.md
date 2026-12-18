# Offline speech comparison

**Use small by default** for general walkthroughs. It had a much lower English read-speech error rate than Parakeet on these samples and uses about half the memory. **Try Parakeet** for fast German or English UI feedback when timing matters. It matched all 24 synthetic UI targets. Recognition alone was about three times as fast as small, and a full example export took about half as long. Review the transcript carefully, especially for quiet or changing speakers. Turbo scored best on German but needed about five times as long as small and had larger German cue errors.

## Optional setup

Whisper small remains the default. On x86-64 Linux with glibc 2.28+ and [uv](https://docs.astral.sh/uv/), install Pointtake as usual and run the following from the source directory. Use a fresh private destination outside the checkout. Setup requires internet access and may install CPython 3.12 through uv.

```sh
engine="$HOME/.local/opt/pointtake-parakeet"
./setup-parakeet.sh "$engine"
~/.local/bin/pointtake
```

For Whisper large-v3-turbo Q5_0, run `python3 setup-turbo.py` after installing Pointtake. This adds a 574 MB model with a pinned SHA-256 digest. It works independently of Parakeet.

## Transcribe in replay

Choose a **Model**, then **Transcribe** or **Retranscribe**. Reopen the recording after installing a model. Opening a recording with saved text selects its model when available. The picker applies to the next recognition run. The saved model beside it identifies the text you can read, seek and copy now. For example, selecting Turbo while reading a Whisper small transcript still exports the small result until you retranscribe.

Transcription needs audio and FFmpeg. It does not read mark positions or generate screenshots. One local recognition or export job runs at a time. Playback stays available. If another window saves a result first, review the refreshed result before retrying. Keep the server running. If you reopen Pointtake during a job, select the recording again after it finishes.

If an optional model fails to load, verify or decode, Pointtake tries Whisper small locally. Replay identifies the fallback. New transcript and timeline files record both `requested_engine` and `engine`. New timelines also identify the saved `transcript_version` used for export, with zero for text from a legacy export. An initial result with no speech is valid. Empty results cannot displace existing speech. On failure check free space, FFmpeg and the installed models, then retry. Each successful run saves a new numbered JSON file with millisecond intervals and text. Older copies stay in the recording folder.

**Export locally** recognizes speech only when there is no saved transcript. Even if frame generation fails, successful recognition is saved for the retry. Existing export timelines supply speech for older recordings without requiring a model run. **Export again** rebuilds mark links from the saved speech and creates a new set of images. Retranscription alone leaves every export unchanged.

For a custom Parakeet installation, start a new server with `POINTTAKE_PARAKEET` set to the trusted absolute directory containing the worker. This makes Parakeet the initial selection. Reopening an existing server retains its environment.

The installer pins wheel hashes and downloads only data files from [Ilya Stupakov's ONNX conversion](https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/tree/36f28a2de19134f6ff12d6fe9da639041b92ae7f) of [NVIDIA Parakeet TDT 0.6B v3](https://huggingface.co/nvidia/parakeet-tdt-0.6b-v3). The weights are [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Preserve attribution and identify modifications if redistributing them. ONNX Runtime and onnx-asr are MIT licensed. No Hub client or repository Python code is needed. The worker rechecks all model hashes before each recognition run and disables runtime telemetry. The optional environment adds about 136 MB plus 671 MB of model files, excluding Python and download caches. This setup targets CPU inference and 25 European languages. macOS, ARM, GPU execution and other Python versions are untested. The [Whisper conversions](https://huggingface.co/ggerganov/whisper.cpp) and whisper.cpp use MIT licenses. Both Whisper variants run with the existing CLI and offer broader language coverage.

## Results on Linux

These comparisons predate the optional Silero voice activity detector. The current installer verifies the small `ggml-silero-v6.2.0.bin` model. When available, Whisper uses it to skip long pauses while preserving speech times. If the detector is unavailable or the local Whisper CLI lacks support, Pointtake can still use Whisper directly. The [walkthrough checks](checks.md) cover the current setup.

Small and turbo are the multilingual whisper.cpp small and large-v3-turbo Q5_0 models. Parakeet is TDT 0.6B v3 INT8 via onnx-asr. All ran with networking disabled. Columns give WER on human-read speech (English 265 words, German 294) and synthetic UI commands (English 81, German 82).

| Engine | English read | German read | English UI | German UI | RTF | Peak RSS (MiB) | Model MB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Small | 9.1% | 7.5% | 2.5% | 29.3% | 0.158 | 865 | 488 |
| Turbo | 9.1% | 3.4% | 2.5% | 0.0% | 0.783 | 925 | 574 |
| Parakeet | 44.2% | 5.8% | 2.5% | 2.4% | 0.055 | 1,654 | 671 |

| Engine | Correct links EN / DE (of 12 each) | Median start error EN / DE (ms) | Max error EN / DE (ms) | Words on silence |
| --- | ---: | ---: | ---: | ---: |
| Small | 12 / 10 | 1,000 / 0 | 1,000 / 1,000 | 1 |
| Turbo | 12 / 12 | 390 / 1,200 | 1,000 / 1,200 | 2 |
| Parakeet | 12 / 12 | 280 / 280 | 360 / 300 | 0 |

All engines linked every cue to some row. The Parakeet worker skips all-zero chunks before inference. The silence test says little about background noise.

## Full export in Pointtake

A 59.94-second Chrome tab recording with a synthetic microphone used 0.758 MB/min. The table shows elapsed time from the browser’s export action through local transcription, linking and screenshot generation on copies of the same sample. Each export used 0.317 MB.

| Selection | Time | Correct speech links |
| --- | ---: | ---: |
| Whisper small | 10.86 s | 12/12 |
| Parakeet v3 | 5.33 s | 12/12 |
| Whisper Turbo | 53.08 s | 12/12 |
| Turbo with simulated failure, falling back to small | 11.37 s | 12/12 |

The worst mark-to-speech difference was 17.44 ms. During playback the ring appeared within 20.02 ms of the sound cue. Replay and export showed identical frames, within 27 ms of the visual clock at each click. These figures measure capture and replay synchronization. Transcript start times can differ by much more, as the cue test above shows.

## Method

The comparison uses four CPU threads per engine, automatic language detection and one fresh process per file. It uses the installed whisper.cpp settings, including word splitting at 56 characters. The Parakeet worker groups subwords using sentence endings, pauses of at least 500 ms and a soft 56-character limit. It decodes at most 60 seconds at once and cuts at the quietest 200 ms window in the final ten seconds. A cut can interrupt a word in continuous speech.

- **Read speech** uses the first 12 WAV members in archive order per language from the test split of [Google FLEURS](https://huggingface.co/datasets/google/fleurs) (Conneau et al., CC BY 4.0). Each language is concatenated at 16 kHz mono PCM16 without added pauses. Reference text comes from the raw transcription column. Volume and speakers change abruptly between clips.
- **UI speech** uses 12 eSpeak NG 1.52.0 commands per language at 150 words per minute. Each six-second slot includes a mark at the one-second speech cue. Targets are distinct first words. The link score requires that exact normalized word in the linked row. Nearest segment start error measures absolute distance to the cue independently of link correctness. It includes any synthesizer lead-in.
- **WER** divides word-level Levenshtein edits by reference words after Unicode case folding and splitting on punctuation, underscores and whitespace. No special treatment for numerals, contractions or German compounds. A separate 12-second digital zero input checks false positives.
- **Resources** include startup, model loading and worker validation. Real-time factor (RTF) is total recognition wall time divided by total audio duration across the four speech files. Peak RSS is the largest GNU time measurement for an individual engine process. Excludes media extraction, screenshot generation and sample preparation. File caches may be warm. This is a small single run, with no uncertainty estimates or claims about normal microphone conditions.

## Reproduce

Use the installed CLI and model, the optional environment above, Python 3.12+, GNU time, eSpeak NG, FFmpeg and util-linux. The commands below fetch only public test inputs and a second Whisper model. Keep the temporary directory private and outside the checkout. The compressed prefixes suffice for the first 12 complete files. Run the benchmark offline with user and network namespaces enabled.

```sh
umask 077
samples=$(mktemp -d)
base=https://huggingface.co/datasets/google/fleurs/resolve/70bb2e84b976b7e960aa89f1c648e09c59f894dd/data
for lang in en_us de_de; do
    curl -fsSL "$base/$lang/test.tsv" -o "$samples/$lang.tsv"
    curl -fsSL -r 0-16777215 "$base/$lang/audio/test.tar.gz" -o "$samples/$lang.tgz"
done
turbo="$samples/ggml-large-v3-turbo-q5_0.bin"
curl -fsSL https://huggingface.co/ggerganov/whisper.cpp/resolve/5359861c739e955e79d9a303bcbc70fb988958b1/ggml-large-v3-turbo-q5_0.bin -o "$turbo"
TMPDIR="$samples" POINTTAKE_HOME="$samples/library" \
    flock "$HOME/.cache/pointtake-qa.lock" unshare -Urn python3 tests/benchmark_asr.py \
    "$samples" "$HOME/.local/opt/pointtake" "$turbo" "$engine"
```

Each line gives sample, engine, audio seconds, recognition seconds, peak KiB and scores. The benchmark checks SHA-256 digests for the sample inputs and both Whisper models. Remove the temporary samples after testing. For the browser workflow, follow the [test instructions](checks.md) with `POINTTAKE_TEST_ENGINE=parakeet` or `POINTTAKE_TEST_ENGINE=turbo` to require that engine without fallback.
