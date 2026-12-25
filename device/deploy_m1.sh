#!/usr/bin/env bash
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_SRC="${REPO_ROOT}/device/app"
DEVICE="${MOKU_DEVICE_HOST:-root@192.168.12.190}"
REMOTE_DIR="/maixapp/apps/moku_english"
REBUILD=0
LAUNCH=0

for arg in "$@"; do
  case "$arg" in
    --rebuild) REBUILD=1 ;;
    --launch) LAUNCH=1 ;;
    -h|--help)
      echo "Usage: $0 [--rebuild] [--launch]"
      echo "Env:   MOKU_DEVICE_HOST=root@192.168.12.190"
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 1
      ;;
  esac
done

if [[ "$REBUILD" -eq 1 || ! -f "${APP_SRC}/frames/manifest.json" || ! -f "${APP_SRC}/icon.png" ]]; then
  echo "[1/3] Building device PNG frames and launcher icon..."
  python3 "${REPO_ROOT}/assets/build_device_frames.py" --size 260 --bg '#FAF6EE'
else
  echo "[1/3] Using existing frames & icon (pass --rebuild to regenerate)."
fi

echo "[2/3] Uploading app to ${DEVICE}:${REMOTE_DIR} ..."
COPYFILE_DISABLE=1 tar -C "${APP_SRC}" -cf - app.yaml icon.png main.py state.py bridge.py frames \
  | ssh "${DEVICE}" "mkdir -p '${REMOTE_DIR}' && rm -rf '${REMOTE_DIR}/frames' && tar --warning=no-unknown-keyword -C '${REMOTE_DIR}' -xf - && chmod +x '${REMOTE_DIR}/main.py' && python3 /maixapp/apps/gen_app_info.py /maixapp/apps"

echo "[3/3] Deployed and registered in /maixapp/apps/app.info."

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
    python3 -c "from maix import app; app.switch_app(\"moku_english\")"
    if pgrep -x launcher >/dev/null 2>&1; then
      pkill -TERM -x launcher
    fi
    sleep 2.5
    ps aux | grep -E "[m]oku_english|[l]auncher" || true
  '
fi
