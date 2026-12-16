"""YOLOv8n-Face landmark model, decoded with OpenCV DNN and NumPy."""
from pathlib import Path
from hashlib import sha256

import cv2
import numpy as np
from face_track import FaceBox

MODEL = Path(__file__).resolve().parent / "models" / "yolov8n-face.onnx"


class YoloFaces:
    def __init__(self):
        if sha256(MODEL.read_bytes()).hexdigest() != "d22820ff253677420e56562f8351955f741bfed7ab4960cf74aed543f52afeb5":
            raise ValueError("YOLOv8n-Face checksum mismatch")
        self.net = cv2.dnn.readNetFromONNX(str(MODEL))
        self.outputs = self.net.getUnconnectedOutLayersNames()

    def detect(self, frame, size=640):
        height, width = frame.shape[:2]
        scale = size / max(height, width)
        w, h = round(width * scale), round(height * scale)
        # The three output heads support rectangular inputs aligned to 32.
        # A 640x480 frame can go directly into the network without black bars.
        cols_in, rows_in = (w + 31) // 32 * 32, (h + 31) // 32 * 32
        x, y = (cols_in-w)//2, (rows_in-h)//2
        canvas = cv2.resize(frame, (w,h)) if (w,h) != (width,height) else frame
        if (w, h) != (cols_in, rows_in):
            canvas = cv2.copyMakeBorder(canvas, y, rows_in-h-y, x, cols_in-w-x, cv2.BORDER_CONSTANT)
        self.net.setInput(cv2.dnn.blobFromImage(canvas, 1/255., swapRB=True))
        proposals = []
        for layer in self.net.forward(self.outputs):
            if layer.ndim != 4 or layer.shape[1] != 80:
                raise ValueError(f"Unexpected YOLO output: {layer.shape}")
            stride = rows_in / layer.shape[2]
            # Decode only cells with a positive face logit (probability > .5).
            rows, cols = np.where(layer[0,64] > 0)
            if not len(rows):
                continue
            cells = layer[0, :, rows, cols]
            bins = cells[:, :64].reshape(-1,4,16)
            weights = np.exp(bins - bins.max(axis=2, keepdims=True))
            dist = (weights @ np.arange(16)) / weights.sum(axis=2)
            centers = np.column_stack((cols,rows)) + .5
            lo = ((centers - dist[:,:2])*stride - (x,y)) / scale
            hi = ((centers + dist[:,2:])*stride - (x,y)) / scale
            scores = 1 / (1 + np.exp(-cells[:,64]))
            landmarks = cells[:,65:].reshape(-1,5,3)[:,:2,:2]
            eyes = ((landmarks*2 + centers[:,None,:] - .5)*stride - (x,y)) / scale
            for a,b,score,eye in zip(lo,hi,scores,eyes):
                left,top = np.maximum(0, np.rint(a)).astype(int)
                right,bottom = np.minimum((width,height),np.rint(b)).astype(int)
                if min(right-left,bottom-top) >= 15:
                    proposals.append((FaceBox((int(left),int(top),int(right-left),int(bottom-top)), eye), float(score)))
        if not proposals:
            return []
        boxes, scores = zip(*proposals)
        keep = cv2.dnn.NMSBoxes(boxes, scores, .5, .4)
        return [boxes[i] for i in np.asarray(keep).ravel()]
