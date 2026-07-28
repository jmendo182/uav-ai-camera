#!/usr/bin/env bash
set -eo pipefail

cd /home/jmendo182/hailo-apps
source setup_env.sh

set -u

CAMERA_INPUT="${AI_CAMERA_INPUT:-/dev/video0}"

cd /home/jmendo182/ai_camera
exec python3 src/parking_surveillance.py \
  --input "$CAMERA_INPUT" \
  "$@"
