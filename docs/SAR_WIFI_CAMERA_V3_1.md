# SAR Drone Wi-Fi AI Camera V3.1

## Project purpose

This application supports a search-and-rescue UAV
demonstration using live computer vision.

The current prototype is a stationary display.
It has not been validated for operational SAR missions.

## Hardware

- Raspberry Pi 5
- Raspberry Pi Camera Module 3 (IMX708)
- Hailo-8 AI accelerator
- Windows laptop for the browser dashboard

## AI detection

People and vehicles:
- Hailo-8 accelerator
- YOLOv8m object detection
- Model provided by the installed Hailo environment

Fire and smoke:
- Ultralytics YOLO11n
- Custom-trained fire/smoke model
- Raspberry Pi CPU inference

## Current application

wifi_camera/sar_drone_wifi_stream_v3_1.py

Earlier Wi-Fi camera versions are retained
for development history.

## Tested Raspberry Pi installation

Application:
~/sar_drone_ai/sar_drone_wifi_stream_v3_1.py

Fire/smoke model:
~/sar_drone_ai/models/best.pt

Hailo model:
/usr/local/hailo/resources/models/hailo8/yolov8m.hef

The application requires the configured Python
environment, Hailo software, camera drivers,
and trained fire/smoke weights.

A fresh GitHub clone is not a complete installation.

## Manual startup

~/sar_drone_ai/.venv/bin/python \
  ~/sar_drone_ai/sar_drone_wifi_stream_v3_1.py

## Background service

Service configuration:
deploy/sar-camera.service

On the configured Raspberry Pi:

sudo systemctl start sar-camera.service
sudo systemctl stop sar-camera.service
sudo systemctl status sar-camera.service

The service uses installation-specific paths.
Review these paths before installing elsewhere.

## Browser dashboard

http://raspberrypi.local:8766/

Username: sar

The application generates a session password.
Retrieve it locally from the application logs.

HTTP authentication is not encrypted.
Use only on a trusted private network.

Never commit passwords or authentication tokens.

## Verified testing - December 2, 2026

- Camera capture approximately 30 FPS
- Fire/smoke processing approximately 5-6 FPS
- 76 post-startup stream-health records reported LIVE
- Person and vehicle detection demonstrated
- Browser controls and screenshots demonstrated
- Clean systemd service shutdown confirmed
- No native memory-abort error during the V3.1 test

These are prototype results, not field validation.

## Remaining work

- Complete headless automatic startup testing
- Validate fire/smoke accuracy and false positives
- Verify operation on the Expo Wi-Fi network
- Review software and model redistribution licenses
