"""Short-lived OpenCV face matching for one conversation at a time."""
import cv2
import numpy as np


class FaceBox(tuple):
    """An ordinary (x, y, width, height) box with optional eye coordinates."""
    def __new__(cls, box, eyes):
        obj = super().__new__(cls, box)
        obj.eyes = np.asarray(eyes, dtype=np.float32).reshape(2, 2).copy()
        return obj


class FaceTrack:
    # Starting thresholds for the Pi camera. Lower LBPH distance is better.
    MAX_DISTANCE = 54
    MIN_CORRELATION = 0.48
    GRACE = 5.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = self.points = None
        self._match_frame = None
        self._match_boxes = None
        self._matched = None
        self.model = self.box = self.last_seen = None
        self.reference = None
        self.hits = 0
        self.session = None
        self.visible = False
        self.position = None
        self.conflict = False

    @staticmethod
    def crop(gray, box):
        x, y, w, h = map(int, box)
        eyes = getattr(box, "eyes", None)
        image = None
        if eyes is not None:
            left, right = sorted(eyes, key=lambda point: point[0])
            dx, dy = right - left
            span = np.hypot(dx, dy)
            # Normalize tilt, scale and translation across both detectors.
            if .22*w < span < .65*w and dx > .75*span:
                a, b = np.array([dx, dy]) * (40.0 / (span * span))
                matrix = np.array([[a, b], [-b, a]], np.float32)
                offset = (56, 43) - matrix @ ((left + right) * .5)
                image = cv2.warpAffine(gray, np.column_stack((matrix, offset)),
                                       (112, 112), borderMode=cv2.BORDER_REPLICATE)
        if image is None:
            image = cv2.resize(gray[y:y+h, x:x+w], (112, 112))
        return cv2.equalizeHist(cv2.GaussianBlur(image, (3, 3), 0))

    def enroll(self, gray, box, now):
        image = self.crop(gray, box)
        self.model = cv2.face.LBPHFaceRecognizer_create(2, 8, 6, 6)
        self.model.train([image], np.array([0], np.int32))
        self.reference = cv2.GaussianBlur(image, (11, 11), 0)[16:96, 16:96].copy()
        self.box, self.hits, self.last_seen = box, 1, now

    def match(self, gray, boxes):
        # The detector and tracker consult the same candidates on this frame.
        if self._match_frame is gray and self._match_boxes is boxes:
            return self._matched
        self._match_frame, self._match_boxes = gray, boxes
        self._matched = self._compare(gray, boxes)
        return self._matched

    def _compare(self, gray, boxes):
        matches = []
        for box in boxes:
            image = self.crop(gray, box)
            _, distance = self.model.predict(image)
            if distance > 65:
                continue
            blurred = cv2.GaussianBlur(image, (11, 11), 0)
            correlation = cv2.matchTemplate(blurred[8:104, 8:104], self.reference,
                                            cv2.TM_CCOEFF_NORMED).max()
            # Permit normal pose changes anywhere in the frame, but require
            # the original appearance match when people cross or change places.
            x, y, w, h = self.box
            a, b, c, d = box
            single = len(boxes) == 1 and not self.conflict and .65 < c/w < 1.55
            strong = distance <= self.MAX_DISTANCE and correlation >= self.MIN_CORRELATION
            if strong or (single and distance <= 65 and correlation >= .70):
                matches.append((distance / self.MAX_DISTANCE + 1 - correlation, box))
        matches.sort(key=lambda pair: pair[0])
        if not matches or (len(matches) > 1 and matches[1][0] - matches[0][0] < 0.12):
            return None
        return matches[0][1]

    def seed_points(self, gray):
        # Track features inside the face, excluding the background and hair.
        x, y, w, h = map(int, self.box)
        mask = np.zeros((h, w), np.uint8)
        cv2.ellipse(mask, (w//2, h//2), (w//3, h//3), 0, 0, 360, 255, -1)
        spacing = min(4, max(2, min(w, h) // 12))
        self.points = cv2.goodFeaturesToTrack(gray[y:y+h, x:x+w], 50, .015, spacing, mask=mask)
        if self.points is not None:
            self.points += (x,y)
        self.previous = gray

    def follow(self, gray, boxes):
        if (self.previous is None or self.previous.shape != gray.shape
                or self.conflict or len(boxes) > 1):
            return False
        if self.points is None:
            self.seed_points(self.previous)
        if self.points is None or len(self.points) < 8:
            return False
        # Forward/backward optical flow rejects points that jump to a passerby.
        opts = dict(winSize=(17, 17), maxLevel=2)
        moved, ok, error = cv2.calcOpticalFlowPyrLK(self.previous, gray, self.points, None, **opts)
        back, reverse, _ = cv2.calcOpticalFlowPyrLK(gray, self.previous, moved, None, **opts)
        valid = ((ok & reverse).ravel().astype(bool) & (error.ravel() < 24) &
                 (np.linalg.norm((back-self.points).reshape(-1, 2), axis=1) < 1.5))
        if valid.sum() < max(8, len(self.points)*.5):
            return False
        delta = (moved-self.points).reshape(-1, 2)
        dx, dy = np.median(delta[valid], axis=0)
        x, y, w, h = self.box
        valid &= np.linalg.norm(delta - (dx, dy), axis=1) < max(3, w*.08)
        if valid.sum() < 8 or abs(dx) > w*.6 or abs(dy) > h*.6:
            return False
        x, y = round(x+dx), round(y+dy)
        if x < 0 or y < 0 or x+w > gray.shape[1] or y+h > gray.shape[0]:
            return False
        if len(boxes):
            a, b, c, d = boxes[0]
            if abs(a+c/2-x-w/2) > w*.4 or abs(b+d/2-y-h/2) > h*.4:
                return False
        self.box = (x, y, w, h)
        self.points, self.previous = moved[valid], gray
        return True

    def mark_in_view(self, shape):
        """Store the matched face center as fractions of the complete frame."""
        x, y, w, h = self.box
        self.position = (float((x + w/2) / shape[1]), float((y + h/2) / shape[0]))

    def update(self, gray, boxes, now, *, captured=None):
        self.visible = False
        self.position = None
        # Use the capture timestamp for sightings and the current clock for
        # expiry. A slow inference must never extend or revive an expired visit.
        seen = now if captured is None else captured
        if self.last_seen is not None and now >= self.last_seen + self.GRACE:
            self.reset()
        if now >= seen + self.GRACE:
            return
        if self.model is None:
            if len(boxes):
                self.enroll(gray, max(boxes, key=lambda b: b[2] * b[3]), seen)
            return
        matched = self.match(gray, boxes) if len(boxes) else None
        if matched is not None:
            self.conflict = False
            self.box, self.last_seen = matched, seen
            self.hits += 1
            if self.hits >= 3:
                if self.session is None:
                    self.session = object()
                # cvtColor supplies a fresh image on every frame. Extract
                # tracking points only if the next identity check misses.
                self.previous, self.points = gray, None
                self.mark_in_view(gray.shape)
                self.visible = True
        elif self.session is None:
            self.reset()
            return
        elif self.follow(gray, boxes):
            self.visible = True
            if len(boxes):
                self.mark_in_view(gray.shape)
            # Motion can bridge a short gap, but only an appearance match
            # refreshes the deadline for the current visitor.
        else:
            if len(boxes):
                self.conflict = True
            # Keep voice and captions live during a gap, but don't hand a
            # conversation to a different face while awaiting the original.
            self.visible = not self.conflict
