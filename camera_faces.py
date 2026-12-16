"""Full-view face detection with adaptive YuNet and YOLOv8n-Face scans."""
import time
from hashlib import sha256
from pathlib import Path

import cv2
import numpy as np
from face_track import FaceBox

MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"
EXPECTED = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


class YuNet:
    def __init__(self):
        if sha256(MODEL.read_bytes()).hexdigest() != EXPECTED:
            raise ValueError("Unexpected YuNet model checksum")
        self.net = cv2.FaceDetectorYN.create(str(MODEL), "", (640, 480), .72, .3, 500)

    def detect(self, frame, scale=1.0):
        self.weak_tiny = False
        height, width = frame.shape[:2]
        if scale != 1:
            frame = cv2.resize(frame, None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
        self.net.setInputSize((frame.shape[1], frame.shape[0]))
        _, rows = self.net.detect(frame)
        if rows is None:
            return []
        faces = []
        for row in rows:
            if not np.isfinite(row).all():
                continue
            x, y, w, h = row[:4] / scale
            eyes = row[4:8].reshape(2, 2) / scale
            mouth = row[10:14].reshape(2, 2) / scale
            if abs(eyes[0, 0] - eyes[1, 0]) < .13*w or mouth[:, 1].mean() <= eyes[:, 1].mean():
                continue
            left, top = max(0, round(x)), max(0, round(y))
            right, bottom = min(width, round(x+w)), min(height, round(y+h))
            if min(right-left, bottom-top) >= 15 and (right-left)*(bottom-top) >= .75*w*h:
                if row[-1] >= .8:
                    faces.append(FaceBox((left, top, right-left, bottom-top), eyes))
                elif right - left < 30:
                    self.weak_tiny = True
        return faces


class CameraFaces:
    # Half resolution still gives YuNet a 28+ pixel face at this width.
    COMPACT_WIDTH = 56
    next_wide = next_search = 0.0

    def __init__(self):
        from yolo_faces import YoloFaces
        self.yolo = None
        self.fast = None
        cv2.setNumThreads(2)
        try:
            self.yolo = YoloFaces()
        except (OSError, ValueError, cv2.error) as exc:
            print(f"[face] YOLO unavailable: {exc}", flush=True)
        try:
            self.fast = YuNet()
        except (OSError, ValueError, cv2.error):
            if self.yolo is None:
                raise
        self.next_search = time.monotonic() + 1.5
        print(f"[face] YOLOv8n-Face ready: {self.yolo is not None}, YuNet ready: {self.fast is not None}", flush=True)

    def detect(self, frame, tracking=False, matches=None, face_width=0):
        compact = face_width >= self.COMPACT_WIDTH and matches is not None
        faces = []
        if self.fast is not None:
            # The camera frame used for identity checks stays at full resolution.
            # A bystander or a missed match always triggers a native retry.
            if compact:
                nearby = self.fast.detect(frame, scale=.5)
                if nearby and matches(nearby):
                    return nearby
            faces = self.fast.detect(frame)
            if faces and (matches is None or matches(faces)):
                if any(box[2] < 30 for box in faces):
                    self.next_wide = 0.0
                return faces

            # Use at most one expensive recovery pass per frame. A weak tiny
            # detection gets priority so that we can confirm a distant visitor.
            now = time.monotonic()
            search = self.yolo is not None and now >= self.next_search
            tiny = self.fast.weak_tiny or 0 < face_width < 30
            if not faces and now >= self.next_wide and (tiny or not search):
                enlarged = self.fast.detect(frame, scale=1.5)
                self.next_wide = 0.0 if enlarged else time.monotonic() + 1.5
                return enlarged
            if not search:
                return faces

        try:
            candidates = self.yolo.detect(frame, size=320 if compact else 640)
            # A face found only by YOLO needs consecutive confirmation frames.
            delay = 0 if candidates and not tracking else (1.0 if tracking else 3.0)
            self.next_search = time.monotonic() + delay
            self.next_wide = time.monotonic() + 0.6
            return candidates or faces
        except (ValueError, cv2.error) as exc:
            if self.fast is None:
                raise
            print(f"[face] YOLO inference failed, using YuNet: {exc}", flush=True)
            self.yolo = None
            return faces
