#!/bin/bash
set -euo pipefail

# This only manages the temporary experiment created in this chat.
runtime=/private/tmp/dragun-minicpm-omni
model=/private/tmp/dragun-minicpm-model
output=/private/tmp/dragun-minicpm-output
firmware=/private/tmp/dragun-xiaozhi-esp32
firmware_image=/private/tmp/dragun-xiaozhi-firmware
services=/private/tmp/dragun-minicpm-services
uv_cache=/private/tmp/dragun-uv-cache
nvs_tools=/private/tmp/dragun-nvs-tools
idf=/private/tmp/dragun-esp-idf
idf_tools=/private/tmp/dragun-esp-idf-tools
backup=/private/tmp/dragun-board-backup
server="$runtime/build/bin/llama-omni-server"
script_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)
experiment_dir=$(cd -- "$script_dir/.." && pwd -P)
checkout_root=$(cd -- "$experiment_dir/../../.." && pwd -P)
gateway="$experiment_dir/bridge/gateway.py"
# A bridge started before the experiment was moved keeps its original argv.
previous_gateway="$checkout_root/engineering/inference/minicpm-omni/gateway.py"

if [[ $# -lt 1 || ( "$1" != --dry-run && "$1" != --remove && "$1" != --remove-backup ) || ( $# != 1 && $# != 3 ) ]]; then
  echo "Usage: $0 --dry-run|--remove [--gateway-path /absolute/path/to/gateway.py] | --remove-backup" >&2
  exit 2
fi
extra_gateway=''
if [[ $# == 3 ]]; then
  if [[ "$1" == --remove-backup || "$2" != --gateway-path || "$3" != /* || "$3" == *[[:space:]]* ]]; then
    echo 'Use --gateway-path with an absolute path without spaces, only for dry-run or remove.' >&2
    exit 2
  fi
  extra_gateway=$3
fi

if [[ "$1" == --remove-backup ]]; then
  [[ ! -L "$backup" ]] || { echo "Refusing symbolic link: $backup" >&2; exit 1; }
  rm -rf -- "$backup"
  echo "Removed the board recovery backup."
  exit
fi

paths=("$runtime" "$model" "$output" "$firmware" "$firmware_image" "$services" "$uv_cache" "$nvs_tools" "$idf" "$idf_tools"
  /private/tmp/dragun-ws-probe.py /private/tmp/dragun-device-probe.py
  /private/tmp/dragun-speech-probe.py /private/tmp/dragun-sample.txt
  /private/tmp/dragun-turn-probe.py
  /private/tmp/dragun-generate-question.py /private/tmp/dragun-duplex-valid.py
  /private/tmp/dragun-real-bridge-probe.py
  /private/tmp/dragun-esp-idf-submodules.log
  /private/tmp/dragun-generated-question.wav
  /private/tmp/dragun-test-question.aiff /private/tmp/dragun-test-question.wav)
# These exact directories were created by our earlier model tests, before the
# launcher began isolating the runtime's temporary output under $services.
if [[ -n "${TMPDIR:-}" ]]; then
  for session in 571392a7b0a0ca7c3d2368117b2741dc 6bfdea8222d255b5a2818af358c29b87 a14776ad8b4dc20d0b07b4de4c733f11 a4a72e51de0ad201cfc628364864dc89 e0eb22e60e56aa5be9ebf0a5a68210c0; do
    paths+=("${TMPDIR%/}/omni_ws/$session")
  done
fi
for path in "${paths[@]}"; do
  if [[ -L "$path" ]]; then
    echo "Refusing symbolic link: $path" >&2
    exit 1
  fi
done

# Match the executable path, not a port or a generic process name.
pids=$(ps -axo pid=,command= | awk -v exe="$server" -v gateway="$gateway" -v previous="$previous_gateway" -v extra="$extra_gateway" '$2 == exe || $3 == gateway || $3 == previous || (extra != "" && $3 == extra) {print $1}')
if [[ -n "$pids" ]]; then
  echo "Matching model or bridge PID(s): $pids"
  if [[ "$1" == --remove ]]; then
    while read -r pid; do kill "$pid"; done <<< "$pids"
  fi
else
  echo "No matching model or bridge process found."
fi

for path in "${paths[@]}"; do
  if [[ -e "$path" ]]; then
    if [[ "$1" == --dry-run ]]; then
      du -sh "$path"
    else
      rm -rf -- "$path"
      echo "Removed $path"
    fi
  fi
done
if [[ -d "$backup" ]]; then
  echo "Board recovery backup retained at $backup (remove separately with --remove-backup)."
fi
