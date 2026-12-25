#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_SRC="${REPO_ROOT}/device/app"
HARNESS_SRC="${REPO_ROOT}/device/harness"
DEVICE="${MOKU_DEVICE_HOST:-root@192.168.12.190}"
REMOTE_DIR="/maixapp/apps/moku_english"
REMOTE_CFG_DIR="/root/.config/moku_english"

SERVER_URL=""
AUTH_TOKEN=""
VOLUME="auto"
REBUILD=0
LAUNCH=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --server-url) SERVER_URL="$2"; shift 2 ;;
    --auth-token) AUTH_TOKEN="$2"; shift 2 ;;
    --volume) VOLUME="$2"; shift 2 ;;
    --rebuild) REBUILD=1; shift ;;
    --launch) LAUNCH=1; shift ;;
    -h|--help)
      echo "Usage: $0 [--server-url URL] [--auth-token TOKEN] [--volume auto|0-100] [--rebuild] [--launch]"
      echo "Env:   MOKU_DEVICE_HOST=root@192.168.12.190"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      exit 1
      ;;
  esac
done

if [[ -z "$SERVER_URL" ]]; then
  LOCAL_IP="$(python3 -c '
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    s.connect(("192.168.12.190", 80))
    print(s.getsockname()[0])
except Exception:
    print("127.0.0.1")
finally:
    s.close()
')"
  SERVER_URL="http://${LOCAL_IP}:18790"
fi

if [[ "$REBUILD" -eq 1 || ! -f "${APP_SRC}/frames/manifest.json" || ! -f "${APP_SRC}/icon.png" ]]; then
  echo "[1/4] Building device PNG frames and launcher icon..."
  python3 "${REPO_ROOT}/assets/build_device_frames.py" --size 260 --bg '#FAF6EE'
else
  echo "[1/4] Using existing frames & icon (pass --rebuild to regenerate)."
fi

echo "[2/4] Uploading app + 3D engine + harness suite to ${DEVICE}:${REMOTE_DIR} ..."
COPYFILE_DISABLE=1 tar -C "${APP_SRC}" -cf - app.yaml icon.png main.py state.py bridge.py server_client.py o5_runner.py vision_snapshot.py moku3d_view.py moku3d/moku_rig.h moku3d/moku3d_engine.cpp frames \
  | ssh "${DEVICE}" "mkdir -p '${REMOTE_DIR}/harness' '${REMOTE_DIR}/moku3d' && rm -rf '${REMOTE_DIR}/frames' && tar --warning=no-unknown-keyword -C '${REMOTE_DIR}' -xf - && chmod +x '${REMOTE_DIR}/main.py'"

COPYFILE_DISABLE=1 tar -C "${HARNESS_SRC}" -cf - task_prompt.txt tools.template.json apply_config.py moku_camera_feeder.py \
  | ssh "${DEVICE}" "tar --warning=no-unknown-keyword -C '${REMOTE_DIR}/harness' -xf - && chmod +x '${REMOTE_DIR}/harness/apply_config.py' '${REMOTE_DIR}/harness/moku_camera_feeder.py'"

echo "[2.5/4] Compiling native libmoku3d.so on ${DEVICE} ..."
ssh "${DEVICE}" "g++ -O3 -std=c++17 -shared -fPIC '${REMOTE_DIR}/moku3d/moku3d_engine.cpp' -o '${REMOTE_DIR}/moku3d/libmoku3d.so' -lm && ls -lh '${REMOTE_DIR}/moku3d/libmoku3d.so'"

echo "[3/4] Writing device config & merging O5 Harness config (server=${SERVER_URL}, volume=${VOLUME}) ..."
ssh "${DEVICE}" "SERVER_URL='${SERVER_URL}' AUTH_TOKEN='${AUTH_TOKEN}' VOLUME='${VOLUME}' REMOTE_DIR='${REMOTE_DIR}' REMOTE_CFG_DIR='${REMOTE_CFG_DIR}' bash -s" <<'EOF'
set -euo pipefail
mkdir -p "${REMOTE_CFG_DIR}"
python3 - <<'PY'
import json, os
from pathlib import Path
cfg_dir = Path(os.environ["REMOTE_CFG_DIR"])
cfg_path = cfg_dir / "device_config.json"
payload = {
    "server_url": os.environ["SERVER_URL"],
    "auth_token": os.environ["AUTH_TOKEN"],
    "o5_config_path": str(cfg_dir / "o5_moku_config.json"),
}
tmp = cfg_path.with_suffix(".tmp")
tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
os.chmod(tmp, 0o600)
os.replace(tmp, cfg_path)
print(f"[OK] wrote {cfg_path} (server_url={payload['server_url']})")
PY
python3 "${REMOTE_DIR}/harness/apply_config.py" \
  --out "${REMOTE_CFG_DIR}/o5_moku_config.json" \
  --volume "${VOLUME}" \
  --camera-feeder "${REMOTE_DIR}/harness/moku_camera_feeder.py"
python3 /maixapp/apps/gen_app_info.py /maixapp/apps
EOF

echo "[4/4] Deployed and registered in /maixapp/apps/app.info."

if [[ "$LAUNCH" -eq 1 ]]; then
  echo "[launch] Switching MaixCAM2 Launcher to moku_english ..."
  ssh "${DEVICE}" '
    set -e
    old_pids="$(pgrep -f "[/]maixapp/apps/moku_english/main.py" || true)"
    if [ -n "$old_pids" ]; then
      kill -TERM $old_pids 2>/dev/null || true
      for _ in 1 2 3 4 5 6; do
        sleep 0.5
        if ! pgrep -f "[/]maixapp/apps/moku_english/main.py" >/dev/null 2>&1; then
          break
        fi
      done
    fi
    if ! pgrep -x launcher_daemon >/dev/null 2>&1; then
      systemctl start launcher.service
      sleep 2
    fi
    python3 -c "from maix import app; app.switch_app(\"moku_english\")"
    if pgrep -x launcher >/dev/null 2>&1; then
      pkill -TERM -x launcher
    fi
    sleep 2.5
    ps aux | grep -E "[m]oku_english|[l]auncher" || true
  '
fi
