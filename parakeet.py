"""Optional Pointtake worker. Run with the isolated environment from setup-parakeet.sh."""
import hashlib
import json
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REVISION = "36f28a2de19134f6ff12d6fe9da639041b92ae7f"
FILES = {
    "config.json": "7bca5613d27a6afbd685bc7fed04a216e75370c5e62db1d14dbd97bbdc8b29cd",
    "decoder_joint-model.int8.onnx": "eea7483ee3d1a30375daedc8ed83e3960c91b098812127a0d99d1c8977667a70",
    "encoder-model.int8.onnx": "6139d2fa7e1b086097b277c7149725edbab89cc7c7ae64b23c741be4055aff09",
    "nemo128.onnx": "a9fde1486ebfcc08f328d75ad4610c67835fea58c73ba57e3209a6f6cf019e9f",
    "vocab.txt": "d58544679ea4bc6ac563d1f545eb7d474bd6cfa467f0a6e2c1dc1c7d37e3c35d",
}


def check_model(folder):
    if {p.name for p in folder.iterdir()} != FILES.keys():
        raise ValueError("Unexpected model files")
    for name, digest in FILES.items():
        with (folder / name).open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Parakeet checksum mismatch")


def segments(result, offset, limit):
    """Group subwords by pauses and sentence boundaries. Times are local to a chunk."""
    rows = []
    for token, start, end in zip(result.tokens, result.timestamps, result.end_timestamps, strict=True):
        start = min(limit, offset + round(start * 1000))
        end = min(limit, max(start + 1, offset + round(end * 1000)))
        if not rows or (token.startswith(" ") and (
                start - rows[-1]["end_ms"] >= 500 or rows[-1]["text"].endswith((".", "!", "?"))
                or len(rows[-1]["text"]) + len(token) > 56)):
            rows.append(dict(start_ms=start, end_ms=end, text="", marks=[]))
        rows[-1]["text"] += token
        rows[-1]["end_ms"] = end
    for row in rows:
        row["text"] = row["text"].strip()
    return [row for row in rows if row["text"]]


def chunks(wav):
    """Bound attention memory. Prefer a quiet 200 ms interval in the last ten seconds."""
    import numpy as np

    rate = 16000
    while wav.tell() < wav.getnframes():
        pos = wav.tell()
        audio = np.frombuffer(wav.readframes(60 * rate), dtype="<i2").astype(np.float32) / 32768
        if wav.tell() < wav.getnframes():
            windows = audio[-10 * rate:].reshape(50, -1)
            quiet = np.argmin(np.sum(windows ** 2, axis=1))
            length = 50 * rate + int(quiet) * 3200 + 1600
            audio = audio[:length]
            wav.setpos(pos + length)
        yield pos // 16, audio


def transcribe(path):
    check_model(ROOT / "model")
    import onnx_asr
    import onnxruntime as rt

    rt.disable_telemetry_events()
    options = rt.SessionOptions()
    options.intra_op_num_threads = 4
    options.inter_op_num_threads = 1
    model = onnx_asr.load_model(path=ROOT / "model", quantization="int8",
                                sess_options=options, providers=["CPUExecutionProvider"])
    recognizer = model.with_timestamps()
    rows = []
    with wave.open(str(path)) as wav:
        if wav.getparams()[:3] != (1, 2, 16000):
            raise ValueError("Expected 16 kHz mono PCM16")
        for offset, audio in chunks(wav):
            if audio.any():
                result = recognizer.recognize(audio, sample_rate=16000)
                rows.extend(segments(result, offset, offset + len(audio) // 16))
    return rows


if __name__ == "__main__":
    print(json.dumps(transcribe(sys.argv[1])))
