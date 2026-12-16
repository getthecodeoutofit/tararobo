#!/usr/bin/env python3
"""
Camera + YOLO Test Script
-------------------------
Opens a live preview window showing the camera feed with YOLO detections
(bounding boxes + labels) drawn on top. Useful for confirming the camera
and NCNN model both work before running the full TARA script.

Press 'q' in the preview window to quit.

Usage:
    python3 test_camera_yolo.py
"""

import time
import cv2
from picamera2 import Picamera2
from ultralytics import YOLO

FRAME_WIDTH = 640
FRAME_HEIGHT = 480
YOLO_CONF_THRESHOLD = 0.5

def main():
    print("Loading YOLO NCNN model...")
    model = YOLO("yolov8n_ncnn_model")
    print("✓ Model loaded")

    print("Initializing camera...")
    picam2 = Picamera2()
    config = picam2.create_preview_configuration(
        main={"size": (FRAME_WIDTH, FRAME_HEIGHT), "format": "RGB888"}
    )
    picam2.configure(config)
    picam2.start()
    time.sleep(2)
    print("✓ Camera ready")

    print("Starting preview - press 'q' to quit.")

    try:
        while True:
            frame = picam2.capture_array()

            results = model(frame, verbose=False, conf=YOLO_CONF_THRESHOLD)
            boxes = results[0].boxes

            for box in boxes:
                x1, y1, x2, y2 = [int(v) for v in box.xyxy[0].tolist()]
                conf = float(box.conf[0])
                cls_id = int(box.cls[0])
                label = model.names.get(cls_id, str(cls_id))

                cv2.rectangle(frame, (x1, y1), (x2, y2), (0, 255, 0), 2)
                cv2.putText(
                    frame, f"{label} {conf:.2f}", (x1, max(y1 - 8, 0)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 255, 0), 2
                )

            cv2.imshow("Camera + YOLO Test", frame)

            if cv2.waitKey(1) & 0xFF == ord('q'):
                print("Quit requested.")
                break

    except KeyboardInterrupt:
        print("\nInterrupted by user.")
    finally:
        cv2.destroyAllWindows()
        picam2.stop()
        print("✓ Test ended, camera stopped.")

if __name__ == "__main__":
    main()