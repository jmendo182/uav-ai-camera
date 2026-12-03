#!/usr/bin/env bash
# Launch from a Raspberry Pi 5 desktop session with a working Hailo Apps install.
set -eo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
HAILO_APPS_DIR="${HAILO_APPS_DIR:-$HOME/hailo-apps}"
CAMERA_INPUT="${SAR_DEMO_INPUT:-rpi}"

if [[ ! -f "$PROJECT_ROOT/src/poster_demo.py" ]]; then
  echo "Missing $PROJECT_ROOT/src/poster_demo.py" >&2
  echo "Copy these add-on files INTO your existing SAR-AI-Camera clone." >&2
  exit 1
fi

if [[ ! -f "$HAILO_APPS_DIR/setup_env.sh" ]]; then
  echo "Hailo Apps setup_env.sh not found at $HAILO_APPS_DIR" >&2
  echo "Install Hailo Apps or set HAILO_APPS_DIR to your existing hailo-apps folder." >&2
  exit 1
fi

if [[ -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
  echo "A graphical desktop is required for this local video window." >&2
  echo "Run this from the Pi desktop (or configure desktop display forwarding)." >&2
  exit 1
fi

# Hailo Apps includes its own Python environment and GStreamer dependencies.
cd "$HAILO_APPS_DIR"
# shellcheck disable=SC1091
source ./setup_env.sh
cd "$PROJECT_ROOT"

python3 -c 'import cv2, gi, hailo; from hailo_apps.python.pipeline_apps.detection.detection_pipeline import GStreamerDetectionApp' || {
  echo "Hailo Apps Python imports failed. Check the Hailo installation." >&2
  exit 1
}

echo "Starting SAR UAV live AI demo with camera input: $CAMERA_INPUT"
echo "Press q or Esc on the video window to exit."
exec python3 src/uav_demo.py --input "$CAMERA_INPUT" "$@"
