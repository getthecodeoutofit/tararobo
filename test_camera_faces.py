"""Full-frame tests on a local portrait, without opening any hardware."""
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import Mock, call, patch

import cv2
import numpy as np

from camera_faces import CameraFaces
from face_track import FaceTrack


class CameraFaceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = find_spec("matplotlib")
        if not spec:
            raise unittest.SkipTest("Matplotlib sample unavailable")
        path = Path(spec.origin).parent / "mpl-data/sample_data/grace_hopper.jpg"
        portrait = cv2.imread(str(path))
        if portrait is None:
            raise unittest.SkipTest("Sample portrait unavailable")
        cls.face = portrait[78:352, 125:399]
        cls.detector = CameraFaces()

    def scene(self, *targets):
        image = np.full((480,640,3), 110, np.uint8)
        for x, y, size in targets:
            image[y:y+size,x:x+size] = cv2.resize(self.face, (size,size), interpolation=cv2.INTER_AREA)
        return image

    def test_edges(self):
        for x, y in [(0,0),(560,0),(0,400),(560,400),(280,200)]:
            with self.subTest(x=x, y=y):
                boxes = self.detector.detect(self.scene((x,y,80)))
                self.assertEqual(len(boxes), 1)
                a,b,w,h = boxes[0]
                self.assertTrue(a < x+40 < a+w and b < y+40 < b+h)

    def test_multiple_and_empty(self):
        self.assertEqual(self.detector.detect(self.scene()), [])
        self.assertEqual(len(self.detector.detect(self.scene((10,70,48),(450,200,150)))), 2)

    def test_yolo_rectangular_coordinates(self):
        if self.detector.yolo is None:
            self.skipTest("YOLO unavailable")
        for size in (640, 320):
            with self.subTest(size=size):
                frame = self.scene((510, 340, 120))
                boxes = self.detector.yolo.detect(frame, size=size)
                self.assertEqual(len(boxes), 1)
                x, y, w, h = boxes[0]
                self.assertTrue(x < 570 < x+w and y < 400 < y+h)

    def test_small_moving_face(self):
        track = FaceTrack()
        for i in range(5):
            image = self.scene((240+i*3,150,34))
            boxes = self.detector.detect(image)
            self.assertEqual(len(boxes), 1)
            track.update(cv2.cvtColor(image,cv2.COLOR_BGR2GRAY), boxes, i*.5)
            if i == 2:
                token = track.session
                self.assertIsNotNone(token)
            if i >= 2:
                self.assertIs(track.session, token)
                self.assertTrue(track.visible)

    def test_camera_to_greeting_and_session_reset(self):
        import person_detector as detector
        from visitor_greeting import Greeting

        live = self.scene((280, 150, 100))
        empty = self.scene()
        pixels = bytes(240*320*2)
        clock = Mock(return_value=0)
        cap = Mock()
        snapshots = []
        in_view = []
        stop = Mock()
        stop.is_set.return_value = False
        with patch.object(detector, "_stop_event", stop), patch.object(detector, "time") as timer, \
             patch.object(detector, "_face_state", (None, False, 0.0)), \
             patch.object(detector, "_person_present", False), patch.object(detector, "start"), \
             patch("visitor_greeting.threading.Thread.start") as starts:
            timer.monotonic = clock
            ui = Greeting(240)
            def stream():
                for now, frame in [(0,live), (.3,live), (.6,live), (5.59,empty),
                                   (5.6,empty), (6,live), (6.3,live), (6.6,live)]:
                    clock.return_value = now
                    yield True, frame
                    overlay = ui.overlay(pixels, now)
                    snapshots.append((ui.visit, overlay != pixels))
                    in_view.append(detector.face_in_view())
                raise EOFError
            cap.read.side_effect = stream()
            with self.assertRaises(EOFError):
                detector._watch(cap, "sample", True, self.detector)
            self.assertEqual(starts.call_count, 3)  # warm-up and two visitor threads
            self.assertEqual(in_view, [False, False, True, False, False, False, False, True])
            first = snapshots[2][0]
            self.assertTrue(snapshots[2][1])
            self.assertIs(first, snapshots[3][0])
            self.assertEqual(snapshots[4], (None, False))
            self.assertTrue(first.cancel.is_set())
            self.assertTrue(snapshots[-1][1])
            self.assertIsNot(first, snapshots[-1][0])

    def test_same_visitor_across_view(self):
        track = FaceTrack()
        positions = [(0, 0)]*3 + [(560, 400), (560, 0), (0, 400), (280, 200)]
        for i, (x, y) in enumerate(positions):
            frame = self.scene((x, y, 80))
            gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
            boxes = self.detector.detect(frame, tracking=i >= 3,
                matches=(lambda candidates: track.match(gray, candidates) is not None) if i >= 3 else None)
            track.update(gray, boxes, i * .5)
            if i == 2:
                visitor = track.session
                self.assertIsNotNone(visitor)
            if i >= 2:
                self.assertIs(track.session, visitor)
                self.assertIsNotNone(track.position)
                self.assertAlmostEqual(track.position[0], (x+40)/640, delta=.04)
                self.assertAlmostEqual(track.position[1], (y+40)/480, delta=.04)


class DetectionScheduleTests(unittest.TestCase):
    def setUp(self):
        camera = CameraFaces.__new__(CameraFaces)
        camera.fast, camera.yolo = Mock(), Mock()
        camera.fast.weak_tiny = False
        self.camera = camera
        self.frame = object()

    def test_bystander_does_not_hide_visitor(self):
        camera = self.camera
        visitor, other = (0, 10, 48, 48), (250, 50, 125, 125)
        camera.fast.detect.return_value = [other]
        camera.yolo.detect.return_value = [other, visitor]
        boxes = camera.detect(self.frame, tracking=True, matches=lambda found: visitor in found)
        self.assertIn(visitor, boxes)
        camera.yolo.detect.assert_called_once()

    def test_compact_scan_requires_original_identity(self):
        visitor, other = (0, 10, 80, 80), (250, 50, 125, 125)
        camera = self.camera
        camera.fast.detect.side_effect = [[visitor], [other], [visitor, other]]
        for _ in range(2):
            found = camera.detect(self.frame, tracking=True, face_width=80,
                                  matches=lambda boxes: visitor in boxes)
            self.assertIn(visitor, found)
        self.assertEqual(camera.fast.detect.call_args_list, [
            call(self.frame, scale=.5), call(self.frame, scale=.5), call(self.frame)])
        camera.yolo.detect.assert_not_called()

    def test_recovery_passes_are_separate_and_rate_limited(self):
        camera = self.camera
        camera.fast.detect.return_value = []
        camera.yolo.detect.return_value = []
        camera.fast.weak_tiny = True
        with patch("camera_faces.time.monotonic", return_value=1):
            camera.detect(self.frame)
            camera.yolo.detect.assert_not_called()
            self.assertEqual(camera.fast.detect.call_count, 2)
            camera.detect(self.frame)
            camera.detect(self.frame)
            camera.yolo.detect.assert_called_once_with(self.frame, size=640)
            self.assertEqual(camera.fast.detect.call_count, 4)

    def test_yolo_only_face_can_confirm_without_cooldown(self):
        visitor = (20, 80, 42, 42)
        camera = self.camera
        camera.fast.detect.return_value = []
        camera.yolo.detect.return_value = [visitor]
        with patch("camera_faces.time.monotonic", return_value=1):
            for _ in range(3):
                self.assertEqual(camera.detect(self.frame), [visitor])
        self.assertEqual(camera.yolo.detect.call_count, 3)
