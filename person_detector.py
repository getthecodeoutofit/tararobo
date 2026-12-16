# """
# person_detector.py
# ------------------------------------------------------------------
# Webcam-based person detector for the reception kiosk.

# Design goals (per assistant_main.py's usage):
#     - The camera is opened ONCE in start() and stays open/on for the
#       entire lifetime of the program. It is only released in stop().
#     - Runs YOLOv8 inference in a background thread on a polling
#       interval (detect_interval), so it never blocks the main thread.
#     - Uses the same NCNN -> PyTorch fallback model loading as c.py.
#     - Fires on_person_detected() only after `confirm_frames` consecutive
#       person detections (debounce against false positives).
#     - Applies a `cooldown_seconds` gap between triggers so it doesn't
#       re-fire immediately after a visitor is greeted.
#     - While `is_busy()` returns True (kiosk mid-conversation or asleep),
#       it KEEPS READING FRAMES (so the camera stays live / doesn't
#       starve its buffer) but skips inference and triggering.

# Usage (matches assistant_main.py):

#     person_detector = PersonDetector(
#         on_person_detected=lambda: trigger_interaction(),
#         camera_index=CAMERA_INDEX,
#         confirm_frames=FACE_CONFIRM_FRAMES,
#         cooldown_seconds=FACE_DETECT_COOLDOWN_SECONDS,
#         detect_interval=FACE_DETECT_INTERVAL,
#         is_busy=_kiosk_is_busy,
#     )
#     person_detector.start()
#     ...
#     person_detector.stop()
# """

# import os
# import time
# import threading

# import cv2
# import numpy as np
# from ultralytics import YOLO


# class PersonDetector:
#     def __init__(
#         self,
#         on_person_detected,
#         camera_index=0,
#         confirm_frames=5,
#         cooldown_seconds=15,
#         detect_interval=0.15,
#         is_busy=None,
#         confidence=None,
#         iou=0.45,
#         imgsz=320,
#         debug_display=False,
#     ):
#         self.on_person_detected = on_person_detected
#         self.camera_index = camera_index
#         self.confirm_frames = confirm_frames
#         self.cooldown_seconds = cooldown_seconds
#         self.detect_interval = detect_interval
#         self.is_busy = is_busy if is_busy is not None else (lambda: False)
#         self.iou = iou
#         self.imgsz = imgsz
#         self.debug_display = debug_display

#         self._cap = None
#         self._model = None
#         self._backend = None
#         self.confidence = confidence  # may be set after model load if None

#         self._thread = None
#         self._running = threading.Event()

#         self._consecutive_hits = 0
#         self._last_trigger_time = 0.0

#     # ------------------------------------------------------------------
#     # Model loading (NCNN first, PyTorch fallback) - same logic as c.py
#     # ------------------------------------------------------------------
#     def _load_model(self):
#         if os.path.exists("yolov8n_ncnn_model"):
#             try:
#                 print("[person_detector] Attempting to load NCNN model...")
#                 model = YOLO("yolov8n_ncnn_model", task="detect")
#                 dummy = np.zeros((64, 64, 3), dtype=np.uint8)
#                 _ = model(dummy, verbose=False)
#                 print("[person_detector] NCNN model loaded successfully.")
#                 return model, "NCNN"
#             except Exception as e:
#                 print(f"[person_detector] NCNN model failed: {e}")

#         print("[person_detector] Loading PyTorch model...")
#         model = YOLO("yolov8n.pt")
#         print("[person_detector] PyTorch model loaded successfully.")
#         return model, "PyTorch"

#     # ------------------------------------------------------------------
#     # Camera setup - opened once, kept open until stop()
#     # ------------------------------------------------------------------
#     def _open_camera(self):
#         backend_flag = cv2.CAP_DSHOW if os.name == "nt" else cv2.CAP_V4L2
#         cap = cv2.VideoCapture(self.camera_index, backend_flag)

#         if not cap.isOpened():
#             print("[person_detector] Backend-specific open failed, trying default...")
#             cap = cv2.VideoCapture(self.camera_index)

#         if not cap.isOpened():
#             raise RuntimeError(
#                 f"[person_detector] Could not open webcam at index {self.camera_index}"
#             )

#         cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
#         cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
#         cap.set(cv2.CAP_PROP_FPS, 30)
#         cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)  # minimize lag/stale frames

#         return cap

#     # ------------------------------------------------------------------
#     # Public API
#     # ------------------------------------------------------------------
#     def start(self):
#         if self._running.is_set():
#             print("[person_detector] Already running.")
#             return

#         print("[person_detector] Loading model...")
#         self._model, self._backend = self._load_model()

#         if self.confidence is None:
#             self.confidence = 0.25 if self._backend == "NCNN" else 0.45

#         print(f"[person_detector] Opening camera (index {self.camera_index})...")
#         self._cap = self._open_camera()
#         time.sleep(1.0)  # let the sensor settle
#         print("[person_detector] Camera is ON.")

#         self._running.set()
#         self._thread = threading.Thread(target=self._run_loop, daemon=True)
#         self._thread.start()
#         print("[person_detector] Detection thread started.")

#     def stop(self):
#         if not self._running.is_set():
#             return
#         print("[person_detector] Stopping...")
#         self._running.clear()
#         if self._thread is not None:
#             self._thread.join(timeout=3.0)
#         if self._cap is not None:
#             self._cap.release()
#             self._cap = None
#         if self.debug_display:
#             cv2.destroyAllWindows()
#         print("[person_detector] Camera released. Stopped.")

#     # ------------------------------------------------------------------
#     # Background loop
#     # ------------------------------------------------------------------
#     def _run_loop(self):
#         last_infer_time = 0.0

#         while self._running.is_set():
#             if self._cap is None:
#                 break

#             # Always read a frame so the camera stays live/on, even
#             # while busy - avoids stale buffers / driver hiccups.
#             ret, frame = self._cap.read()
#             if not ret:
#                 print("[person_detector] Failed to grab frame, retrying...")
#                 time.sleep(0.05)
#                 continue

#             now = time.time()

#             # Skip inference (but keep the camera reading) while busy.
#             if self.is_busy():
#                 self._consecutive_hits = 0
#                 time.sleep(0.05)
#                 continue

#             if (now - last_infer_time) < self.detect_interval:
#                 time.sleep(0.01)
#                 continue
#             last_infer_time = now

#             try:
#                 results = self._model(
#                     frame,
#                     classes=[0],  # person class only
#                     conf=self.confidence,
#                     iou=self.iou,
#                     verbose=False,
#                     imgsz=self.imgsz,
#                     max_det=5,
#                 )
#                 person_seen = len(results[0].boxes) > 0
#             except Exception as e:
#                 print(f"[person_detector] Inference error: {e}")
#                 person_seen = False

#             if self.debug_display:
#                 try:
#                     annotated = results[0].plot() if person_seen else frame
#                     cv2.imshow("Person Detector (debug)", annotated)
#                     cv2.waitKey(1)
#                 except Exception:
#                     pass

#             if person_seen:
#                 self._consecutive_hits += 1
#             else:
#                 self._consecutive_hits = 0

#             if self._consecutive_hits >= self.confirm_frames:
#                 if (now - self._last_trigger_time) >= self.cooldown_seconds:
#                     self._last_trigger_time = now
#                     self._consecutive_hits = 0
#                     print("[person_detector] Person confirmed - triggering interaction.")
#                     try:
#                         self.on_person_detected()
#                     except Exception as e:
#                         print(f"[person_detector] on_person_detected callback error: {e}")
#                 else:
#                     # Still within cooldown - don't re-trigger, but reset
#                     # the streak so it needs a fresh confirmation window.
#                     self._consecutive_hits = 0



# person_detector.py
#
# Watches the webcam in a background thread and reports whether a person
# is currently present in frame. Uses OpenCV's built-in HOG + Linear SVM
# person detector (no extra model download needed) with a lightweight
# face-cascade fallback for close-range/seated visitors, since HOG works
# best on full or near-full bodies.
#
# pip install opencv-python

# import threading
# import time

# import cv2

# CAMERA_INDEX = 0            # adjust if your webcam isn't /dev/video0
# FRAME_WIDTH = 640
# FRAME_HEIGHT = 480
# DETECT_EVERY_N_FRAMES = 5   # run detection every Nth frame to save CPU
# PRESENCE_CONFIRM_FRAMES = 3   # consecutive hits before declaring "present"
# ABSENCE_CONFIRM_FRAMES = 10   # consecutive misses before declaring "gone"

# _hog = cv2.HOGDescriptor()
# _hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
# _face_cascade = cv2.CascadeClassifier(
#     cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
# )

# _thread = None
# _stop_event = threading.Event()
# _lock = threading.Lock()
# _person_present = False

# # Set to False if the webcam fails to open. main.py checks this
# # (via getattr with a default of True) to decide whether to run
# # presence_watch_loop at all - if the camera never came up, there's
# # no point polling is_person_present() forever.
# camera_available = True


# def _detect_person(frame):
#     gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

#     faces = _face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(60, 60))
#     if len(faces) > 0:
#         return True

#     # HOG is heavier, only fall back to it if no face was found (e.g.
#     # visitor standing farther back / face angled away).
#     small = cv2.resize(frame, (FRAME_WIDTH // 2, FRAME_HEIGHT // 2))
#     boxes, weights = _hog.detectMultiScale(small, winStride=(8, 8))
#     return len(boxes) > 0


# def _run_loop():
#     global _person_present, camera_available
#     cap = cv2.VideoCapture(CAMERA_INDEX)
#     cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
#     cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)

#     if not cap.isOpened():
#         print("[person_detector] Could not open webcam.")
#         camera_available = False
#         return

#     camera_available = True
#     frame_count = 0
#     hit_streak = 0
#     miss_streak = 0

#     print("[person_detector] Watching for visitors...")
#     try:
#         while not _stop_event.is_set():
#             ok, frame = cap.read()
#             if not ok:
#                 time.sleep(0.1)
#                 continue

#             frame_count += 1
#             if frame_count % DETECT_EVERY_N_FRAMES != 0:
#                 continue

#             found = _detect_person(frame)

#             if found:
#                 hit_streak += 1
#                 miss_streak = 0
#             else:
#                 miss_streak += 1
#                 hit_streak = 0

#             with _lock:
#                 if hit_streak >= PRESENCE_CONFIRM_FRAMES and not _person_present:
#                     _person_present = True
#                     print("[person_detector] Person detected.")
#                 elif miss_streak >= ABSENCE_CONFIRM_FRAMES and _person_present:
#                     _person_present = False
#                     print("[person_detector] Person left the frame.")

#             time.sleep(0.02)
#     finally:
#         cap.release()


# def start():
#     global _thread
#     _stop_event.clear()
#     _thread = threading.Thread(target=_run_loop, daemon=True)
#     _thread.start()


# def stop():
#     _stop_event.set()
#     if _thread:
#         _thread.join(timeout=2.0)


# def is_person_present():
#     with _lock:
#         return _person_present


# def wait_for_person(poll_interval=0.3, should_abort=None):
#     """Blocks until a person is detected. `should_abort` is an optional
#     zero-arg callable checked each poll (e.g. tied to system_paused)."""
#     while not is_person_present():
#         if should_abort and should_abort():
#             return False
#         time.sleep(poll_interval)
#     return True
import threading
import time

import cv2

CAMERA_INDEX = 0            # adjust if your webcam isn't /dev/video0
FRAME_WIDTH = 640
FRAME_HEIGHT = 480
DETECT_EVERY_N_FRAMES = 5   # run detection every Nth frame to save CPU
PRESENCE_CONFIRM_FRAMES = 3   # consecutive hits before declaring "present"
ABSENCE_CONFIRM_FRAMES = 10   # consecutive misses before declaring "gone"

_hog = cv2.HOGDescriptor()
_hog.setSVMDetector(cv2.HOGDescriptor_getDefaultPeopleDetector())
_face_cascade = cv2.CascadeClassifier(
    cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
)

_thread = None
_stop_event = threading.Event()
_lock = threading.Lock()
_person_present = False

# Set to False if the webcam fails to open. main.py checks this
# (via getattr with a default of True) to decide whether to run
# presence_watch_loop at all - if the camera never came up, there's
# no point polling is_person_present() forever.
camera_available = True


def _detect_person(frame):
    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

    faces = _face_cascade.detectMultiScale(gray, scaleFactor=1.2, minNeighbors=5, minSize=(60, 60))
    if len(faces) > 0:
        return True

    # HOG is heavier, only fall back to it if no face was found (e.g.
    # visitor standing farther back / face angled away).
    small = cv2.resize(frame, (FRAME_WIDTH // 2, FRAME_HEIGHT // 2))
    boxes, weights = _hog.detectMultiScale(small, winStride=(8, 8))
    return len(boxes) > 0


def _run_loop():
    global _person_present, camera_available
    cap = cv2.VideoCapture(CAMERA_INDEX)
    cap.set(cv2.CAP_PROP_FRAME_WIDTH, FRAME_WIDTH)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, FRAME_HEIGHT)

    if not cap.isOpened():
        print("[person_detector] Could not open webcam.")
        camera_available = False
        return

    camera_available = True
    frame_count = 0
    hit_streak = 0
    miss_streak = 0

    print("[person_detector] Watching for visitors...")
    try:
        while not _stop_event.is_set():
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.1)
                continue

            frame_count += 1
            if frame_count % DETECT_EVERY_N_FRAMES != 0:
                continue

            found = _detect_person(frame)

            if found:
                hit_streak += 1
                miss_streak = 0
            else:
                miss_streak += 1
                hit_streak = 0

            with _lock:
                if hit_streak >= PRESENCE_CONFIRM_FRAMES and not _person_present:
                    _person_present = True
                    print("[person_detector] Person detected.")
                elif miss_streak >= ABSENCE_CONFIRM_FRAMES and _person_present:
                    _person_present = False
                    print("[person_detector] Person left the frame.")

            time.sleep(0.02)
    finally:
        cap.release()


def start():
    global _thread
    _stop_event.clear()
    _thread = threading.Thread(target=_run_loop, daemon=True)
    _thread.start()


def stop():
    _stop_event.set()
    if _thread:
        _thread.join(timeout=2.0)


def is_person_present():
    with _lock:
        return _person_present


def wait_for_person(poll_interval=0.3, should_abort=None):
    """Blocks until a person is detected. `should_abort` is an optional
    zero-arg callable checked each poll (e.g. tied to system_paused)."""
    while not is_person_present():
        if should_abort and should_abort():
            return False
        time.sleep(poll_interval)
    return True