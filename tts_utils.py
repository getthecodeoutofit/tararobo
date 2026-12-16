"""
tts_utils.py
------------
Text-to-speech using Piper, loaded once and kept resident in memory.
speak_live() streams sentence-by-sentence: synthesizes and plays the
first sentence immediately, while synthesizing the NEXT sentence in a
background thread during playback of the current one - so replies start
speaking almost immediately instead of waiting for the whole reply.

Voice: en_US-amy-low (female, benchmarked faster than amy-medium). If you
want more natural expressiveness than amy-low can give even at full energy
tuning, try downloading en_US-kristin-medium.onnx or
en_GB-jenny_dioco-medium.onnx into voices/ and pointing
DEFAULT_VOICE_PATH at it - both are generally more expressive base voices.

Energy tuning: length_scale under 1.0 (faster pace) and raised
noise_scale/noise_w_scale (more natural pitch/pacing variation) make the
voice sound livelier instead of flat/monotone. Nudge these in small steps
(0.03-0.05) and re-listen - push too far and it starts sounding unstable
instead of energetic.

NEW: EMPTY-TEXT GUARDS. Piper's synthesize_wav() writes zero audio frames
when given an empty/whitespace-only string, and because it never calls
wav_file.setnchannels(...) in that case, the later wav_file.close() call
raises wave.Error('# channels not specified') - which previously crashed
the background _producer thread inside speak_live() whenever the LLM
returned an empty answer (e.g. llm.py's ask_llm() truncating to "" on a
garbled question). llm.py now has its own fallback so this should no
longer happen in practice, but speak_live(), _synthesize_sentence(), and
_split_sentences() all guard against blank/empty text here too, so this
file is safe to call with "" from ANY caller, not just llm.py.
"""

import os
import io
import re
import wave
import threading
import queue

import json
import onnxruntime as ort
from piper import PiperVoice
from piper.config import SynthesisConfig, PiperConfig

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VOICES_DIR = os.path.join(BASE_DIR, "voices")

DEFAULT_VOICE_PATH = os.path.join(VOICES_DIR, "en_US-amy-low.onnx")

if not os.path.exists(DEFAULT_VOICE_PATH):
    raise FileNotFoundError(
        f"Voice model not found at {DEFAULT_VOICE_PATH}\n"
        f"Download it into the voices/ folder - see prior setup notes."
    )

print(f"[tts] Using voice file: {DEFAULT_VOICE_PATH}")
print("[tts] Loading Piper voice model (one-time)...")
# Share the Pi's four cores with OpenCV. Idle ONNX threads should sleep.
_options = ort.SessionOptions()
_options.intra_op_num_threads = 2
_options.inter_op_num_threads = 1
_options.add_session_config_entry("session.intra_op.allow_spinning", "0")
with open(DEFAULT_VOICE_PATH + ".json", encoding="utf-8") as config_file:
    _voice = PiperVoice(
        config=PiperConfig.from_dict(json.load(config_file)),
        session=ort.InferenceSession(DEFAULT_VOICE_PATH, sess_options=_options,
                                     providers=["CPUExecutionProvider"]),
    )
_voice_lock = threading.Lock()

print("[tts] Voice model loaded.")

_SAMPLE_RATE = _voice.config.sample_rate

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")

# Energy tuning - pushed further than the original conservative defaults:
#   ENERGY_LENGTH_SCALE < 1.0 = faster/livelier pace (1.0 = natural pace)
#   ENERGY_NOISE_SCALE / ENERGY_NOISE_W_SCALE raised = more natural pitch
#   and pacing variation, less flat/monotone
ENERGY_LENGTH_SCALE = 0.85    # was 0.92 - noticeably punchier pace
ENERGY_NOISE_SCALE = 0.85     # was 0.75 - more pitch variation
ENERGY_NOISE_W_SCALE = 0.95   # was 0.85 - more natural pacing variation


def _rate_to_length_scale(rate):
    if not rate:
        return ENERGY_LENGTH_SCALE
    # Blend the caller's requested rate with the energetic base pace.
    return round((165 / rate) * ENERGY_LENGTH_SCALE, 3)


def _make_syn_config(rate):
    return SynthesisConfig(
        length_scale=_rate_to_length_scale(rate),
        noise_scale=ENERGY_NOISE_SCALE,
        noise_w_scale=ENERGY_NOISE_W_SCALE,
    )


def _split_sentences(text):
    parts = [s.strip() for s in _SENTENCE_SPLIT_RE.split(text.strip()) if s.strip()]
    return parts  # NOTE: no longer falls back to [text.strip()] when empty -
                   # an empty `parts` list here correctly means "nothing to say"


def _synthesize_sentence(text, rate=165):
    if not text or not text.strip():
        # Nothing to synthesize - return None and let callers skip it
        # instead of handing Piper an empty string (which produces zero
        # audio frames and crashes wave.close() with
        # "# channels not specified").
        return None

    syn_config = _make_syn_config(rate)
    buf = io.BytesIO()
    wav_file = wave.open(buf, "wb")
    try:
        _voice.synthesize_wav(text, wav_file, syn_config=syn_config)
    finally:
        wav_file.close()
    buf.seek(0)
    import pygame
    return pygame.mixer.Sound(buf)


def pcm_sentences(text, active, rate=165):
    """Yield signed mono PCM as soon as each sentence is synthesized."""
    chunks = iter(_voice.synthesize(text, _make_syn_config(rate)))
    while active():
        # Do not hold the shared model lock while audio is being played.
        with _voice_lock:
            if not active():
                return
            chunk = next(chunks, None)
        if chunk is None or not active():
            return
        yield chunk.audio_int16_bytes


def speak_to_file(text, out_file, voice=None, rate=165):
    """Synthesizes the FULL text to a .wav file on disk. Used by
    generate_greeting.py."""
    if not text or not text.strip():
        print("[tts] speak_to_file() called with empty text - skipping.")
        return

    syn_config = _make_syn_config(rate)
    wav_file = wave.open(out_file, "wb")
    try:
        _voice.synthesize_wav(text, wav_file, syn_config=syn_config)
    finally:
        wav_file.close()


def speak_live(text, voice=None, rate=165):
    """Speaks `text` sentence-by-sentence, synthesizing the NEXT sentence
    in a background thread while the CURRENT one plays."""
    if not text or not text.strip():
        # Nothing to say - just return quietly instead of spinning up a
        # producer thread that would try (and fail) to synthesize "".
        print("[tts] speak_live() called with empty text - nothing to speak.")
        return

    import pygame
    if not pygame.mixer.get_init():
        pygame.mixer.init(frequency=_SAMPLE_RATE)

    sentences = _split_sentences(text)
    if not sentences:
        print("[tts] speak_live() text had no sentences after splitting - nothing to speak.")
        return

    ready_queue = queue.Queue(maxsize=2)

    def _producer():
        for sentence in sentences:
            sound = _synthesize_sentence(sentence, rate=rate)
            if sound is None:
                # Skip sentences that produced no audio instead of ever
                # putting a "fake" empty sound on the queue.
                continue
            ready_queue.put(sound)
        ready_queue.put(None)

    producer_thread = threading.Thread(target=_producer, daemon=True)
    producer_thread.start()

    while True:
        sound = ready_queue.get()
        if sound is None:
            break
        channel = sound.play()
        while channel is not None and channel.get_busy():
            pygame.time.wait(30)

    producer_thread.join()


def list_voices():
    if not os.path.isdir(VOICES_DIR) or not os.listdir(VOICES_DIR):
        print(f"No voices downloaded yet. Download one into {VOICES_DIR}")
        return
    print(f"Downloaded voices in {VOICES_DIR}:")
    for f in sorted(os.listdir(VOICES_DIR)):
        if f.endswith(".onnx"):
            print(f"  - {f}")


if __name__ == "__main__":
    import pygame
    import time
    list_voices()
    print("\nTesting energetic streaming speak_live...")
    pygame.init()
    t0 = time.time()
    speak_live(
        "Hi! What's up, buddy? Great to see you! I am Tara, welcome to TCS. "
        "We have a lot of exciting things happening here, and I'm here to "
        "make your visit seamless... How can I help you?"
    )
    print(f"Total speak_live took {time.time() - t0:.2f}s (includes full playback time)")