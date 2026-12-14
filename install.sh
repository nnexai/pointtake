#!/bin/sh
set -eu
cd "$(dirname "$0")"
app="$HOME/.local/opt/pointtake"
bin="$HOME/.local/bin"
mkdir -p "$app/web" "$bin"
for tool in python3 ffmpeg ffprobe curl; do
    command -v "$tool" >/dev/null || { echo "Install $tool first." >&2; exit 1; }
done
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

verify() {
    python3 - "$1" "$2" <<'PY'
import hashlib, sys
digest = hashlib.sha256()
with open(sys.argv[1], 'rb') as f:
    for block in iter(lambda: f.read(1024 * 1024), b''):
        digest.update(block)
if digest.hexdigest() != sys.argv[2]:
    sys.exit("SHA-256 mismatch")
PY
}

if [ ! -x "$app/whisper-cli" ]; then
    curl -fsSL --retry 3 https://codeload.github.com/ggml-org/whisper.cpp/tar.gz/refs/tags/v1.9.6 -o "$tmp/src.tgz"
    verify "$tmp/src.tgz" 7ab15dc88022d2425ad94dcffd8abbf1b6d7018089b4e48d6b40780738e0b445
    tar -xf "$tmp/src.tgz" -C "$tmp"
    cmake -S "$tmp/whisper.cpp-1.9.6" -B "$tmp/build" -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=ON -DCMAKE_BUILD_TYPE=Release
    cmake --build "$tmp/build" --target whisper-cli -j 4
    install -m 755 "$tmp/build/bin/whisper-cli" "$app/"
fi
model=ggml-small.bin
checksum=1be3a9b2063867b937e64e2ec7483364a79917e157fa98c5d94b5c1fffea987b
if [ ! -f "$app/$model" ]; then
    curl -fL --retry 3 "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/$model" -o "$tmp/$model"
    verify "$tmp/$model" "$checksum"
    install -m 644 "$tmp/$model" "$app/"
else
    verify "$app/$model" "$checksum"
fi

install -m 644 pointtake.py media.py pointer.py controls.py workspace.py "$app/"
install -m 644 web/* "$app/web/"
cat > "$bin/pointtake" <<'LAUNCH'
#!/bin/sh
export PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
if [ "${1:-}" = --mark ] || [ "${1:-}" = --mark-time ]; then
    exec /usr/bin/python3 "$HOME/.local/opt/pointtake/pointer.py" "$1"
fi
exec python3 "$HOME/.local/opt/pointtake/pointtake.py" "$@"
LAUNCH
chmod 755 "$bin/pointtake"
if [ "$(uname -s)" = Linux ]; then
    mkdir -p "$HOME/.local/share/applications"
    cat > "$HOME/.local/share/applications/pointtake.desktop" <<DESKTOP
[Desktop Entry]
Type=Application
Name=Pointtake
Comment=Record a narrated walkthrough with live marks
Exec="$bin/pointtake"
Icon=$app/web/icon.svg
Categories=AudioVideo;Recorder;
Terminal=false
DESKTOP
fi
echo "Installed. Start with $bin/pointtake"
