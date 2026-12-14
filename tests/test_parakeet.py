import hashlib
import io
import json
import subprocess
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

import media
import parakeet


class ParakeetTests(unittest.TestCase):
    def test_long_audio_keeps_clock_and_samples(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("Run in optional Parakeet environment")
        source = np.full(65 * 16000, 123, dtype="<i2")
        source[54 * 16000:54 * 16000 + 3200] = 0
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            w.writeframes(source.tobytes())
        buffer.seek(0)
        with wave.open(buffer) as wav:
            parts = list(parakeet.chunks(wav))
        self.assertEqual([start for start, _ in parts], [0, 54100])
        np.testing.assert_array_equal(np.concatenate([a for _, a in parts]) * 32768, source)

    def test_piece_times_and_pause_across_chunk_offset(self):
        result = SimpleNamespace(tokens=[" Spe", "ichern", " Sie", " jetzt", "."],
                                 timestamps=[0, .24, .4, 1.6, 2],
                                 end_timestamps=[.24, .4, .64, 2, 2.1])
        rows = parakeet.segments(result, 50100, 52150)
        self.assertEqual(rows, [
            dict(start_ms=50100, end_ms=50740, text="Speichern Sie", marks=[]),
            dict(start_ms=51700, end_ms=52150, text="jetzt.", marks=[]),
        ])
        media.link_marks(rows, [{"ms": 51600}])
        self.assertEqual(rows[1]["marks"], [1])

    def test_model_integrity(self):
        with TemporaryDirectory() as tmp, patch.object(
                parakeet, "FILES", {"config": hashlib.sha256(b"ok").hexdigest()}):
            folder = Path(tmp)
            with self.assertRaises(ValueError):
                parakeet.check_model(folder)
            (folder / "config").write_bytes(b"ok")
            if hasattr(hashlib, "file_digest"):
                parakeet.check_model(folder)
                (folder / "config").write_bytes(b"corrupt")
                with self.assertRaises(ValueError):
                    parakeet.check_model(folder)

    @patch.dict("os.environ", POINTTAKE_PARAKEET="/engine")
    @patch("media.ffmpeg")
    def test_silence_is_a_valid_result(self, ffmpeg):
        with patch("media.run", return_value=b"[]") as run:
            self.assertEqual(media.transcribe("video", Path("/temp"), "parakeet"), ([], "parakeet"))
            run.assert_called_once_with(Path("/engine/env/bin/python"), "-I",
                                        Path("/engine/parakeet.py"), Path("/temp/audio.wav"))

    @patch("media.ffmpeg")
    def test_fallback_and_default(self, ffmpeg):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "speech.json").write_text(json.dumps({"transcription": [
                {"offsets": {"from": 10, "to": 20}, "text": " Example"}]}))
            for output in [None, FileNotFoundError(), subprocess.CalledProcessError(1, "python"),
                           b"bad", b"[{}]"]:
                with patch("media.run", side_effect=[output, None]) as run:
                    self.assertEqual(media.transcribe("video", folder, "parakeet" if output else "small"),
                                     ([dict(start_ms=10, end_ms=20, text="Example", marks=[])], "small"))
                    self.assertEqual(run.call_count, 1 if output is None else 2)
                    self.assertEqual(run.call_args.args[0], media.APP / "whisper-cli")

    @patch.dict("os.environ", POINTTAKE_PARAKEET="")
    def test_installed_choices_and_default(self):
        with TemporaryDirectory() as tmp, patch.object(media, "APP", Path(tmp) / "app"):
            media.APP.mkdir()
            self.assertEqual(media.engines()["choices"], {"small": "Whisper small"})
            worker = media.parakeet_root()
            (worker / "env/bin").mkdir(parents=True)
            (worker / "env/bin/python").touch()
            (worker / "parakeet.py").touch()
            (media.APP / media.TURBO).touch()
            self.assertEqual(set(media.engines()["choices"]), {"small", "turbo", "parakeet"})
            self.assertEqual(media.engines()["default"], "small")
            with patch.dict("os.environ", POINTTAKE_PARAKEET=str(worker)):
                self.assertEqual(media.engines()["default"], "parakeet")

    @patch("media.ffmpeg")
    @patch("media.whisper", return_value=[])
    def test_turbo_integrity_and_fallback(self, whisper, ffmpeg):
        with TemporaryDirectory() as tmp, patch.object(media, "APP", Path(tmp)):
            (media.APP / media.TURBO).write_bytes(b"sample")
            self.assertEqual(media.transcribe("video", media.APP, "turbo"), ([], "small"))
            self.assertEqual(whisper.call_args.args[-1].name, "ggml-small.bin")
            with patch.object(media, "TURBO_SHA256", hashlib.sha256(b"sample").hexdigest()):
                self.assertEqual(media.transcribe("video", media.APP, "turbo"), ([], "turbo"))
                self.assertEqual(whisper.call_args.args[-1].name, media.TURBO)
