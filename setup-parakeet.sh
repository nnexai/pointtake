#!/bin/sh
# Pinned CPython 3.12 wheels for x86-64 Linux. No model repository code.
set -eu
umask 077
cd "$(dirname "$0")"
dir=${1:?Pass an absolute destination outside the checkout}
case "$dir" in /*) ;; *) echo "Use an absolute path" >&2; exit 1 ;; esac
if [ -e "$dir/env" ] || [ -e "$dir/parakeet.py" ]; then
    echo "Choose a fresh destination" >&2
    exit 1
fi
mkdir -p "$dir"
uv venv --python 3.12 "$dir/env"
python="$dir/env/bin/python"
uv pip install --python "$python" --only-binary=:all: --require-hashes -r - <<'EOF'
flatbuffers==26.12.11 --hash=sha256:d66fbef33012bcb895eed8254f91ced8c3d5ef4ed6019ae3fe96195edd53e6b3
numpy==2.5.5 --hash=sha256:704d819265e5d1064d932968e9ee85fff2103ccc78c05b878c06943ba27b8507
onnx-asr==0.13.0 --hash=sha256:086b6b8caf6986e23d80a992dec4066e4427df315345a0bb0f342002861141cd
onnxruntime==1.32.0 --hash=sha256:99e1074c4b2197accd5073052a465361be17b89c093b8ffb6e6bd8f986c52df8
packaging==26.4 --hash=sha256:81383611a09c1bc0b08b76e0fd5829d7c6824c65b27a6aee339da133f4233ea2
protobuf==7.37.0 --hash=sha256:b711b8fea9ed92527a2239b1fc22b6f70a05ef1d58ff602d4698e35f10b271c7
EOF
"$python" -B - <<'PY'
from pathlib import Path
import subprocess
import sys
from parakeet import FILES, REVISION, check_model

model = Path(sys.prefix).parent / "model"
model.mkdir(exist_ok=True)
for name in FILES:
    if not (model / name).exists():
        url = f"https://huggingface.co/istupakov/parakeet-tdt-0.6b-v3-onnx/resolve/{REVISION}/{name}"
        subprocess.run(["curl", "-q", "-fsSL", "--retry", "3", url, "-o", model / name], check=True)
check_model(model)
PY
install -m 600 parakeet.py "$dir/"
