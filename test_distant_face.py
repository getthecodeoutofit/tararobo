"""Exercise the actual OpenCV cascade using Matplotlib's local sample portrait."""
import unittest
from importlib.util import find_spec
from pathlib import Path

import cv2
import numpy as np

from face_track import FaceTrack
from person_detector import visitor_faces


class TestDistantFace(unittest.TestCase):
    def test_approaching_visitor(self):
        spec = find_spec("matplotlib")
        if spec is None:
            self.skipTest("Matplotlib sample portrait unavailable")
        sample = Path(spec.origin).parent / "mpl-data/sample_data/grace_hopper.jpg"
        if not sample.exists():
            self.skipTest("Sample portrait unavailable")
        image = cv2.imread(str(sample), cv2.IMREAD_GRAYSCALE)
        track = FaceTrack()
        session = None
        for i, width in enumerate([60, 60, 60, 63, 66, 69, 75, 80, 92, 110, 130, 155]):
            gray = np.full((480, 640), 125, dtype=np.uint8)
            height = round(width * image.shape[0] / image.shape[1])
            gray[130:130+height, 200:200+width] = cv2.resize(
                image, (width, height), interpolation=cv2.INTER_AREA)
            track.update(gray, visitor_faces(gray), i * .3)
            if i == 2:
                session = track.session
                self.assertIsNotNone(session)
                self.assertLess(track.box[2], 33)
            if i >= 2:
                self.assertIs(track.session, session)
                self.assertTrue(track.visible)

    def test_empty_frame(self):
        self.assertEqual(len(visitor_faces(np.full((480, 640), 125, dtype=np.uint8))), 0)
