#!/usr/bin/env bash
set -euo pipefail

RUNTIME_DIR=/run/ai-camera
MODE_FILE=${RUNTIME_DIR}/mode
mkdir -p "${RUNTIME_DIR}"

restore_cpu() {
    for cpu in /sys/devices/system/cpu/cpu[0-9]*; do
        [[ -r "${cpu}/cpufreq/cpuinfo_max_freq" ]] || continue
        cat "${cpu}/cpufreq/cpuinfo_max_freq" > "${cpu}/cpufreq/scaling_max_freq" || true
    done
}

cap_cpu() {
    for cpu in /sys/devices/system/cpu/cpu[0-9]*; do
        [[ -r "${cpu}/cpufreq/cpuinfo_max_freq" ]] || continue
        maximum=$(cat "${cpu}/cpufreq/cpuinfo_max_freq")
        target=1500000
        (( target > maximum )) && target=${maximum}
        echo "${target}" > "${cpu}/cpufreq/scaling_max_freq" || true
    done
}

hdmi_connected=false
for _ in $(seq 1 10); do
    if grep -qsx connected /sys/class/drm/card*-HDMI-A-*/status 2>/dev/null; then
        hdmi_connected=true
        break
    fi
    sleep 1
done

if ${hdmi_connected}; then
    echo maintenance > "${MODE_FILE}"
    logger -t ai-camera-mode "HDMI connected: selecting Maintenance Mode"
    restore_cpu
    systemctl stop ai-camera-field-watchdog.service ai-camera-parking.service ai-camera-health-log.service || true
    systemctl --no-block start graphical.target
else
    echo field > "${MODE_FILE}"
    logger -t ai-camera-mode "No HDMI monitor: selecting 5V/3A Field Mode"
    systemctl stop display-manager.service || true
    cap_cpu
    systemctl reset-failed ai-camera-parking.service ai-camera-health-log.service ai-camera-field-watchdog.service 2>/dev/null || true
    systemctl --no-block start ai-camera-parking.service
    systemctl --no-block start ai-camera-health-log.service
    systemctl --no-block start ai-camera-field-watchdog.service
fi
