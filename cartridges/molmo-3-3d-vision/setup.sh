#!/usr/bin/env bash
set -euo pipefail

# Robotika Lab Cartridge Setup — Issue #039 AllenAI Molmo3-4B (Apache-2.0)
# Runs in background while Robotika Lab Console serves live setup progress on :7860.

STATUS_FILE="${ROBOTIKA_BOOT_STATUS:-/tmp/robotika_boot.json}"
CARTRIDGE_DIR="${ROBOTIKA_CARTRIDGE_DIR:-$(cd "$(dirname "$0")" && pwd)}"
SAMPLES_DIR="$CARTRIDGE_DIR/samples"
mkdir -p "$SAMPLES_DIR"

export HF_HOME="${HF_HOME:-/workspace/.cache/huggingface}"
export HF_HUB_ENABLE_HF_TRANSFER=1

update_status() {
  local pct="$1" step="$2" msg="$3" eta="${4:-}"
  python3 - "$STATUS_FILE" "$pct" "$step" "$msg" "$eta" <<'PY'
import json, pathlib, sys
p, pct, step, msg, eta = sys.argv[1:]
pathlib.Path(p).write_text(json.dumps({
    "state": "booting",
    "percent": int(pct),
    "step": int(step),
    "total_steps": 3,
    "message": msg,
    "eta": eta,
}), encoding="utf-8")
PY
}

update_status 15 1 "Installing Transformers 5.27+ & vision libraries..." "~2 min"
pip install --no-cache-dir -q -U \
  "transformers>=5.27.0" \
  accelerate \
  pillow \
  opencv-python-headless \
  av \
  huggingface_hub \
  hf_transfer

update_status 30 2 "Downloading bundled magazine preset photos..." "~90 sec"
curl -fsSL "https://raw.githubusercontent.com/ultralytics/yolov5/master/data/images/bus.jpg" \
  -o "$SAMPLES_DIR/bus.jpg" || true
curl -fsSL "https://raw.githubusercontent.com/scikit-image/scikit-image/v0.19.3/skimage/data/coffee.png" \
  -o "$SAMPLES_DIR/coffee.png" || true
curl -fsSL "https://raw.githubusercontent.com/scikit-image/scikit-image/v0.19.3/skimage/data/chelsea.png" \
  -o "$SAMPLES_DIR/chelsea.png" || true

update_status 35 2 "Downloading allenai/Molmo3-4B (19.5 GB Apache-2.0)..." "~60-90 sec"

# Download weights while reporting real GB progress to the console status file
python3 - "$STATUS_FILE" "$HF_HOME" <<'PY'
import json, os, pathlib, threading, time, sys
from huggingface_hub import snapshot_download

status_path = pathlib.Path(sys.argv[1])
hf_home = pathlib.Path(sys.argv[2])
EXPECTED_BYTES = 19.52 * (1024 ** 3)
done = threading.Event()

def dir_size(root: pathlib.Path) -> int:
    total = 0
    if not root.exists():
        return 0
    for p in root.rglob("*"):
        if p.is_file():
            try:
                total += p.stat().st_size
            except OSError:
                pass
    return total

def reporter():
    while not done.is_set():
        sz = dir_size(hf_home)
        gb = sz / (1024 ** 3)
        frac = min(0.98, sz / EXPECTED_BYTES)
        pct = int(35 + frac * 55)
        eta = "~15 sec" if frac > 0.8 else "~45 sec" if frac > 0.4 else "~90 sec"
        status_path.write_text(json.dumps({
            "state": "booting",
            "percent": pct,
            "step": 2,
            "total_steps": 3,
            "message": f"Downloading Molmo3-4B weights ({gb:.1f} / 19.5 GB)...",
            "eta": eta,
        }), encoding="utf-8")
        time.sleep(2.0)

t = threading.Thread(target=reporter, daemon=True)
t.start()
try:
    snapshot_download(
        repo_id="allenai/Molmo3-4B",
        allow_patterns=["*.json", "*.safetensors", "*.txt", "*.model", "*.py"],
    )
finally:
    done.set()
    t.join(timeout=3.0)
PY

update_status 94 3 "Verifying Molmo3-4B processor & GPU runtime..." "~10 sec"
python3 -c "import torch, transformers; print('PyTorch:', torch.__version__, 'CUDA:', torch.cuda.is_available(), 'Transformers:', transformers.__version__)"
