# Waveshare speaker experiment

This device-specific experiment keeps the bridge, firmware patches, and
runtime fix together for this speaker. It is not Dragun's general inference
path.

The target is the Waveshare ESP32-S3-AUDIO-Board running a custom application
built from XiaoZhi v2.6.0. The Mac bridge speaks its version-1 WebSocket protocol and
connects to `llama-omni-server` using its `/backend` streaming protocol. The
board sends 16 kHz mono Opus; the bridge sends 16 kHz float32 PCM to the model
and converts 24 kHz float32 output back to Opus. For camera input the bridge
uses XiaoZhi's legacy MCP `self.camera.take_photo` and accepts the resulting
multipart JPEG upload locally, then supplies the latest frame with audio chunks.
This is periodic capture, not high-frame-rate video.

## Current evidence and limits

* The official v2.6.0 Waveshare image was downloaded and its SHA-256 matched the
  release metadata. It was flashed and the tool verified the write. The original
  16 MB flash was read twice and compared byte-for-byte; the private recovery
  copies are in `/private/tmp/dragun-board-backup`. Flash encryption and secure
  boot were disabled when checked. A restore has not been tested. The backup may
  contain device credentials: keep it private, do not commit it, and retain it
  until recovery is no longer needed.
* The speaker joined Wi-Fi but initially used the cloud activation URL. With
  approval, a fresh NVS configuration backup was made and a candidate with
  `wifi/ota_url` appended was written and hash-verified. Espressif's NVS checker
  accepted both images, and its decoded output matched every pre-existing entry.
  The board subsequently contacted the local provisioning endpoint. The backup
  and prepared image are private because they contain network credentials.
* The native model WebSocket processed consecutive sample audio and camera
  chunks. With an actual synthesized question and camera frames, the full
  duplex model generated a correct answer and audio. A simulated XiaoZhi client
  then sent Opus audio and camera uploads through the bridge and received Opus
  speech in return. After adding the final-audio marker, a repeat test delivered
  one continuous start/stop sequence for the spoken answer. The user confirmed
  a physical voice interaction worked through the board. Camera and sustained
  real-time operation remain unverified. An earlier no-response test used an empty
  generated WAV and did not test speech input.
* The downloaded firmware enabled OV2640 and OV5640 detection. The attached
  sensor reported PID `0x3660`, indicating OV3660. A custom v2.6.0 application
  was built with OV3660 enabled, flashed with approval and hash-verified; the
  board subsequently reported OV3660 detection and camera initialization
  success. The user-visible camera flow is still unverified. The previous
  working voice application is backed up and matched a separate flash read.
  The bridge keeps voice working when camera capture fails. The
  release defaults do not establish echo cancellation or full-duplex board
  operation; test for feedback and mode before making that claim.
* The combined OV3660 and GPIO6 servo application was built and flashed with
  its write hash verified. The user confirmed an answer played while the servo
  moved. The servo may move to its center when powered on. The camera-to-model
  flow remains unverified on the physical device after this update.
* The bridge and provisioning use plaintext HTTP/WebSocket on the selected local
  network. The token prevents accidental unauthorized WebSocket use, but the
  OTA request identifies the board by a spoofable MAC header and transports
  the token without encryption. Use only on a trusted private network. The model
  server is bound to localhost; avoid internet exposure.
* The model runtime source in `/private/tmp/dragun-minicpm-omni` was cloned at
  `76819dd4b11132bc73cb0a5c0855571a6ea3999f`. Its WebSocket event loop dropped
  the final queued event and dropped the final-audio flag;
  `llama-omni-ws-event.patch` preserves local fixes for both.
  To reproduce on that exact revision, apply the patch and rebuild
  `llama-omni-server`. The current temporary source also has an exploratory
  legacy HTTP SSE change that has not been validated and is not needed here.

## Rebuild the pinned sources

The verified firmware source is [XiaoZhi](https://github.com/78/xiaozhi-esp32)
at `4de00aed740595a8713b01f8332b9b2cf30685bc` (v2.6.0), built with
ESP-IDF v6.0.1. From a clean checkout of that revision, apply
`firmware/xiaozhi-ov3660.patch` and `firmware/xiaozhi-servo-io6.patch` using
absolute paths to this experiment. With ESP-IDF installed and its `export.sh`
sourced, build from the XiaoZhi checkout:

```sh
python scripts/build.py waveshare/esp32-s3-audio-board \
  --name esp32-s3-audio-board --language en-US --wake-word hiesp \
  --build-options-json '{"wifi_provisioning":"hotspot"}'
```

The Mac runtime is [llama.cpp-omni](https://github.com/tc-mb/llama.cpp-omni)
at `76819dd4b11132bc73cb0a5c0855571a6ea3999f`. Apply
`runtime/llama-omni-ws-event.patch` to a clean checkout at that revision, then
configure with `cmake -B build -DCMAKE_BUILD_TYPE=Release` and build with
`cmake --build build --target llama-omni-server -j`. Follow the runtime's
model-file instructions to obtain the Q4 model and its audio, vision, TTS, and
token-to-wave files. Neither the weights nor the SDK is stored here.

For the exact model snapshot used here, install the Hugging Face CLI and run:

```sh
hf download openbmb/MiniCPM-o-4_5-gguf \
  --revision 47eeee5b877167846601d816a192f9a2ee62fc25 \
  --local-dir /private/tmp/dragun-minicpm-model \
  --include 'MiniCPM-o-4_5-Q4_K_M.gguf' 'audio/*' 'vision/*' 'tts/*' 'token2wav-gguf/*'
```

The launcher expects the runtime checkout at `/private/tmp/dragun-minicpm-omni`
and the model directory above. Clone and check out the pinned runtime revision
at that location before applying the patch and building. The full set of model
files requires several gigabytes of space.

Before flashing, verify the device, active OTA slot, and a private recovery
backup; the application-only update used for this board preserves NVS. A build
alone does not verify the physical device or its camera.

## Run

The temporary runtime and Q4 model must already exist at the paths in `start.sh`.
Install the Python dependency in an environment with `websockets>=15,<17`, and
supply an absolute `libopus` path. All operation targets must be explicit. For
example, replacing the LAN address and board Wi-Fi MAC with the values for the
actual device:

```sh
export DRAGUN_BIND_HOST='<Mac LAN address>' DRAGUN_BOARD_HOST='<Mac LAN address>'
export DRAGUN_DEVICE_ID='<board Wi-Fi MAC>'
export DRAGUN_BRIDGE_PORT=19061 DRAGUN_HTTP_PORT=19062 DRAGUN_MODEL_PORT=19060
export DRAGUN_CAMERA_MODE=mcp DRAGUN_CAMERA_INTERVAL=3
export DRAGUN_OPUS_LIBRARY=/opt/homebrew/lib/libopus.dylib
export DRAGUN_BRIDGE_TOKEN="$(openssl rand -hex 24)"
python3 -m pip install -r engineering/experiments/waveshare-speaker/bridge/requirements.txt
bash engineering/experiments/waveshare-speaker/scripts/start.sh
```

During the board's Wi-Fi setup, use the Advanced custom OTA URL field and enter
`http://<Mac LAN address>:<DRAGUN_HTTP_PORT>/ota`. Wi-Fi credentials remain in
the board's setup flow. The local OTA response supplies the bridge address and
token. Press Ctrl-C in the launcher terminal to stop both services. The model
process can take time to initialize on the first speaker connection.

Run the tests with `python3 -m unittest discover -s
engineering/experiments/waveshare-speaker/bridge` and repeat with `firmware` in
place of `bridge`. The bridge tests use local loopback sockets and libopus.

## Teardown

These commands work from any checkout containing this experiment. Set
`experiment` to its absolute path; run a dry run and inspect the listed PIDs
and paths before removing anything:

```sh
experiment="$(git rev-parse --show-toplevel)/engineering/experiments/waveshare-speaker"
bash "$experiment/scripts/teardown.sh" --dry-run
```

If the bridge was launched from another checkout, find its exact script path
with `lsof -nP -iTCP:19061 -sTCP:LISTEN` and `ps -p <PID> -o command=` (use
the actual bridge port). Supply the absolute `gateway.py` path shown in that
command, even if the old checkout no longer exists. Paths containing spaces
are not supported by this process matcher. For the bridge started before this
experiment was reorganized, the original path ended in
`engineering/inference/minicpm-omni/gateway.py`:

```sh
gateway_path='<absolute path to the running gateway.py>'
bash "$experiment/scripts/teardown.sh" --dry-run --gateway-path "$gateway_path"
# After reviewing the output, when ready:
bash "$experiment/scripts/teardown.sh" --remove --gateway-path "$gateway_path"
```

Omit `--gateway-path` if the bridge was started from this checkout. `--remove`
stops the matching processes and deletes the listed temporary downloads and
outputs, so a later restart requires rebuilding the runtime and downloading the
model again as described above. To stop a launcher started in a terminal without
deleting those files, press Ctrl-C instead. The separate `--remove-backup` option
deletes the board recovery backup; normal teardown retains it. Neither operation
reflashes the board. The launcher isolates new server temporary files under its
service directory.

To set up again from another checkout, get this experiment from `main`, restore
or rebuild the runtime and model at the documented paths, install the bridge
dependency, then follow **Run** with the Mac's current LAN address and board
MAC. If the Mac's address or provisioning port changed, update the board's OTA
URL; otherwise its saved Wi-Fi and OTA settings remain on the board. The bridge
token is supplied by local provisioning when the board connects.

These paths are specific to this Mac's experiment and `/private/tmp` can be
cleared by the operating system. Keep a separate private copy of the recovery
backup somewhere durable if it is still needed. Never commit the backup, model
weights, device credentials, or generated firmware binaries.

## Speaker servo firmware

On the Waveshare ESP32-S3 audio board, `xiaozhi-servo-io6.patch` adds an
SG90 signal on GPIO6 using a separate LEDC timer from the display backlight.
It moves slowly within 1400–1600 microsecond pulses while the device is in
the speaking state and returns to the 1500 microsecond center afterward.
The servo needs appropriate power and a ground shared with the board. GPIO6
is also used by the board's QSPI display interface, so this patch is for the
serial-display configuration, not a QSPI display setup. Apply this patch and
`xiaozhi-ov3660.patch` to the matching XiaoZhi source when rebuilding to retain
camera support. A recovery copy of the pre-servo camera application is at
`/private/tmp/dragun-board-backup/camera-enabled-app.bin`; teardown retains
the backup directory unless its separate backup-removal option is selected.
