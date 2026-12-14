"""Install the optional quantized Whisper Turbo model beside Whisper small."""
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from media import TURBO, verify_turbo


def main():
    app = Path.home() / ".local/opt/pointtake"
    if not (app / "whisper-cli").is_file():
        raise SystemExit("Install Pointtake first.")
    target = app / TURBO
    if not target.exists():
        revision = "5359861c739e955e79d9a303bcbc70fb988958b1"
        url = f"https://huggingface.co/ggerganov/whisper.cpp/resolve/{revision}/{TURBO}"
        with TemporaryDirectory(dir=app) as folder:
            download = Path(folder) / TURBO
            subprocess.run(["curl", "-q", "-fL", "--retry", "3", url, "-o", download], check=True)
            verify_turbo(download)
            target.hardlink_to(download)
    else:
        verify_turbo(target)
    print("Whisper Turbo is ready. Select it before exporting a recording.")


if __name__ == "__main__":
    main()
