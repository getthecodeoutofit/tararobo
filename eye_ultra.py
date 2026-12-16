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
# from bg_music import init_bg_music, start_bg_music, stop_bg_music
import sys
import os
import time
import math
import threading
import queue
import wave
import traceback
import numpy as np
import subprocess
import tempfile
import pygame
import speech_recognition as sr

from tts_utils import speak_live
from llm import ask_llm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Ultrasonic distance sensor (shared by both the trigger logic AND the eyes)
# Falls back to an ENTER-key simulation if the flag below is set, or if
# every pin factory genuinely fails (handy for developing on a laptop
# before the hardware is wired up).
# ---------------------------------------------------------------------------
TRIG_PIN = 23   # GPIO23 = physical pin 16
ECHO_PIN = 24   # GPIO24 = physical pin 18
TRIGGER_DISTANCE = 0.6   # meters (~60cm) - close enough to greet
LEAVE_DISTANCE = 0.8     # meters - a bit further out, avoids flicker at the edge

# Set True to skip ultrasonic init entirely and test with ENTER-key only.
# This MUST be checked before any attempt to touch the sensor - otherwise
# the code below still tries to talk to hardware that isn't connected.
FORCE_DISABLE_ULTRASONIC = True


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


# --- SINGLE sensor-init block (this is the only place this runs) ---
if FORCE_DISABLE_ULTRASONIC:
    print("[sensor] Ultrasonic sensor disabled by FORCE_DISABLE_ULTRASONIC - using ENTER-key trigger only.")
    HAS_ULTRASONIC = False
else:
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

MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2


# --- Voice activity detection tuning ---------------------------------------
# The mic is read as int32, where amplitude values are much larger than a
# fixed 16-bit-style threshold like "300" (that number silently made every
# recording either false-trigger on room noise or never detect speech at
# all, which caused premature "I didn't catch that" cutoffs). Instead,
# every recording starts by measuring the room's actual noise floor for a
# moment, then sets a "you started talking" threshold and a LOWER "you
# actually stopped talking" threshold. That gap (hysteresis) means a normal
# breath or pause mid-sentence doesn't get mistaken for the end of the
# question.
       # was 3s - more time to start talking after "listening" begins
RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 100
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
        speak_live("Hi....What's up, buddy?... Great to see you. I am Tara. Welcome to TCS..... We have a lot of exciting things happening here. I am here to make your visit seamless...How can I help you.")
        return
    pygame.mixer.music.load(GREETING_AUDIO)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.05)


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
recognizer = sr.Recognizer()



def _record_until_silence():
    """
    Record audio using ALSA arecord instead of sounddevice.
    This uses the exact same recording path that worked in your
    microphone tests.
    """

    temp = tempfile.NamedTemporaryFile(
        suffix=".wav",
        delete=False
    )

    temp.close()

    cmd = [
        "arecord",
        "-D", "plughw:3,0",
        "-f", "S16_LE",
        "-r", "48000",
        "-c", "2",
        "-d", "8",
        temp.name,
    ]

    print("[mic] Recording using ALSA...")

    try:
        subprocess.run(
            cmd,
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        )
    except subprocess.CalledProcessError:
        print("[mic] Recording failed.")
        return None

    with wave.open(temp.name, "rb") as wf:

        frames = wf.readframes(wf.getnframes())

        audio = np.frombuffer(
            frames,
            dtype=np.int16
        )

        audio = audio.reshape(-1, 2)

    os.remove(temp.name)

    return audio.astype(np.int32)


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
    # duck_bg_music()
    speak_live(text, rate=165)
    # unduck_bg_music()

def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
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

    # start_bg_music()
    play_greeting_and_wait()
    # stop_bg_music()

    conversation_history = []   # fresh memory for THIS visitor only, shared across all their turns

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
        reply = process_query(heard, conversation_history)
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
    """ENTER-key trigger. Runs alongside the ultrasonic sensor whenever it's
    available (as a manual trigger you can use any time), and is also the
    only trigger source when the ultrasonic sensor is disabled/unavailable.
    Press ENTER to simulate/force a person walking up."""
    if HAS_ULTRASONIC:
        print("[sim] Ultrasonic sensor active - press ENTER any time to also manually trigger a visitor.")
    else:
        print("[sim] No ultrasonic sensor in use - press ENTER to simulate a person walking up.")
    while True:
        try:
            input()
        except EOFError:
            print("[sim] stdin gave EOF - ENTER key input isn't reaching this process "
                  "(run in a real terminal, not an IDE/background process).")
            time.sleep(1)
            continue
        print(f"[sim] ENTER detected. Current state: {get_state()}")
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
    # Only the mixer is needed for audio playback. pygame.init() also boots
    # the video subsystem, which on a machine with a monitor attached can
    # open an SDL window and steal keyboard focus - that was silently
    # swallowing ENTER presses. pygame.mixer.init() alone avoids that.
    pygame.mixer.init()
    # init_bg_music()

    if HAS_ULTRASONIC:
        threading.Thread(target=sensor_loop, daemon=True).start()

    # ENTER-key trigger runs regardless of ultrasonic availability, so you
    # can manually trigger an interaction any time by pressing ENTER.
    threading.Thread(target=keyboard_fallback_loop, daemon=True).start()

    print("Ready. Waiting for a visitor to walk up (or press ENTER). Ctrl+C to quit.")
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