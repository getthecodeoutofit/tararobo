"""Logitech speech capture with provisional and final English transcripts."""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
import audioop
from functools import lru_cache
import math
from pathlib import Path
import wave
import cv2
import numpy as np
from speech_filter import SpeechFilter, filter_reference
import speech_recognition as sr
from logitech import alsa_microphone, microphone_index
from voice_activity import VoiceDetector


REQUEST_TIMEOUT = 5


def normalize(audio):
    """Raise low-level phrases without clipping or changing their timing."""
    peak = audioop.max(audio.frame_data, audio.sample_width)
    if not peak or peak >= 28000:
        return audio
    gain = min(16.0, 28000 / peak)
    return sr.AudioData(audioop.mul(audio.frame_data, audio.sample_width, gain),
                        audio.sample_rate, audio.sample_width)


def transcribe(audio):
    if getattr(audio, "final_text", ""):
        return audio.final_text
    # Wait only after releasing the microphone so a departing visitor cannot
    # keep the next session from opening the device.
    future = getattr(audio, "final_request", None)
    if future is not None:
        return future.result(timeout=REQUEST_TIMEOUT + .5)
    recognizer = sr.Recognizer()
    recognizer.operation_timeout = REQUEST_TIMEOUT
    text = recognizer.recognize_google(normalize(audio), language="en-IN").strip()
    if not text:
        raise sr.UnknownValueError()
    return text


@lru_cache(maxsize=1)
def _greeting_reference(filename, modified):
    """Prepare the fixed greeting once, refreshing when its WAV changes."""
    with wave.open(str(filename), "rb") as wav:
        if (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) != (16000, 1, 2):
            raise ValueError("Expected a 16 kHz mono greeting")
        pcm = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
    return filter_reference(pcm)


class GreetingEcho:
    """Suppress blocks correlated with Tara's local greeting WAV."""
    def __init__(self, filename):
        self.reference = _greeting_reference(filename, Path(filename).stat().st_mtime_ns)
        self.offset = 0
        self.delay = None
        self.misses = 0

    def suppress(self, samples):
        # Once aligned, follow clock drift in a small window. Searching the
        # whole greeting can mistake a visitor's similar syllable for echo.
        if self.delay is None:
            start, end = max(0, self.offset - 6400), self.offset + 1600
        else:
            predicted = self.offset - self.delay
            start, end = max(0, predicted - 48), predicted + len(samples) + 48
        ref = self.reference[start:end]
        offset = self.offset
        self.offset += len(samples)
        # OpenCV reports a perfect match for a constant (silent) template.
        if len(ref) < len(samples) or samples @ samples < 4 * len(samples):
            return False
        score = cv2.matchTemplate(ref[None, :], samples.astype(np.float32)[None, :],
                                  cv2.TM_CCOEFF_NORMED)[0]
        peak = np.abs(score).argmax()
        correlation = abs(score[peak])
        if correlation < .47:
            self.misses += 1
            if self.misses >= 8:
                self.delay = None
            return False
        self.misses = 0
        if correlation > .75:
            self.delay = offset - start - peak
        if correlation > .9:
            samples.fill(0)
        else:
            # Preserve the uncorrelated voice during a spoken interruption.
            match = ref[peak:peak+len(samples)]
            samples -= match * (samples @ match / max(1, match @ match))
        return True


class SpeechFrames:
    """Segment a question without requiring complete silence between words."""

    def __init__(self, show, cancel, active, connected, greeting=None):
        self.greeting = greeting
        self.show = show
        self.cancel = cancel
        self.active = active
        self.connected = connected
        self.quiet = 0
        self.last_voice = 0
        self.interrupted = False

    def listen(self, source):
        pending = deque(maxlen=25)   # retain the first half-second
        levels = deque(maxlen=100)
        votes = deque(maxlen=10)
        band = SpeechFilter()
        started = False
        echo = self.greeting.begin() if self.greeting else None
        quiet = count = elapsed = 0
        echo_tail = 10
        with VoiceDetector() as vad:
            while not self.cancel.is_set() and self.connected():
                raw = source.stream.read(320)
                if len(raw) != 640:
                    return
                if not self.active():
                    # A different visitor must never finish this question.
                    if started:
                        self.interrupted = True
                        return
                    pending.clear()
                    levels.clear()
                    votes.clear()
                    count = 0
                    band.reset()
                    if echo is not None:
                        echo.offset += 320
                    continue
                samples = band.process(np.frombuffer(raw, dtype="<i2"))
                playback = echo is not None and self.greeting.playing()
                if not playback:
                    echo_tail -= 1
                matched = echo is not None and echo_tail >= 0 and echo.suppress(samples)
                block = np.clip(np.rint(samples), -32768, 32767).astype("<i2").tobytes()
                energy = audioop.rms(block, 2)
                if not matched:
                    levels.append(energy)
                count += 1
                # Keep adapting after onset. A rising fan or room noise must
                # not keep a recording open for the rest of the conversation.
                floor = sorted(levels)[len(levels)//(5 if playback else 3)] if levels else 0
                analysis = audioop.mul(block, 2, min(12, max(1, 600 / max(floor, 1))))
                # Require more consecutive voiced frames while Tara speaks.
                ratio = 1.28 if floor > 150 and not started else 1.22
                if playback:
                    ratio = 1.6
                # Retain overlapping sounds in the pre-roll. A residual from
                # a matched echo alone should never interrupt the greeting.
                voice = vad.speech(analysis) and not matched and energy > max(12, ratio * floor)
                votes.append(voice)
                if not started:
                    pending.append(block)
                    if count % 12 == 0 and not playback:
                        db = f"{20*math.log10(energy/32768):.0f} dBFS" if energy else "Silent"
                        self.show("Listening...", "Mic: " + db)
                    if count < 10 or sum(votes) < (6 if playback else 4):
                        continue
                    if playback:
                        self.greeting.stop()
                    started = True
                    yield sr.AudioData(b"".join(pending), 16000, 2)
                    continue
                elapsed += 1
                # Sparse noise spikes must not keep extending a question.
                if voice and sum(votes) >= 2:
                    quiet = 0
                    self.last_voice = elapsed
                else:
                    quiet += 1
                self.quiet = quiet
                yield sr.AudioData(block, 16000, 2)
                if (quiet >= 36 and not voice) or elapsed >= 1000:
                    print(f"[mic] End of phrase: {elapsed/50:.1f}s, noise floor {floor}", flush=True)
                    return


def capture(cancel, show, active=lambda: True, connected=None, greeting=None):
    with ExitStack() as stack:
        try:
            source = stack.enter_context(alsa_microphone(cancel))
        except (OSError, RuntimeError) as exc:
            if cancel.is_set() or not active():
                return
            print(f"[mic] ALSA input unavailable ({exc}), trying PortAudio", flush=True)
            index = microphone_index(sr.Microphone.list_microphone_names())
            source = stack.enter_context(sr.Microphone(device_index=index, sample_rate=16000, chunk_size=320))
            if source.stream is None:
                raise OSError("Could not open Logitech microphone")
        if cancel.is_set() or not active():
            return
        if greeting is None:
            show("Listening...", "")
        frames = SpeechFrames(show, cancel, active, connected or active, greeting)
        return phrase(frames, source, cancel, show, active, connected)


def phrase(recognizer, source, cancel, show, active=lambda: True, connected=None):
    connected = connected or active
    # Poll only on the capture thread. Slow results cannot update a later
    # visitor's display or replace text from a more recent snapshot.
    data = bytearray()
    partial = ""
    displayed_size = 0
    displayed_request = None
    in_flight = {}
    final_voice = None
    final_request = None
    bytes_per_second = source.SAMPLE_RATE * source.SAMPLE_WIDTH
    next_preview = 2 * bytes_per_second
    # Reserve a second slot for the endpoint if a preview is still pending.
    # Never queue a backlog of snapshots for a slow speech service.
    pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="stt")
    try:
        for chunk in recognizer.listen(source):
            if cancel.is_set() or not connected() or (not data and not active()):
                return
            if not data:
                print("[mic] Speech started", flush=True)
                show("Hearing...", "")
            data.extend(chunk.frame_data)
            if not isinstance(recognizer, SpeechFrames):
                continue
            for request, size in list(in_flight.items()):
                if not request.done():
                    continue
                del in_flight[request]
                try:
                    candidate = request.result()
                except (sr.UnknownValueError, sr.RequestError, OSError):
                    # A failed endpoint is propagated once by transcribe().
                    continue
                if candidate and size > displayed_size:
                    partial = candidate
                    displayed_size = size
                    displayed_request = request
                    show("Hearing...", partial)
            # Include the soft trailing consonants in the final request. A
            # snapshot taken mid-word is only ever used for live captions.
            voice = recognizer.last_voice
            ending = recognizer.quiet >= 16 and voice != final_voice
            preview_due = not recognizer.quiet and len(data) >= next_preview and not in_flight
            if (ending or preview_due) and len(in_flight) < 2 and active():
                snapshot = sr.AudioData(bytes(data), source.SAMPLE_RATE, source.SAMPLE_WIDTH)
                request = pool.submit(transcribe, snapshot)
                in_flight[request] = len(data)
                next_preview = len(data) + 3 * bytes_per_second
                if ending:
                    final_voice, final_request = voice, request
        if not data or cancel.is_set() or not connected():
            return
        if isinstance(recognizer, SpeechFrames):
            if recognizer.interrupted:
                return
            if final_voice != recognizer.last_voice:
                final_request = None
        print(f"[mic] Transcribing {len(data) / bytes_per_second:.1f}s", flush=True)
        show("Transcribing...", partial)
        audio = sr.AudioData(bytes(data), source.SAMPLE_RATE, source.SAMPLE_WIDTH)
        audio.final_text = partial if final_request and final_request is displayed_request else ""
        audio.final_request = final_request
        in_flight.pop(final_request, None)
        return audio
    finally:
        for request in in_flight:
            request.cancel()
        pool.shutdown(wait=False)
