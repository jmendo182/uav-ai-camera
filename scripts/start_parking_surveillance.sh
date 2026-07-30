#!/usr/bin/env bash
set -eo pipefail

cd /home/jmendo182/hailo-apps
source setup_env.sh

set -u

CAMERA_INPUT="${AI_CAMERA_INPUT:-/dev/video0}"
MODEL="${AI_CAMERA_MODEL:-}"
HEF_PATH="${AI_CAMERA_HEF_PATH:-}"
BATCH_SIZE="${AI_CAMERA_HAILO_BATCH_SIZE:-1}"

if [[ -z "$HEF_PATH" && -n "$MODEL" ]]; then
    HEF_PATH="/usr/local/hailo/resources/models/hailo8/${MODEL}.hef"
fi

if [[ -n "$HEF_PATH" && ! -r "$HEF_PATH" ]]; then
    echo "Hailo model not found or unreadable: $HEF_PATH" >&2
    exit 2
fi

cd /home/jmendo182/ai_camera

ARGS=(
    --input "$CAMERA_INPUT"
    --batch-size "$BATCH_SIZE"
)

if [[ -n "$HEF_PATH" ]]; then
    echo "Using Hailo HEF: $HEF_PATH"
    ARGS+=(--hef-path "$HEF_PATH")
fi

exec python3 src/parking_surveillance.py "${ARGS[@]}" "$@"
