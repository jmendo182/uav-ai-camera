#!/usr/bin/env bash
set -euo pipefail

cd /home/jmendo182/ai_camera
exec python3 src/protect_event.py "$@"
