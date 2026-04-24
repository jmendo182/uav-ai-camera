#!/usr/bin/env bash
set -eo pipefail

if [ -z "${VIRTUAL_ENV:-}" ]; then
    cd /home/jmendo182/hailo-apps
    source setup_env.sh
fi

cd /home/jmendo182/ai_camera
exec python3 src/poster_demo.py --input /dev/video0 "$@"
