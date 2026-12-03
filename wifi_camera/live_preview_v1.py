from pathlib import Path
from time import sleep, perf_counter
from datetime import datetime

import cv2
from picamera2 import Picamera2
from ultralytics import YOLO

HOME = Path.home()
MODEL = HOME / "sar_drone_ai/models/best.pt"
OUTPUT = HOME / "sar_drone_ai/test_results"
OUTPUT.mkdir(parents=True, exist_ok=True)

CONFIDENCE = 0.25

print("SAR DRONE - LIVE AI CAMERA V1")
print("--------------------------------")
print("Loading model...")

model = YOLO(str(MODEL))
print("Classes:", model.names)
print("Camera: Raspberry Pi Camera Module 3")
print("Controls: S = Screenshot | Q = Quit")

camera = Picamera2()
config = camera.create_preview_configuration(
    main={"size": (640, 360), "format": "RGB888"}
)
camera.configure(config)

frames = 0
fire_frames = 0
smoke_frames = 0
start_time = perf_counter()

try:
    camera.start()
    sleep(2)

    cv2.namedWindow(
        "SAR DRONE - LIVE AI CAMERA",
        cv2.WINDOW_NORMAL
    )

    print("Live AI camera running.")

    while True:
        loop_start = perf_counter()
        frame = camera.capture_array()

        result = model.predict(
            source=frame,
            imgsz=512,
            conf=CONFIDENCE,
            device="cpu",
            verbose=False
        )[0]

        frames += 1
        fire_found = False
        smoke_found = False

        for box in result.boxes:
            cls = int(box.cls.item())
            confidence = float(box.conf.item())
            x1, y1, x2, y2 = map(
                int, box.xyxy[0].tolist()
            )

            name = model.names[cls]

            if name == "fire":
                color = (0, 0, 255)
                fire_found = True
            elif name == "smoke":
                color = (255, 0, 0)
                smoke_found = True
            else:
                color = (0, 255, 255)

            cv2.rectangle(
                frame, (x1, y1), (x2, y2),
                color, 2
            )

            cv2.putText(
                frame,
                f"{name.upper()} {confidence:.2f}",
                (x1, max(y1 - 8, 20)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6, color, 2
            )

        fire_frames += int(fire_found)
        smoke_frames += int(smoke_found)

        fps = 1.0 / max(
            perf_counter() - loop_start, 0.001
        )

        cv2.rectangle(
            frame, (0, 0), (640, 57),
            (25, 25, 25), -1
        )

        cv2.putText(
            frame,
            f"SAR DRONE AI | FPS: {fps:.1f}",
            (10, 22),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.6, (255, 255, 255), 2
        )

        cv2.putText(
            frame,
            "FIRE / SMOKE | CONF 0.25 | NOT VERIFIED",
            (10, 46),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.44, (255, 255, 255), 1
        )

        cv2.imshow(
            "SAR DRONE - LIVE AI CAMERA",
            frame
        )

        key = cv2.waitKey(1) & 0xFF

        if key == ord("s"):
            filename = OUTPUT / (
                "live_preview_" +
                datetime.now().strftime(
                    "%Y%m%d_%H%M%S"
                ) + ".jpg"
            )
            cv2.imwrite(str(filename), frame)
            print("Screenshot saved:", filename)

        if key == ord("q"):
            print("Exit requested.")
            break

except KeyboardInterrupt:
    print("Interrupted by user.")

finally:
    camera.stop()
    camera.close()
    cv2.destroyAllWindows()

    elapsed = perf_counter() - start_time

    print("\nSESSION COMPLETE")
    print("Frames analyzed:", frames)
    print("Raw fire frames:", fire_frames)
    print("Raw smoke frames:", smoke_frames)
    print("Elapsed time:", round(elapsed, 1), "seconds")
    print("Camera closed safely.")
