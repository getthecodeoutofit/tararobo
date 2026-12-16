"""Local speech-trigger tests. No audio is uploaded."""
import io
import os
import threading
import unittest
import wave
from concurrent.futures import Future
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import logitech
import speech_input as mic


class PCMStream(io.BytesIO):
    def read(self, frames):
        return super().read(frames * 2)


class Recording(mic.sr.AudioSource):
    SAMPLE_WIDTH = 2
    SAMPLE_RATE = 16000
    CHUNK = 512

    def __init__(self, samples):
        self.stream = PCMStream(samples.astype('<i2').tobytes())

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.stream.close()


class DistanceTest(unittest.TestCase):
    def setUp(self):
        with wave.open(str(Path(__file__).with_name('greeting.wav'))) as f:
            self.words = np.frombuffer(f.readframes(40000), dtype='<i2')
        t = np.arange(96000) / 16000
        self.room = 450*np.sin(2*np.pi*50*t) + np.random.default_rng(5).normal(0, 22, len(t))

    def test_room_noise_alone(self):
        for level in (1, 12):
            with Recording(self.room * level) as source:
                frames = mic.SpeechFrames(lambda *_: None, threading.Event(), lambda: True, lambda: True)
                self.assertEqual(list(frames.listen(source)), [])

    def test_continuous_background_after_question(self):
        for floor in (450, 990):
            samples = np.random.default_rng(123).normal(0, floor, 160000)
            samples[9600:49600] += self.words * .6
            samples[49600:] *= 1.8
            with Recording(samples) as source:
                frames = mic.SpeechFrames(lambda *_: None, threading.Event(), lambda: True, lambda: True)
                chunks = list(frames.listen(source))
                self.assertTrue(chunks)
                self.assertLess(source.stream.tell(), 16000 * 2 * 6)

    def test_distant_voice_over_steady_noise(self):
        samples = np.random.default_rng(123).normal(0, 500, len(self.room))
        samples[16000:56000] += self.words * .04
        with Recording(samples) as source:
            frames = mic.SpeechFrames(Mock(), threading.Event(), lambda: True, lambda: True)
            detected = frames.listen(source)
            self.assertGreaterEqual(len(next(detected).frame_data), 16000)
            self.assertLess(source.stream.tell(), 1.5 * 32000)
            list(detected)
            self.assertGreater(source.stream.tell(), 3.5 * 32000)

    def test_conflicting_face_discards_an_active_question(self):
        samples = self.room.copy()
        samples[9600:49600] += self.words * .5
        with Recording(samples) as source, patch.object(mic, "transcribe") as stt:
            active = lambda: source.stream.tell() < 32000
            cancel = threading.Event()
            frames = mic.SpeechFrames(Mock(), cancel, active, lambda: True)
            self.assertIsNone(mic.phrase(frames, source, cancel, Mock(), active, lambda: True))
            self.assertTrue(frames.interrupted)
            stt.assert_not_called()

    def test_quiet_speech(self):
        for scale in (.01, .025, .7):
            with self.subTest(scale=scale):
                samples = self.room.copy()
                samples[9600:49600] += self.words * scale
                with patch.object(mic, 'alsa_microphone') as device, patch.object(mic,'transcribe',return_value='preview'):
                    device.return_value = Recording(samples)
                    audio = mic.capture(threading.Event(),lambda *_:None)
                self.assertGreater(len(audio.frame_data), 32000)
                self.assertLessEqual(mic.audioop.max(mic.normalize(audio).frame_data, 2), 28001)

    def test_question_during_greeting(self):
        wav = Path(__file__).with_name("greeting.wav")
        for visitor in (False, True):
            welcome = Mock()
            welcome.begin.return_value = mic.GreetingEcho(wav)
            welcome.playing.return_value = True
            samples = np.zeros(64000)
            samples[1600:41600] = self.words * .23
            if visitor:
                samples[8000:32000] += self.words[16000:40000] * .55
            with Recording(samples) as source:
                frames = mic.SpeechFrames(lambda *_:None, threading.Event(), lambda:True, lambda:True, welcome)
                chunks = list(frames.listen(source))
                self.assertEqual(bool(chunks), visitor)
                self.assertEqual(welcome.stop.called, visitor)
                if visitor:
                    self.assertGreater(sum(len(chunk.frame_data) for chunk in chunks), 2 * 32000)

    def test_reflected_greeting_with_room_noise(self):
        welcome = Mock()
        welcome.begin.return_value = mic.GreetingEcho(Path(__file__).with_name("greeting.wav"))
        welcome.playing.side_effect = lambda: not welcome.stop.called
        samples = np.random.default_rng(123).normal(0, 120, 64000)
        for delay, level in ((1600, .18), (1700, .09), (1900, .045)):
            samples[delay:delay+len(self.words)] += self.words * level
        samples = np.convolve(samples, [.25, .45, .3])[:64000]
        with Recording(samples) as source:
            frames = mic.SpeechFrames(Mock(), threading.Event(), lambda: True, lambda: True, welcome)
            self.assertEqual(list(frames.listen(source)), [])
            welcome.stop.assert_not_called()

    def test_first_question_and_followup(self):
        import sys
        from aux_voice import Visit, Welcome
        visit = Visit()
        visit.welcome = Welcome()
        history = []
        llm = Mock()
        def answer(question, history, **kwargs):
            history.append({"question":question, "answer":"test answer"})
            return "test answer"
        llm.ask_llm.side_effect = answer
        samples = self.room.copy()
        samples[9600:49600] += self.words * .5
        with patch.object(mic, "alsa_microphone") as device, \
             patch.object(mic, "transcribe", return_value="Where is reception?"), \
             patch("aux_voice.subprocess.Popen") as launch, patch.object(visit,"speak") as speak, \
             patch.dict(sys.modules, {"llm":llm}):
            launch.return_value.poll.return_value = None
            for _ in range(2):
                device.return_value = Recording(samples)
                visit.question(history)
            self.assertEqual(len(history), 2)
            self.assertEqual(speak.call_count, 2)
            self.assertEqual(launch.call_count, 1)
            launch.return_value.terminate.assert_called_once()


class MicrophoneTests(unittest.TestCase):
    def test_alsa_keeps_first_period_and_releases_device(self):
        read_fd, write_fd = os.pipe()
        first, second = b"a"*640, b"b"*640
        with os.fdopen(write_fd, "wb") as writer:
            writer.write(first + second)
        with os.fdopen(read_fd, "rb", buffering=0) as pipe, \
             patch.object(logitech, "_microphone_cards", return_value=iter(["7"])), \
             patch.object(logitech.subprocess, "Popen") as launch:
            recorder = launch.return_value.__enter__.return_value
            recorder.poll.return_value = None
            recorder.stdout = pipe
            with logitech.alsa_microphone(threading.Event()) as source:
                self.assertIn("plughw:7,0", launch.call_args.args[0])
                self.assertEqual(source.stream.read(320), first)
                self.assertEqual(source.stream.read(320), second)
                with self.assertRaises(OSError):
                    source.stream.read(320)
            recorder.terminate.assert_called_once()

    def test_portaudio_fallback_on_startup_error(self):
        with patch.object(mic, "alsa_microphone", side_effect=OSError("unavailable")), \
             patch.object(mic, "microphone_index", return_value=3), \
             patch.object(mic.sr, "Microphone", return_value=Recording(np.zeros(640))) as device:
            self.assertIsNone(mic.capture(threading.Event(), Mock()))
            device.assert_called_once_with(device_index=3, sample_rate=16000, chunk_size=320)


class RecognitionTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        self.frames = mic.SpeechFrames(Mock(), self.cancel, lambda: True, lambda: True)
        self.frame = mic.sr.AudioData(bytes(640), 16000, 2)
        self.show = Mock()

    def test_late_preview_cannot_replace_or_delay_final_words(self):
        slow, final = Future(), Future()
        def samples(source):
            self.frames.last_voice = 100
            yield mic.sr.AudioData(bytes(64000), 16000, 2)
            self.frames.quiet = 16
            yield self.frame
            final.set_result("where is the cafeteria")
            yield self.frame
            slow.set_result("where is")
            yield self.frame
        self.frames.listen = samples
        with patch.object(mic, "ThreadPoolExecutor") as executor, \
             patch.object(mic.sr.Recognizer, "recognize_google") as remote:
            executor.return_value.submit.side_effect = [slow, final]
            audio = mic.phrase(self.frames, Recording, self.cancel, self.show)
            self.assertEqual(mic.transcribe(audio), "where is the cafeteria")
            self.assertNotIn(("Hearing...", "where is"), [call.args for call in self.show.call_args_list])
            remote.assert_not_called()

    def test_unclear_endpoint_does_not_upload_twice(self):
        final = Future()
        final.set_exception(mic.sr.UnknownValueError())
        self.frames.quiet = 16
        self.frames.listen = lambda _: [self.frame]*4
        with patch.object(mic, "ThreadPoolExecutor") as executor, \
             patch.object(mic.sr.Recognizer, "recognize_google") as remote:
            executor.return_value.submit.return_value = final
            audio = mic.phrase(self.frames, Recording, self.cancel, self.show)
            with self.assertRaises(mic.sr.UnknownValueError):
                mic.transcribe(audio)
            executor.return_value.submit.assert_called_once()
            remote.assert_not_called()

if __name__ == '__main__':
    unittest.main()
