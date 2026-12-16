"""Offline timing and isolation checks for the reception kiosk."""
import io
import os
import subprocess
import sys
import threading
import unittest
from concurrent.futures import Future
from types import SimpleNamespace
from unittest.mock import patch, Mock

import cv2
import numpy as np

from aux_voice import Visit
from face_track import FaceBox, FaceTrack
import speech_input as mic


class PipelineTests(unittest.TestCase):
    def test_alignment_under_tilt(self):
        face = np.random.default_rng(10).integers(0, 256, (160,160), dtype=np.uint8)
        face = cv2.GaussianBlur(face,(9,9),0)
        eyes = np.float32([[60,67],[100,67]])
        tilt = cv2.getRotationMatrix2D((80,80), 17, 1.0)
        rotated = cv2.warpAffine(face, tilt, (160,160))
        moved = cv2.transform(eyes[None], tilt)[0]
        tr = FaceTrack()
        for i in range(3):
            tr.update(face, [FaceBox((24,24,112,112), eyes)], i)
        old = tr.session
        match = FaceBox((24,24,112,112), moved)
        self.assertIsNotNone(tr.match(rotated,[match]))
        tr.update(rotated,[match],3)
        self.assertIsNotNone(old)
        self.assertIs(tr.session,old)
        self.assertTrue(tr.visible)

    def test_final_request_reused(self):
        speech = mic.sr.AudioData(bytes(640),16000,2)
        speech.final_request = Future()
        speech.final_request.set_result("Where is the cafeteria?")
        with patch.object(mic.sr.Recognizer, "recognize_google") as remote:
            self.assertEqual(mic.transcribe(speech),"Where is the cafeteria?")
            remote.assert_not_called()

    def test_resume_after_pause_discards_early_preview(self):
        frame = mic.sr.AudioData(bytes(640),16000,2)
        rec = mic.SpeechFrames(Mock(),threading.Event(),lambda:True,lambda:True)
        def samples(source):
            rec.quiet = 20
            rec.last_voice = 12
            yield frame
            rec.last_voice = 15
            rec.quiet = 0
            yield frame
        rec.listen = samples
        source = SimpleNamespace(SAMPLE_RATE=16000,SAMPLE_WIDTH=2)
        with patch.object(mic,'transcribe',return_value="partial"):
            audio = mic.phrase(rec,source,threading.Event(),Mock())
        self.assertFalse(audio.final_text)
        self.assertIsNone(audio.final_request)

    def test_old_answer_suppressed(self):
        v = Visit()
        llm = Mock()
        def finish(*args,**kwargs):
            v.cancel.set()
            return "Old answer"
        llm.ask_llm.side_effect = finish
        with patch.object(mic,"capture",return_value=object()), patch.object(mic,"transcribe",return_value="question"), \
             patch.dict(sys.modules,{"llm":llm}), patch.object(v,"speak") as speak:
            v.question([])
            speak.assert_not_called()

    def test_raw_playback_cached_only_in_same_visit(self):
        engine = Mock()
        engine.sample_rate = 16000
        engine.pcm_sentences.side_effect = lambda *_: iter([bytes(3200),bytes(6400)])
        launch = subprocess.Popen
        def sink(command, **kw):
            self.assertEqual(command[0], "aplay")
            return launch(["cat"], stdout=subprocess.DEVNULL, **kw)
        with patch("aux_voice.voice",engine),patch("aux_voice.subprocess.Popen",side_effect=sink):
            first = Visit()
            first.speak("Test")
            first.speak("Test")
            self.assertEqual(engine.pcm_sentences.call_count,1)
            Visit().speak("Test")
            self.assertEqual(engine.pcm_sentences.call_count,2)


class ReplyStreamingTests(unittest.TestCase):
    """The AUX process is real, but is fed into cat instead of the speakers."""

    def setUp(self):
        from tempfile import TemporaryFile
        self.visit = Visit()
        self.pcm = TemporaryFile()
        self.addCleanup(self.pcm.close)
        self.engine = Mock(sample_rate=16000)
        self.engine.pcm_sentences.side_effect = lambda text, active: iter([text.encode()])
        self.provider = Mock()
        self.history = []
        launch = subprocess.Popen
        def sink(command, **kwargs):
            self.assertEqual(command[0:2], ["aplay", "-q"])
            return launch(["cat"], stdout=self.pcm, **kwargs)
        self.player = self.enterContext(patch("aux_voice.subprocess.Popen", side_effect=sink))
        self.enterContext(patch("aux_voice.voice", self.engine))
        self.enterContext(patch.dict(sys.modules, {"llm": self.provider}))

    def reply(self, provider):
        import time
        self.provider.ask_llm.side_effect = provider
        self.visit.answer("Test question", self.history, time.monotonic())

    def test_play_before_answer_complete_and_repeat(self):
        import time
        observed = []
        def stream(question, history, on_sentence, active):
            on_sentence("First.")
            deadline = time.monotonic() + 3
            while not os.fstat(self.pcm.fileno()).st_size and time.monotonic() < deadline:
                time.sleep(.01)
            observed.append(os.fstat(self.pcm.fileno()).st_size)
            on_sentence("Second.")
            answer = "First. Second."
            history.append(dict(question=question, answer=answer))
            return answer

        def repeat(question, history, on_sentence, active):
            answer = history[-1]["answer"]
            on_sentence(answer)
            return answer

        self.reply(stream)
        self.assertEqual(observed, [len("First.")])
        self.assertEqual(self.visit.caption, ("Tara answering", "Test question"))
        self.assertEqual(self.player.call_count, 1)
        self.reply(repeat)
        self.assertEqual(self.engine.pcm_sentences.call_count, 2)
        self.assertEqual(self.player.call_count, 2)
        self.pcm.seek(0)
        self.assertEqual(self.pcm.read(), b"First.Second." * 2)

    def test_cancel_during_synthesis(self):
        def synth(text, active):
            self.visit.cancel.set()
            return iter([b"expired"])
        self.engine.pcm_sentences.side_effect = synth
        def send(question, history, on_sentence, active):
            on_sentence("Late audio.")
            return "Late audio."
        self.reply(send)
        self.player.assert_not_called()
        self.assertEqual(self.visit.last_audio, (None, ()))

    def test_interrupted_stream_does_not_cache_or_duplicate_audio(self):
        def broken(question, history, on_sentence, active):
            on_sentence("Partial.")
            raise TimeoutError
        self.reply(broken)
        self.assertEqual(self.visit.last_audio, (None, ()))
        self.assertEqual(self.player.call_count, 1)
        self.pcm.seek(0)
        self.assertEqual(self.pcm.read(), b"Partial.")

    def test_provider_failure_and_recovery(self):
        self.reply(TimeoutError)
        self.pcm.seek(0)
        self.assertIn(b"can't get that answer", self.pcm.read())
        self.assertFalse(self.history)
        self.reply(lambda *args, **kwargs: "Recovered.")
        self.assertEqual(self.visit.last_audio[0], "Recovered.")


class VoiceWorkerTests(unittest.TestCase):
    def test_ipc_discards_cancelled_answer_before_reuse(self):
        from multiprocessing.connection import Pipe
        from voice_worker import Piper, serve
        engine = SimpleNamespace(_SAMPLE_RATE=16000,
                                 pcm_sentences=lambda text, active: iter([text.encode(), b"tail"]))
        piper = Piper()
        piper._process = Mock()
        piper._process.poll.return_value = None
        piper._pipe, child = Pipe()
        def worker():
            with child:
                try:
                    serve(child)
                except EOFError:
                    pass
        with patch.dict(sys.modules, {"tts_utils": engine}):
            thread = threading.Thread(target=worker, daemon=True)
            thread.start()
            try:
                cancel = threading.Event()
                it = piper.pcm_sentences("old", lambda: not cancel.is_set())
                self.assertEqual(next(it), b"old")
                cancel.set()
                self.assertEqual(list(it), [])
                self.assertEqual(list(piper.pcm_sentences("new", lambda: True)), [b"new", b"tail"])
                self.assertEqual(piper.sample_rate, 16000)
            finally:
                piper.close()
                thread.join(timeout=2)
                self.assertFalse(thread.is_alive())

    def test_filter_matches_original_stream_and_resets(self):
        from scipy.signal import butter, sosfilt
        from speech_filter import SpeechFilter, filter_reference
        random = np.random.default_rng(21)
        samples = random.integers(-32768, 32768, 16000, dtype=np.int16)
        band = butter(4, (110, 6800), btype="bandpass", fs=16000, output="sos")
        expected = sosfilt(band, samples)
        dsp = SpeechFilter()
        actual = np.concatenate([dsp.process(x) for x in samples.reshape(-1, 320)])
        np.testing.assert_allclose(actual, expected, atol=.0001, rtol=0)
        np.testing.assert_allclose(filter_reference(samples[:-1]), expected[:-1], atol=.005, rtol=0)
        dsp.reset()
        self.assertFalse(dsp.process(np.zeros(320)).any())


if __name__ == "__main__":
    unittest.main()
