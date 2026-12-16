"""
assistant_main.py
------------------------------------------------------------------
Merged runtime for the reception kiosk - Raspberry Pi 4.

Flow: ultrasonic detects a visitor -> pre-baked greeting plays -> mic
listens for a question -> question is answered by llm.ask_llm() (RAG over
the files in knowledge/) -> answer is spoken back -> loop until goodbye.

HARDWARE (Pi 4)
----------------
    - HC-SR04 ultrasonic sensor: TRIG -> GPIO23, ECHO -> GPIO24
      (use a voltage divider on ECHO! HC-SR04 ECHO is 5V, Pi GPIO is 3.3V)
    - 1.3" OLED (SH1106, I2C) on the Pi's I2C bus (SDA/SCL), address 0x3C
    - INMP441 I2S mic
    - Speaker/amp for greeting.wav playback + TTS

Requires:
    sudo apt-get install portaudio19-dev python3-pyaudio flac espeak-ng \
                          i2c-tools libatlas-base-dev python3-lgpio
    pip install -r requirements.txt

Run:
    python3 assistant_main.py
"""

import sys
import os
import time
import math
import threading
import queue
import wave
import traceback
import numpy as np
import sounddevice as sd
import pygame
import speech_recognition as sr

from tts_utils import speak_live
from llm import ask_llm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Ultrasonic distance sensor (shared by both the trigger logic AND the eyes)
# Falls back to an ENTER-key simulation only if every pin factory genuinely
# fails (handy for developing on a laptop before the hardware is wired up).
# ---------------------------------------------------------------------------
TRIG_PIN = 23   # GPIO23 = physical pin 16
ECHO_PIN = 24   # GPIO24 = physical pin 18
TRIGGER_DISTANCE = 0.6   # meters (~60cm) - close enough to greet
LEAVE_DISTANCE = 0.8     # meters - a bit further out, avoids flicker at the edge


def _init_distance_sensor():
    """Tries gpiozero pin factories in order, printing the REAL error for
    each one instead of a vague summary. On Raspberry Pi OS Bookworm the
    working backend is almost always 'lgpio' (needs `pip install lgpio`
    AND usually `sudo apt-get install python3-lgpio`); the old sysfs-based
    'native' fallback does NOT work on Bookworm at all."""
    factories_to_try = ["lgpio", "rpigpio", "pigpio"]
    last_error = None
    for factory_name in factories_to_try:
        os.environ["GPIOZERO_PIN_FACTORY"] = factory_name
        try:
            import importlib
            import gpiozero
            importlib.reload(gpiozero)
            from gpiozero import DistanceSensor
            sensor = DistanceSensor(echo=ECHO_PIN, trigger=TRIG_PIN, max_distance=2.0)
            test_reading = sensor.distance  # forces a real read, not just construction
            print(f"[sensor] Ultrasonic sensor OK using '{factory_name}' pin factory "
                  f"(test reading: {test_reading:.2f} m).")
            return sensor
        except Exception as e:
            last_error = e
            print(f"[sensor] Pin factory '{factory_name}' failed: {e!r}")
            continue
    raise last_error if last_error else RuntimeError("No gpiozero pin factory available")


try:
    distance_sensor = _init_distance_sensor()
    HAS_ULTRASONIC = True
except Exception:
    print("[sensor] Ultrasonic sensor unavailable - falling back to ENTER-key "
          "simulation of a person walking up. Full error below:")
    traceback.print_exc()
    print("[sensor] Fix: `pip install lgpio` (and `sudo apt-get install "
          "python3-lgpio` if that fails to build) inside your venv, then rerun.")
    HAS_ULTRASONIC = False

# ---------------------------------------------------------------------------
# OLED display (SH1106, 128x64, I2C). Falls back to a no-op (console-only)
# if the display isn't wired/found, so the rest of the assistant still runs.
# ---------------------------------------------------------------------------
try:
    from luma.core.interface.serial import i2c
    from luma.core.render import canvas
    from luma.oled.device import sh1106

    serial = i2c(port=1, address=0x3C)
    device = sh1106(serial, width=128, height=64, rotate=0)
    HAS_OLED = True
except Exception as e:
    print(f"[oled] OLED display unavailable ({e}) - eye animation disabled, "
          f"state changes will still print to the console.")
    HAS_OLED = False

if HAS_OLED:
    WIDTH = device.width
    HEIGHT = device.height
else:
    WIDTH, HEIGHT = 128, 64  # placeholders so geometry constants below still work

CENTER_X = WIDTH // 2
CENTER_Y = HEIGHT // 2
EYE_RADIUS = 28
PUPIL_RADIUS = 12
MAX_OFFSET = EYE_RADIUS - PUPIL_RADIUS - 3
EYE_SPACING = 68
LEFT_CX = CENTER_X - EYE_SPACING // 2
RIGHT_CX = CENTER_X + EYE_SPACING // 2
EYE_TOP = CENTER_Y - EYE_RADIUS


# ---------------------------------------------------------------------------
# Eye drawing primitives
# ---------------------------------------------------------------------------
def draw_single_eye(draw, cx, cy, look_x=0.0, look_y=0.0, openness=1.0, shape="circle"):
    radius = EYE_RADIUS
    if shape == "arc_happy":
        draw.arc((cx - radius, cy - radius // 2, cx + radius, cy + radius),
                  start=200, end=340, fill="white", width=4)
        return
    draw.ellipse((cx - radius, cy - radius, cx + radius, cy + radius),
                 outline="white", fill="black")
    px = cx + int(look_x * MAX_OFFSET)
    py = cy + int(look_y * MAX_OFFSET)
    draw.ellipse((px - PUPIL_RADIUS, py - PUPIL_RADIUS,
                  px + PUPIL_RADIUS, py + PUPIL_RADIUS), fill="white")
    if openness < 1.0:
        close_amt = radius * (1 - openness)
        draw.rectangle((cx - radius - 2, cy - radius - 2,
                         cx + radius + 2, cy - radius + close_amt), fill="black")
        draw.rectangle((cx - radius - 2, cy + radius - close_amt,
                         cx + radius + 2, cy + radius + 2), fill="black")


def draw_eyebrow(draw, cx, cy_top, tilt=0.0, raise_amt=0.0, length=None, width=3):
    if length is None:
        length = EYE_RADIUS * 0.9
    base_gap = 6 + int(raise_amt * 10)
    tilt_offset = int(tilt * 10)
    y = cy_top - base_gap
    x1, y1 = cx - length, y - tilt_offset
    x2, y2 = cx + length, y + tilt_offset
    draw.line((x1, y1, x2, y2), fill="white", width=width)


def draw_eyes(draw, look_x=0.0, look_y=0.0, openness=1.0, shape="circle"):
    draw_single_eye(draw, LEFT_CX, CENTER_Y, look_x, look_y, openness, shape)
    draw_single_eye(draw, RIGHT_CX, CENTER_Y, look_x, look_y, openness, shape)


# ---------------------------------------------------------------------------
# Expression frame renderers - one frame each call, safe to interrupt
# instantly when the state changes (display_loop just re-picks the function)
# ---------------------------------------------------------------------------
def frame_idle(t):
    """Calm idle look - slow gentle drift, occasional blink."""
    lx = 0.15 * math.sin(t * 0.6)
    ly = 0.1 * math.sin(t * 0.4)
    blink_phase = (t % 4.0)
    openness = 1.0
    if blink_phase > 3.8:
        openness = 1.0 - (blink_phase - 3.8) / 0.2 * 0.9
    with canvas(device) as draw:
        draw_eyes(draw, lx, ly, openness=openness)


def frame_happy(t):
    """Happy / greeting / speaking - upward arcs with a little bounce."""
    bounce = int(2 * math.sin(t * 4))
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y + bounce, shape="arc_happy")
        draw_single_eye(draw, RIGHT_CX, CENTER_Y + bounce, shape="arc_happy")


def frame_listening(t):
    """Actively listening - eyes wide and centered, with a pulsing outer
    ring to suggest 'taking in sound'."""
    pulse = 2 + int(3 * abs(math.sin(t * 3)))
    with canvas(device) as draw:
        draw_eyes(draw, look_x=0.0, look_y=0.0, openness=1.0)
        for cx in (LEFT_CX, RIGHT_CX):
            draw.ellipse(
                (cx - EYE_RADIUS - pulse, CENTER_Y - EYE_RADIUS - pulse,
                 cx + EYE_RADIUS + pulse, CENTER_Y + EYE_RADIUS + pulse),
                outline="white"
            )


def frame_thinking(t):
    """Thinking - gaze rolls upward/sideways, quizzical brow."""
    lx = 0.5 * math.sin(t * 0.7)
    ly = -0.5 + 0.1 * math.sin(t * 0.9)
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y, lx, ly, openness=1.0)
        draw_single_eye(draw, RIGHT_CX, CENTER_Y, lx, ly, openness=1.0)
        draw_eyebrow(draw, LEFT_CX, EYE_TOP, tilt=0.6, raise_amt=0.8)
        draw_eyebrow(draw, RIGHT_CX, EYE_TOP, tilt=0.0, raise_amt=0.2)


def frame_confused(t):
    """Confused - darting pupils, squint on one eye, asymmetric brows."""
    lx = 0.8 if int(t * 4) % 2 == 0 else -0.8
    ly = 0.2 * math.sin(t * 3)
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y, lx, ly, openness=0.5)
        draw_single_eye(draw, RIGHT_CX, CENTER_Y, lx * 0.6, -ly, openness=1.0)
        draw_eyebrow(draw, LEFT_CX, EYE_TOP, tilt=0.8, raise_amt=0.6)
        draw_eyebrow(draw, RIGHT_CX, EYE_TOP, tilt=-0.4, raise_amt=0.1)


FRAME_FUNCS = {
    "idle": frame_idle,
    "happy": frame_happy,
    "listening": frame_listening,
    "thinking": frame_thinking,
    "confused": frame_confused,
}

# ---------------------------------------------------------------------------
# Conversation states (drive both the mic/TTS flow and, via EYE_STATE_MAP,
# which eye animation is shown)
# ---------------------------------------------------------------------------
STATE_IDLE = "idle"
STATE_GREETING = "greeting"
STATE_LISTENING = "listening"
STATE_THINKING = "thinking"
STATE_SPEAKING = "speaking"
STATE_CONFUSED = "confused"

EYE_STATE_MAP = {
    STATE_IDLE: "idle",
    STATE_GREETING: "happy",
    STATE_LISTENING: "listening",
    STATE_THINKING: "thinking",
    STATE_SPEAKING: "happy",
    STATE_CONFUSED: "confused",
}

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")

# Mic config - matches INMP441-over-I2S hardware.
# IMPORTANT: leave this as None first. Run list_audio_devices.py once your
# mic is wired up, find your device in the printed list, and set this to
# its index. If it's left as None, the system's default input device is
# used, which is usually correct on a Pi with only one mic configured.
MIC_DEVICE_INDEX = None
MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2
CHUNK_SECONDS = 0.3
SILENCE_THRESHOLD = 300
SILENCE_DURATION = 1.5
MAX_LISTEN_SECONDS = 10
INITIAL_WAIT_SECONDS = 3
RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 10
MAX_LISTEN_RETRIES = 3          # how many times to re-prompt after silence/misheard speech
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# ---------------------------------------------------------------------------
# Shared state between the sensor thread, the interaction worker thread,
# and the display loop
# ---------------------------------------------------------------------------
state_lock = threading.Lock()
current_state = STATE_IDLE
transcript_queue = queue.Queue()
conversation_active_event = threading.Event()   # set while a conversation is live
person_present = False


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state


def get_state():
    with state_lock:
        return current_state


# ---------------------------------------------------------------------------
# Audio: playing the hardcoded greeting
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    if not os.path.exists(GREETING_AUDIO):
        print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - "
              f"run generate_greeting.py first. Falling back to live TTS.")
        speak_live("Hi, I am Tara. Welcome to T C S. How can I help you?")
        return
    pygame.mixer.music.load(GREETING_AUDIO)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.05)


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
recognizer = sr.Recognizer()


def _find_mic_device_index():
    """Returns MIC_DEVICE_INDEX if set manually, otherwise tries to spot a
    likely I2S mic by name, otherwise falls back to None (system default
    input device) rather than refusing to record at all."""
    if MIC_DEVICE_INDEX is not None:
        return MIC_DEVICE_INDEX
    try:
        devices = sd.query_devices()
    except Exception as e:
        print(f"[mic] Could not query audio devices: {e}")
        return None
    for i, d in enumerate(devices):
        name = d['name'].lower()
        if d['max_input_channels'] > 0 and (
            'voicehat' in name or 'googlevoi' in name or 'i2s' in name or 'inmp' in name
        ):
            return i
    # No obvious I2S match by name - use system default input device
    # instead of failing outright. Run list_audio_devices.py to check
    # what got picked and hardcode MIC_DEVICE_INDEX if it's wrong.
    return None


def _record_until_silence():
    device_index = _find_mic_device_index()
    chunk_frames = int(CHUNK_SECONDS * MIC_SAMPLE_RATE)
    silence_chunks_needed = int(SILENCE_DURATION / CHUNK_SECONDS)
    max_chunks = int(MAX_LISTEN_SECONDS / CHUNK_SECONDS)
    initial_wait_chunks = int(INITIAL_WAIT_SECONDS / CHUNK_SECONDS)

    collected = []
    silence_streak = 0
    speech_started = False
    chunks_waited = 0

    try:
        with sd.InputStream(samplerate=MIC_SAMPLE_RATE, channels=MIC_CHANNELS,
                             dtype='int32', device=device_index) as stream:
            while True:
                block, _ = stream.read(chunk_frames)
                level = np.abs(block).mean()
                if level > SILENCE_THRESHOLD:
                    speech_started = True
                    silence_streak = 0
                    collected.append(block.copy())
                elif speech_started:
                    silence_streak += 1
                    collected.append(block.copy())
                    if silence_streak >= silence_chunks_needed:
                        break
                else:
                    chunks_waited += 1
                    if chunks_waited >= initial_wait_chunks:
                        break
                if len(collected) >= max_chunks:
                    break
    except Exception as e:
        print(f"[mic] Failed to open input stream (device={device_index}): {e}")
        print("[mic] Run list_audio_devices.py to see valid device indices "
              "and set MIC_DEVICE_INDEX in assistant_main.py.")
        return None

    if not collected:
        return None
    return np.concatenate(collected, axis=0)


def _save_and_extract_clean_16bit_mono(recording):
    with wave.open(RAW_MIC_FILE, 'wb') as wf:
        wf.setnchannels(MIC_CHANNELS)
        wf.setsampwidth(4)
        wf.setframerate(MIC_SAMPLE_RATE)
        wf.writeframes(recording.tobytes())

    levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
    best_channel = int(np.argmax(levels))
    if levels[best_channel] < 50:
        return False

    channel_data = recording[:, best_channel].astype(np.float64)
    peak = np.abs(channel_data).max()
    if peak == 0:
        return False
    normalized = channel_data / peak * 32000
    scaled = normalized.astype(np.int16)

    with wave.open(CLEAN_MIC_FILE, 'wb') as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(MIC_SAMPLE_RATE)
        wf_out.writeframes(scaled.tobytes())
    return True


def listen_and_transcribe():
    """Records one attempt and returns transcribed text, or None if nothing
    usable was heard/understood this attempt."""
    recording = _record_until_silence()
    if recording is None:
        print("[mic] No speech detected within the wait window.")
        return None
    if not _save_and_extract_clean_16bit_mono(recording):
        print("[mic] No usable signal detected - check wiring/connection.")
        return None
    with sr.AudioFile(CLEAN_MIC_FILE) as source:
        audio = recognizer.record(source)
    try:
        return recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        print("[mic] Heard something, but couldn't understand it.")
        return None
    except sr.RequestError as e:
        print(f"[mic] Speech API error (check internet): {e}")
        return None


def listen_with_retries():
    """Keeps re-prompting ("Sorry, I didn't catch that...") and listening
    again, up to MAX_LISTEN_RETRIES times, instead of giving up on the
    first silence/misheard attempt. Returns the transcribed text, or None
    if every attempt failed."""
    heard = listen_and_transcribe()
    attempt = 0
    while not heard and attempt < MAX_LISTEN_RETRIES:
        attempt += 1
        print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
        set_state(STATE_CONFUSED)
        speak_text(REPROMPT_TEXT)
        set_state(STATE_LISTENING)
        heard = listen_and_transcribe()
    return heard


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Interaction worker: greeting -> (listen[with retries] -> think -> speak)
# repeated -> ends only after all retries are exhausted, a goodbye phrase,
# or the turn cap
# ---------------------------------------------------------------------------
def interaction_worker():
    conversation_active_event.set()
    set_state(STATE_GREETING)
    play_greeting_and_wait()

    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        set_state(STATE_LISTENING)
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            print("[mic] Still nothing heard after retries - ending conversation.")
            set_state(STATE_CONFUSED)
            speak_text(GIVE_UP_TEXT)
            time.sleep(1.0)
            break

        set_state(STATE_THINKING)
        reply = process_query(heard)
        transcript_queue.put((heard, reply))

        set_state(STATE_SPEAKING)
        speak_text(reply)
        turns += 1

        if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
            print("[mic] Goodbye phrase detected - ending conversation.")
            break

    conversation_active_event.clear()
    set_state(STATE_IDLE)


def trigger_interaction():
    if get_state() != STATE_IDLE:
        return  # already mid-interaction, ignore new triggers
    threading.Thread(target=interaction_worker, daemon=True).start()


# ---------------------------------------------------------------------------
# Presence sensing: single shared ultrasonic read loop
# ---------------------------------------------------------------------------
def sensor_loop():
    global person_present
    while True:
        try:
            dist = distance_sensor.distance  # meters
        except Exception as e:
            print(f"[sensor] Read error, skipping this cycle: {e!r}")
            time.sleep(0.2)
            continue

        if not person_present and dist < TRIGGER_DISTANCE:
            person_present = True
            trigger_interaction()
        elif person_present and dist > LEAVE_DISTANCE:
            person_present = False
            # Don't yank the eyes back to idle mid-conversation (e.g. the
            # visitor steps back slightly while still talking); only force
            # idle if no interaction is actually in progress.
            if not conversation_active_event.is_set():
                set_state(STATE_IDLE)
        time.sleep(0.2)


def keyboard_fallback_loop():
    """Used only when no ultrasonic sensor/GPIO backend is available (e.g.
    testing on a laptop, or the sensor init genuinely failed). Press ENTER
    to simulate a person walking up."""
    print("[sim] No ultrasonic sensor detected - press ENTER to simulate a person walking up.")
    while True:
        try:
            input()
        except EOFError:
            time.sleep(1)
            continue
        trigger_interaction()


# ---------------------------------------------------------------------------
# Display loop: renders the eye animation matching the current state, and
# prints any completed transcript turns to the console
# ---------------------------------------------------------------------------
def display_loop():
    t0 = time.time()
    while True:
        state = get_state()
        eye_state = EYE_STATE_MAP.get(state, "idle")
        t = time.time() - t0
        if HAS_OLED:
            FRAME_FUNCS.get(eye_state, frame_idle)(t)
        while not transcript_queue.empty():
            heard, reply = transcript_queue.get()
            print(f"[transcript] You: {heard}")
            print(f"[transcript] Assistant: {reply}")
        time.sleep(0.03)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.init()
    pygame.mixer.init()

    if HAS_ULTRASONIC:
        threading.Thread(target=sensor_loop, daemon=True).start()
    else:
        threading.Thread(target=keyboard_fallback_loop, daemon=True).start()

    print("Ready. Waiting for a visitor to walk up. Ctrl+C to quit.")
    try:
        display_loop()  # blocks the main thread, continuously renders eyes
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        if HAS_OLED:
            device.clear()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()
