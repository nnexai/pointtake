"""Optional Linux comparison on public samples only. See docs/asr.md."""
import hashlib
import json
import re
import statistics
import subprocess as sp
import sys
import tarfile
import time
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import media

UI = {
    "en_us": [
        "Save the changes before closing the window.",
        "Cancel this upload and return to the dashboard.",
        "Open the settings menu in the sidebar.",
        "Search for a file using the keyboard shortcut.",
        "Export the recording as a video.",
        "Drag this slider to adjust the volume.",
        "Select the checkbox next to notifications.",
        "Copy the link to the clipboard.",
        "Refresh this page in the browser.",
        "Click the dropdown to change the language.",
        "Move the cursor over the preview.",
        "Delete the duplicate entry from the list.",
    ],
    "de_de": [
        "Speichern Sie die Änderungen vor dem Schließen.",
        "Abbrechen soll den Upload sofort stoppen.",
        "Öffnen Sie die Einstellungen in der Seitenleiste.",
        "Suchen Sie die Datei mit dem Tastenkürzel.",
        "Exportieren Sie die Aufnahme als Video.",
        "Verschieben Sie den Regler für die Lautstärke.",
        "Aktivieren Sie das Kontrollkästchen für Benachrichtigungen.",
        "Kopieren Sie den Link in die Zwischenablage.",
        "Aktualisieren Sie die Seite im Browser.",
        "Klicken Sie auf das Menü für die Sprache.",
        "Bewegen Sie den Mauszeiger über die Vorschau.",
        "Löschen Sie den doppelten Eintrag aus der Liste.",
    ],
}


def words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def edits(ref, hyp):
    previous = list(range(len(hyp) + 1))
    for i, a in enumerate(ref, 1):
        row = [i]
        for j, b in enumerate(hyp, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j-1] + (a != b)))
        previous = row
    return previous[-1]


def pcm(wav):
    return sp.check_output(["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1",
                            "-ar", "16000", "-f", "s16le", "-"], input=wav)


def samples(source):
    for lang, phrases in UI.items():
        labels = {row[1]: row[2] for row in (line.split("\t") for line in
                  (source / (lang + ".tsv")).read_text().splitlines())}
        texts, audio = [], bytearray()
        with tarfile.open(source / (lang + ".tgz"), mode="r|gz") as archive:
            for member in archive:
                if member.isfile() and member.name.endswith(".wav"):
                    texts.append(labels[Path(member.name).name])
                    audio.extend(pcm(archive.extractfile(member).read()))
                    if len(texts) == 12:
                        break
        assert len(texts) == 12
        yield lang + "-read", audio, " ".join(texts), []
        audio = bytearray(32000 * 6 * len(phrases))
        cues = []
        for i, phrase in enumerate(phrases):
            sound = pcm(sp.check_output(["espeak-ng", "--stdout", "-s", "150", "-v",
                                         lang.replace("_", "-"), phrase]))
            start = 1000 + i * 6000
            assert len(sound) < 5 * 32000
            audio[start * 32:start * 32 + len(sound)] = sound
            cues.append((start, words(phrase)[0]))
        yield lang + "-ui", audio, " ".join(phrases), cues
    yield "silence", bytes(12 * 32000), "", []


def score(rows, reference, cues):
    ref = words(reference)
    hyp = words(" ".join(row["text"] for row in rows))
    if not ref:
        return dict(rows=len(rows), words=len(hyp))
    result = dict(errors=edits(ref, hyp), words=len(ref))
    if cues:
        marks = [dict(ms=t) for t, _ in cues]
        media.link_marks(rows, marks)
        hits, gaps = 0, []
        for mark, (t, target) in zip(marks, cues):
            if "segment" in mark:
                row = rows[mark["segment"] - 1]
                hits += target in words(row["text"])
            if rows:
                gaps.append(min(abs(r["start_ms"] - t) for r in rows))
        result.update(targets=hits, linked=sum("segment" in m for m in marks),
                      median_ms=statistics.median(gaps) if gaps else None, max_ms=max(gaps, default=None))
    return result


def compare(source, app, turbo, opt):
    files = {
        app / "ggml-small.bin": "1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b",
        turbo: "394221709cd5ad1f40c46e6031ca61bce88931e6e088c188294c6d5a55ffa7e2",
        source / "de_de.tgz": "8f3cf0d7e60295abbba588af7bc77b83d1773f5e6599a81b95062bf0ecc51d72",
        source / "en_us.tgz": "dcc0bb5f7443fe525a755bf196262257a1c40588c6c33627344a5d4fb83a2444",
        source / "de_de.tsv": "82fab72c58a347345675c238f2492bb997105a4ab45d69e2a2b34ed29082fa97",
        source / "en_us.tsv": "74c046239374deeb60fa63f258f907388093a32bcaa3140965f70ef05c79f7ca",
    }
    for path, digest in files.items():
        with path.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError(f"Unexpected benchmark input: {path.name}")
    with TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        wav = tmp / "audio.wav"
        for label, audio, text, cues in samples(source):
            with wave.open(str(wav), "wb") as w:
                w.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                w.writeframes(audio)
            for name, model in [("small", app / "ggml-small.bin"), ("turbo", turbo), ("parakeet", None)]:
                if model:
                    command = [app / "whisper-cli", "-m", model, "-l", "auto", "-ml", "56",
                               "-sow", "-oj", "-of", tmp / name, "-f", wav]
                else:
                    command = [opt / "env/bin/python", "-I", opt / "parakeet.py", wav]
                start = time.monotonic()
                raw = media.run("/usr/bin/time", "-f", "%M", "-o", tmp / "rss", *command)
                elapsed = time.monotonic() - start
                if model:
                    transcription = json.loads((tmp / (name + ".json")).read_text())["transcription"]
                    rows = [dict(start_ms=r["offsets"]["from"], end_ms=r["offsets"]["to"],
                                 marks=[], text=r["text"]) for r in transcription if r["text"].strip()]
                else:
                    rows = json.loads(raw)
                print(label, name, round(len(audio) / 32000, 3), round(elapsed, 3),
                      int((tmp / "rss").read_text()), score(rows, text, cues), flush=True)


if __name__ == "__main__":
    compare(*map(Path, sys.argv[1:]))
