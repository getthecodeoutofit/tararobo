"""Offline checks using synthetic image patches, without camera or GPIO access."""
import unittest
from unittest.mock import patch

import cv2
import numpy as np

from face_track import FaceTrack
from aux_voice import Visit


class TestFaceTrack(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(21)
        self.a, self.b = [cv2.GaussianBlur(rng.integers(0, 256, (112,112), np.uint8),
                                          (9, 9), 0) for _ in range(2)]
        self.left = (0, 0, 112, 112)
        self.right = (112, 0, 112, 112)
        self.track = FaceTrack()
        for i in range(3):
            self.track.update(self.a, [self.left], i * .2)
        self.session = self.track.session
        self.assertIsNotNone(self.session)

    def test_swap_and_return(self):
        frame = np.hstack((self.b, cv2.add(self.a, 15)))
        self.track.update(frame, [self.left, self.right], 1)
        self.assertEqual(self.track.box, self.right)
        self.track.update(frame, [self.left], 2)
        self.assertFalse(self.track.visible)
        self.track.update(frame, [self.right], 3)
        self.assertIs(self.session, self.track.session)
        self.assertTrue(self.track.visible)

    def test_ambiguous_and_replacement(self):
        self.track.update(np.hstack((self.a, self.a)), [self.left, self.right], 1)
        self.assertFalse(self.track.visible)
        self.track.update(self.b, [self.left], 2)
        self.assertFalse(self.track.visible)
        self.assertIs(self.session, self.track.session)
        for i in range(3):
            self.track.update(self.b, [self.left], 5.4 + i * .2)
        self.assertIsNot(self.session, self.track.session)
        self.assertTrue(self.track.visible)
        empty = np.zeros_like(self.b)
        self.track.update(empty, [], 6)
        self.track.update(empty, [], 10.9)
        self.assertIsNone(self.track.model)
        self.assertIsNone(self.track.reference)
        self.assertIsNone(self.track.session)

    def test_missing_detections_and_conflict(self):
        empty = np.zeros_like(self.a)
        self.track.update(empty, [], 1.5)
        self.assertTrue(self.track.visible)
        self.track.update(empty, [], 3.5)
        self.assertTrue(self.track.visible)
        self.track.update(self.a, [self.left], 4.5)
        self.assertIs(self.track.session, self.session)
        self.assertTrue(self.track.visible)
        self.track.update(self.b, [self.left], 4.7)
        self.track.update(self.b, [], 4.9)
        self.assertFalse(self.track.visible)

    def test_optical_flow_during_detector_gap(self):
        for i in range(1, 6):
            moved = cv2.warpAffine(self.a, np.float32([[1,0,i],[0,1,0]]), (128,112))
            # A stable camera resolution is required for optical flow.
            if i == 1:
                self.track.seed_points(np.pad(self.a, ((0,0),(0,16))))
            self.track.update(moved, [], i)
            self.assertTrue(self.track.visible)
            self.assertIs(self.session, self.track.session)
        self.assertGreater(self.track.box[0], 2)

    def test_return_before_deadline_refreshes_session(self):
        self.track.update(np.zeros_like(self.a), [], 5.399)
        self.assertTrue(self.track.visible)
        self.track.update(self.a, [self.left], 5.399)
        self.track.update(np.zeros_like(self.a), [], 9.0)
        self.assertTrue(self.track.visible)
        self.assertIs(self.track.session, self.session)

    def test_motion_cannot_extend_timeout(self):
        for t in (1, 2, 3, 4, 5.399):
            self.track.update(self.a, [], t)
            self.assertTrue(self.track.visible)
        self.track.update(self.a, [], 5.4)
        self.assertIsNone(self.track.session)
        for t in (5.5, 5.7, 5.9):
            self.track.update(self.a, [self.left], t)
        self.assertIsNotNone(self.track.session)
        self.assertIsNot(self.track.session, self.session)

    def test_optical_flow_with_unmatched_box_cannot_extend_timeout(self):
        with patch.object(self.track, "follow", return_value=True):
            self.track.update(self.b, [self.left], 4.8)
            self.assertIs(self.session, self.track.session)
            self.track.update(self.b, [self.left], 5.4)
            self.assertIsNone(self.track.session)

    def test_slow_inference_uses_capture_time_for_deadline(self):
        self.track.update(self.a, [self.left], 3.5, captured=1.0)
        self.assertEqual(self.track.last_seen, 1.0)
        self.track.update(self.a, [self.left], 6.0, captured=5.9)
        self.assertIsNone(self.track.session)
        self.assertEqual(self.track.hits, 1)
        self.track.update(self.a, [self.left], 12.0, captured=6.5)
        self.assertIsNone(self.track.model)

    def test_stalled_camera_expires_voice_session(self):
        import person_detector as detector
        with patch.object(detector, "_face_state", (self.session, True, 5.4)):
            with patch.object(detector.time, "monotonic", return_value=5.399):
                self.assertTrue(detector.same_session(self.session))
            with patch.object(detector.time, "monotonic", return_value=5.4):
                self.assertFalse(detector.same_session(self.session))
                self.assertEqual(detector.face_state(), (None, False))

    def test_greeting_only_restarts_after_expiry(self):
        import person_detector as detector
        from visitor_greeting import Greeting
        with patch.object(detector, "start"), patch("visitor_greeting.threading.Thread.start"), \
             patch.object(detector, "face_state") as state:
            lcd = Greeting(240)
            frame = bytes(240*320*2)
            state.return_value = (self.session, True)
            lcd.overlay(frame, 0)
            first = lcd.visit
            first.show("Listening...", "Old question")
            lcd.overlay(frame, 4.999)
            self.assertIs(lcd.visit, first)
            state.return_value = (None, False)
            self.assertEqual(lcd.overlay(frame, 5), frame)
            self.assertTrue(first.cancel.is_set())
            self.assertFalse(first.in_session())
            state.return_value = (object(), True)
            lcd.overlay(frame, 6)
            self.assertIsNot(lcd.visit, first)
            self.assertIsNone(lcd.visit.caption)
            self.assertEqual(lcd.started, 6)

    def test_voice_survives_missed_detection(self):
        from unittest.mock import Mock
        visible = Mock(side_effect=[True, False, True])
        visitor = Visit(visible=visible, connected=lambda: True)
        with patch("aux_voice.subprocess.Popen") as launch, patch.object(visitor.cancel, "wait", return_value=False):
            player = launch.return_value.__enter__.return_value
            player.poll.side_effect = [None, None, 0]
            player.returncode = 0
            visitor.play("greeting.wav")
            player.terminate.assert_not_called()
            self.assertTrue(visitor.wait_for_match())

    def test_utterance_survives_detector_gap(self):
        from types import SimpleNamespace
        import threading
        import speech_input as mic
        from unittest.mock import Mock
        chunk = mic.sr.AudioData(bytes(2048), 16000, 2)
        recognizer = Mock()
        recognizer.listen.return_value = [chunk]*4
        source = SimpleNamespace(SAMPLE_RATE=16000, SAMPLE_WIDTH=2, stream=None)
        data = mic.phrase(recognizer, source, threading.Event(), Mock(),
                          Mock(side_effect=[True,False,False,True]), lambda: True)
        self.assertEqual(len(data.frame_data), 8192)
        recognizer.listen.return_value = [chunk]*4
        result = mic.phrase(recognizer, source, threading.Event(), Mock(),
                            lambda: True, Mock(side_effect=[True, False]))
        self.assertIsNone(result)

    def test_goodbye_and_lost_face(self):
        visitor = Visit()
        history = [{"question": "Hello", "answer": "Hi"}]
        with patch("speech_input.capture", return_value=object()), \
             patch("speech_input.transcribe", return_value="Goodbye!") as stt, \
             patch.object(visitor, "speak") as speak:
            visitor.visible = lambda: False
            visitor.question(history)
            stt.assert_not_called()
            visitor.visible = lambda: True
            visitor.question(history)
            speak.assert_called_once_with("Goodbye!")
            self.assertTrue(visitor.finished)
            self.assertFalse(history)


if __name__ == "__main__":
    unittest.main()
