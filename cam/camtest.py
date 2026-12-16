import cv2
from ultralytics import YOLO
import time
import numpy as np
import os

print("="*60)
print("PERSON DETECTION SYSTEM - WEBCAM")
print("="*60)

# ============================================
# MODEL LOADING WITH FALLBACKS
# ============================================
def load_model():
    """Try multiple model formats"""

    # Try NCNN first (faster on CPU)
    if os.path.exists('yolov8n_ncnn_model'):
        print("\nAttempting to load NCNN model...")
        try:
            model = YOLO('yolov8n_ncnn_model', task='detect')
            dummy = np.zeros((64, 64, 3), dtype=np.uint8)
            _ = model(dummy, verbose=False)
            print("✓ NCNN model loaded successfully!")
            return model, 'NCNN'
        except Exception as e:
            print(f"✗ NCNN model failed: {e}")

    # Try PyTorch
    print("\nLoading PyTorch model...")
    try:
        model = YOLO('yolov8n.pt')
        print("✓ PyTorch model loaded successfully!")
        return model, 'PyTorch'
    except Exception as e:
        print(f"✗ PyTorch model failed: {e}")
        exit(1)

model, backend = load_model()
print(f"\n✓ Using model backend: {backend}")

# ============================================
# WEBCAM SETUP
# ============================================
print("\nInitializing webcam...")

CAM_INDEX = 0  # change to 1, 2... if you have multiple cameras

cap = cv2.VideoCapture(CAM_INDEX, cv2.CAP_DSHOW if os.name == 'nt' else cv2.CAP_V4L2)

if not cap.isOpened():
    print("✗ Could not open webcam. Trying default backend...")
    cap = cv2.VideoCapture(CAM_INDEX)

if not cap.isOpened():
    print("✗ No webcam found. Exiting.")
    exit(1)

# Set resolution (webcams generally handle 640x480 fine at good FPS)
cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
cap.set(cv2.CAP_PROP_FPS, 30)
cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # reduce lag by not buffering old frames

time.sleep(1)
print("✓ Webcam ready!")

FLIP_FRAME = False  # set True if your webcam image appears mirrored/upside down

# ============================================
# DETECTION SETTINGS
# ============================================
if backend == 'NCNN':
    CONFIDENCE = 0.25
else:
    CONFIDENCE = 0.45

IOU = 0.45
IMGSZ = 320

print(f"\nDetection settings:")
print(f"  Backend: {backend}")
print(f"  Confidence: {CONFIDENCE}")
print(f"  Resolution: {IMGSZ}x{IMGSZ}")
print("\nControls:")
print("  'q' - Quit")
print("  '+' - Increase confidence")
print("  '-' - Decrease confidence")
print("  'd' - Show debug info")
print("="*60 + "\n")

# ============================================
# MAIN LOOP
# ============================================
frame_count = 0
detection_count = 0
total_people = 0
start_time = time.time()

try:
    while True:
        ret, frame = cap.read()
        if not ret:
            print("✗ Failed to grab frame. Retrying...")
            continue

        if FLIP_FRAME:
            frame = cv2.flip(frame, -1)

        frame_count += 1

        # Run detection
        results = model(
            frame,
            classes=[0],
            conf=CONFIDENCE,
            iou=IOU,
            verbose=False,
            imgsz=IMGSZ,
            max_det=5
        )

        boxes = results[0].boxes
        person_count = len(boxes)

        if person_count > 0:
            detection_count += 1
            total_people += person_count

        # Annotate frame
        annotated = results[0].plot()
        h, w = annotated.shape[:2]

        # Status bar
        cv2.rectangle(annotated, (0, 0), (w, 50), (0, 0, 0), -1)

        if person_count > 0:
            status_text = f"PERSON DETECTED! ({person_count} people)"
            status_color = (0, 255, 0)
        else:
            status_text = "No person detected"
            status_color = (0, 0, 255)

        cv2.putText(annotated, status_text, (10, 32),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.7, status_color, 2)

        # Info at bottom
        elapsed = time.time() - start_time
        fps = frame_count / elapsed if elapsed > 0 else 0
        info_text = f"{backend} | Conf: {CONFIDENCE:.2f} | Detections: {detection_count} | FPS: {fps:.1f}"
        cv2.putText(annotated, info_text, (10, h-10),
                   cv2.FONT_HERSHEY_SIMPLEX, 0.5, (255, 255, 255), 1)

        # Show confidence on boxes
        if person_count > 0:
            for box in boxes:
                conf = box.conf[0].item()
                x1, y1, x2, y2 = box.xyxy[0].cpu().numpy().astype(int)
                cv2.putText(annotated, f"{conf:.2f}", (x1, y1-5),
                           cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 255), 1)

        cv2.imshow("Person Detection - Webcam", annotated)

        key = cv2.waitKey(1) & 0xFF
        if key == ord('q'):
            break
        elif key == ord('+'):
            CONFIDENCE = min(0.95, CONFIDENCE + 0.05)
            print(f"Confidence: {CONFIDENCE:.2f}")
        elif key == ord('-'):
            CONFIDENCE = max(0.05, CONFIDENCE - 0.05)
            print(f"Confidence: {CONFIDENCE:.2f}")
        elif key == ord('d'):
            print(f"\nDebug Info:")
            print(f"  Backend: {backend}")
            print(f"  Frame: {frame_count}")
            print(f"  Persons: {person_count}")
            print(f"  Total detections: {detection_count}")
            print(f"  FPS: {fps:.1f}")
            print(f"  Confidence: {CONFIDENCE:.2f}")

except KeyboardInterrupt:
    print("\nStopped by user")

finally:
    cap.release()
    cv2.destroyAllWindows()

    print("\n" + "="*60)
    print("FINAL STATISTICS")
    print("="*60)
    print(f"Backend: {backend}")
    print(f"Total frames: {frame_count}")
    print(f"Frames with people: {detection_count}")
    print(f"Total people detected: {total_people}")
    if frame_count > 0:
        elapsed = time.time() - start_time
        print(f"Detection rate: {detection_count/frame_count*100:.1f}%")
        print(f"Average FPS: {frame_count/elapsed:.1f}")
    print("="*60)