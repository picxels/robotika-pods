#!/usr/bin/env bash
set -euo pipefail

# Robotika Lab Console — Universal RunPod One-Click Bootloader
# Usage in RunPod Template Start Command:
#   bash -c "curl -fsSL https://raw.githubusercontent.com/picxels/robotika-pods/main/boot.sh | bash"
# With env var:
#   ROBOTIKA_CARTRIDGE=molmo-3-3d-vision

export ROBOTIKA_CARTRIDGE="${ROBOTIKA_CARTRIDGE:-molmo-3-3d-vision}"
export ROBOTIKA_PORT="${ROBOTIKA_PORT:-7860}"
export ROBOTIKA_REPO="${ROBOTIKA_REPO:-https://github.com/picxels/robotika-pods.git}"
export ROBOTIKA_BRANCH="${ROBOTIKA_BRANCH:-main}"
export ROBOTIKA_BOOT_STATUS="/tmp/robotika_boot.json"
export ROBOTIKA_BOOT_LOG="/tmp/robotika_boot.log"

POD_DIR="/opt/robotika-pods"
mkdir -p /workspace/robotika-outputs /workspace/.cache/huggingface
export HF_HOME="${HF_HOME:-/workspace/.cache/huggingface}"

write_status() {
  local state="$1" pct="$2" step="$3" total="$4" msg="$5" eta="${6:-}"
  python3 - "$ROBOTIKA_BOOT_STATUS" "$state" "$pct" "$step" "$total" "$msg" "$eta" <<'PY'
import json, sys, pathlib
p, state, pct, step, total, msg, eta = sys.argv[1:]
pathlib.Path(p).write_text(json.dumps({
    "state": state,
    "percent": int(pct),
    "step": int(step),
    "total_steps": int(total),
    "message": msg,
    "eta": eta,
}), encoding="utf-8")
PY
}

# Start RunPod SSH helper in background if present (keeps debug SSH working without blocking)
if [ -n "${PUBLIC_KEY:-}" ] && [ -x /start.sh ]; then
  /start.sh >/tmp/runpod_start.log 2>&1 &
fi

# 1. Fetch or update robotika-pods repository
if [ ! -d "$POD_DIR/.git" ]; then
  rm -rf "$POD_DIR"
  git clone --depth 1 --branch "$ROBOTIKA_BRANCH" "$ROBOTIKA_REPO" "$POD_DIR"
else
  git -C "$POD_DIR" pull --ff-only origin "$ROBOTIKA_BRANCH" || true
fi

CARTRIDGE_DIR="$POD_DIR/cartridges/$ROBOTIKA_CARTRIDGE"
if [ ! -d "$CARTRIDGE_DIR" ]; then
  echo "ERROR: Cartridge '$ROBOTIKA_CARTRIDGE' not found in $POD_DIR/cartridges/" >&2
  exit 1
fi

write_status "booting" 8 1 3 "Starting Robotika Lab Console..." "~2 min"

# 2. Install tiny console server dependencies (fast, ~3-5s) and start UI IMMEDIATELY
pip install --no-cache-dir -q -r "$POD_DIR/console/requirements.txt"

cd "$POD_DIR/console"
uvicorn server:app --host 0.0.0.0 --port "$ROBOTIKA_PORT" --log-level warning &
SERVER_PID=$!
echo "[robotika] Lab Console live on http://0.0.0.0:${ROBOTIKA_PORT} (PID ${SERVER_PID})"

# 3. Run cartridge setup & weight download in background while UI displays live progress
(
  exec > >(tee -a "$ROBOTIKA_BOOT_LOG") 2>&1
  export ROBOTIKA_POD_DIR="$POD_DIR"
  export ROBOTIKA_CARTRIDGE_DIR="$CARTRIDGE_DIR"
  if bash "$CARTRIDGE_DIR/setup.sh"; then
    write_status "ready" 100 3 3 "Studio ready on GPU" "Ready"
    echo "[robotika] Setup complete. Studio is READY."
  else
    write_status "error" 100 2 3 "Setup encountered an error — inspect setup log below." "Error"
    echo "[robotika] ERROR: setup.sh failed."
  fi
) &

# Keep container alive with the console process
wait "$SERVER_PID"
