# Parked-Car AI Surveillance Camera

Raspberry Pi 5 + Hailo AI HAT parked-car surveillance system. While the Pi is powered, the camera and person detector run continuously. Encoded video is kept in a short RAM buffer and is copied to a separate USB drive only after a person is confirmed.

## Parking-surveillance behavior

- 1920x1080 at 30 FPS
- Clean H.264/Matroska video with no burned-in boxes or labels
- Person confidence threshold: 50%
- Trigger confirmation: 3 consecutive frames
- A person is considered gone after 2 seconds without a valid detection
- Save approximately 30 seconds before the trigger
- Continue until 30 seconds after the person is considered gone
- A new detection during the post-event window extends the same event
- Keep at least 10 GB free on the USB drive
- Delete the oldest completed, unprotected event when space is low
- Never delete protected events automatically
- Suppress new event recording if the reserve cannot be restored

The current OV5647 camera is used during both day and night. Nighttime image quality and detection reliability will depend on available visible light.

## Data layout

The USB drive contains:

```text
parking_surveillance/
├── normal/
│   └── event_YYYYMMDD_HHMMSS_mmm/
│       ├── event.json
│       ├── detections.jsonl
│       ├── event.m3u
│       └── segments/
│           ├── segment-00000.mkv
│           └── ...
└── protected/
    └── event_.../
```

Open `event.m3u` in a media player such as VLC to play the event segments in order. The segments remain separate so the system does not need to write a second full-size merged copy to the USB drive.

## Start manually

```bash
cd ~/ai_camera
./scripts/start_parking_surveillance.sh
```

Stop with `Ctrl+C`.

## Protect an event

List completed normal events:

```bash
ls -1 /path/to/usb/parking_surveillance/normal
```

Protect one by full ID or unique prefix:

```bash
cd ~/ai_camera
./scripts/protect_event.sh event_20260727_184530_123
```

The complete event folder is moved from `normal/` to `protected/`.

## Install as a boot service

```bash
sudo cp deploy/ai-camera-parking.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now ai-camera-parking.service
systemctl status ai-camera-parking.service --no-pager -l
```

Disable the service before manual tests:

```bash
sudo systemctl disable --now ai-camera-parking.service
```

View logs:

```bash
journalctl -u ai-camera-parking.service -f
```

## Configuration

Defaults are in `src/config.py`. They can also be overridden through environment variables, including:

- `AI_CAMERA_DEVICE` (default `/dev/sda1`)
- `AI_CAMERA_WIDTH`, `AI_CAMERA_HEIGHT`, `AI_CAMERA_FPS`
- `AI_CAMERA_BITRATE`
- `AI_CAMERA_PREBUFFER_SECONDS`
- `AI_CAMERA_POSTBUFFER_SECONDS`
- `AI_CAMERA_PERSON_CONFIDENCE`
- `AI_CAMERA_PERSON_CONFIRM_FRAMES`
- `AI_CAMERA_PERSON_GONE_SECONDS`
- `AI_CAMERA_MIN_FREE_SPACE_GB`
- `AI_CAMERA_RAM_SEGMENT_SECONDS`

## Previous prototypes

The repository retains the earlier UAV/headless-recorder and poster-demo programs for reference:

- `src/main.py`
- `src/integrated_probe.py`
- `src/integrated_segments.py`
- `src/poster_demo.py`

## SAR Drone Wi-Fi AI Camera

The Raspberry Pi 5 camera supports combined
people, vehicle, fire, and smoke detection.

See [V3.1 setup and testing documentation](docs/SAR_WIFI_CAMERA_V3_1.md).
