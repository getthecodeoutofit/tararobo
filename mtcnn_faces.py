"""Full-frame neural detection for the Logitech camera."""
import cv2
import numpy as np


class CameraFaces:
    def __init__(self):
        import torch
        from facenet_pytorch import MTCNN

        torch.set_num_threads(2)
        self.net = MTCNN(keep_all=True, min_face_size=20, device="cpu",
                         thresholds=[0.6, 0.7, 0.85]).eval()

    def detect(self, frame):
        height, width = frame.shape[:2]
        # Retain the entire view. Padding allows the pyramid to examine windows
        # centered near an edge without introducing reflected duplicate faces.
        pad = 24
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        rgb = cv2.copyMakeBorder(rgb, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
        boxes, scores, landmarks = self.net.detect(rgb, landmarks=True)
        if boxes is None:
            return []
        faces = []
        for box, score, points in zip(boxes, scores, landmarks):
            if score < .94:
                continue
            x1, y1, x2, y2 = np.asarray(box, dtype=float) - pad
            pts = np.asarray(points, dtype=float) - pad
            if not np.isfinite(pts).all() or not np.isfinite([x1,y1,x2,y2]).all():
                continue
            # Require plausible eye and mouth geometry at every scale.
            if pts[1, 0] - pts[0, 0] < .14 * (x2-x1) or pts[3:, 1].mean() <= pts[:2, 1].mean():
                continue
            x, y = max(0, round(x1)), max(0, round(y1))
            w, h = min(width, round(x2))-x, min(height, round(y2))-y
            if min(w, h) >= 16 and w*h >= .75 * (x2-x1)*(y2-y1):
                faces.append((x,y,w,h))
        return faces
