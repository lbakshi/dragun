#!/bin/bash
set -euo pipefail

# Explicit operation targets keep the private model server on loopback.
: "${DRAGUN_BIND_HOST:?Set the local interface address for the board}"
: "${DRAGUN_BOARD_HOST:?Set the address the board should use to reach this Mac}"
: "${DRAGUN_DEVICE_ID:?Set the board Wi-Fi MAC address}"
: "${DRAGUN_BRIDGE_PORT:?Set a bridge port}"
: "${DRAGUN_HTTP_PORT:?Set a provisioning port}"
: "${DRAGUN_MODEL_PORT:?Set a localhost model port}"
: "${DRAGUN_CAMERA_MODE:?Set mcp or off}"
: "${DRAGUN_CAMERA_INTERVAL:?Set the camera interval in seconds}"
: "${DRAGUN_BRIDGE_TOKEN:?Set a device bearer token}"
: "${DRAGUN_OPUS_LIBRARY:?Set the absolute libopus path}"
script_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)
experiment_dir=$(cd -- "$script_dir/.." && pwd -P)
runtime=/private/tmp/dragun-minicpm-omni
model=/private/tmp/dragun-minicpm-model/MiniCPM-o-4_5-Q4_K_M.gguf
run_dir=/private/tmp/dragun-minicpm-services
[[ -x "$runtime/build/bin/llama-omni-server" && -f "$model" ]] || { echo 'Runtime or model not found' >&2; exit 1; }
mkdir -p "$run_dir/tmp"
cleanup() {
  trap - EXIT INT TERM
  [[ -z "${bridge_pid:-}" ]] || kill "$bridge_pid" 2>/dev/null || true
  [[ -z "${model_pid:-}" ]] || kill "$model_pid" 2>/dev/null || true
  wait 2>/dev/null || true
}
trap cleanup EXIT INT TERM
cd -- "$runtime"
TMPDIR="$run_dir/tmp" "$runtime/build/bin/llama-omni-server" --host 127.0.0.1 --port "$DRAGUN_MODEL_PORT" --model "$model" -ngl 99 --ctx-size 4096 &
model_pid=$!
ready=false
for _ in {1..60}; do
  if ! kill -0 "$model_pid" 2>/dev/null; then
    echo 'Model server exited before becoming ready' >&2
    exit 1
  fi
  if curl -fsS --max-time 1 "http://127.0.0.1:$DRAGUN_MODEL_PORT/health" >/dev/null 2>&1; then
    ready=true
    break
  fi
  sleep 1
done
if [[ "$ready" != true ]]; then
  echo 'Model server did not become ready' >&2
  exit 1
fi
python3 "$experiment_dir/bridge/gateway.py" --host "$DRAGUN_BIND_HOST" --port "$DRAGUN_BRIDGE_PORT" \
  --http-port "$DRAGUN_HTTP_PORT" --advertise-host "$DRAGUN_BOARD_HOST" --device-id "$DRAGUN_DEVICE_ID" \
  --camera "$DRAGUN_CAMERA_MODE" --camera-interval "$DRAGUN_CAMERA_INTERVAL" \
  --model "ws://127.0.0.1:$DRAGUN_MODEL_PORT/backend" --token-env DRAGUN_BRIDGE_TOKEN \
  --opus-library "$DRAGUN_OPUS_LIBRARY" &
bridge_pid=$!
wait "$bridge_pid"
