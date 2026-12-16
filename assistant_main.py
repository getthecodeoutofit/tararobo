"""
assistant_main.py
------------------------------------------------------------------
Merged runtime for the reception kiosk - Raspberry Pi 4.

Two displays, both driven off ONE state machine:
    - ILI9341 TFT (display.py)  -> idle GIF / greeting text / chat bubbles
    - SH1106 OLED  (eyes.py)    -> idle/happy/listening/thinking/confused eyes

Flow: webcam detects a visitor (or visitor button is pressed) ->
greeting plays (spoken + shown word-by-word on the TFT, happy eyes on
the OLED) -> mic listens for a question ("Listening..." on the TFT,
listening eyes on the OLED) -> question answered by llm.ask_llm() ->
user's question + Tara's answer appear as chat bubbles, answer is
spoken back (happy eyes) -> loop until goodbye/timeout, then back to
idle on both displays.

Visitor trigger is now webcam-based face detection (person_detector.py),
with the physical visitor button kept as a manual fallback.

HARDWARE (Pi 4)
----------------
    - ILI9341 SPI TFT: CS -> CE0, DC -> GPIO22, RST -> GPIO27
    - SH1106 OLED (I2C, address 0x3C) on the Pi's SDA/SCL bus
    - INMP441 I2S mic (read via `arecord -D plughw:3,0`)
    - USB/CSI webcam for visitor detection
    - Speaker/amp for greeting + TTS playback

Requires:
    sudo apt-get install portaudio19-dev python3-pyaudio flac espeak-ng \
                          libatlas-base-dev i2c-tools
    pip install -r requirements.txt
    pip install opencv-python

Run:
    python3 assistant_main.py
"""

import os
import sys
import time
import threading
import queue
import wave
import tempfile
import subprocess

import numpy as np
import pygame
import speech_recognition as sr

from tts_utils import speak_live
from llm import ask_llm
from display import display_manager
from eyes import eye_manager
import motor_link
from gpiozero import Button
from person_detector import PersonDetector

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
GREETING_TEXT = (
    "Hi....,I am Tara. Welcome to TCS.... "
    "We have a lot of exciting things happening here. "
    "I am here to make your visit seamless.... "
    "How can I help you"
)

MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2
RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 100
MAX_LISTEN_RETRIES = 3
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# Webcam / person-detection config
CAMERA_INDEX = 0
FACE_CONFIRM_FRAMES = 5
FACE_DETECT_COOLDOWN_SECONDS = 15
FACE_DETECT_INTERVAL = 0.15

# ---------------------------------------------------------------------------
# Conversation state machine - the single source of truth for BOTH displays.
# Every call to set_state() automatically updates eye_manager too, so you
# never have to remember to update the OLED separately.
# ---------------------------------------------------------------------------
STATE_IDLE = "idle"
STATE_GREETING = "greeting"
STATE_LISTENING = "listening"
STATE_THINKING = "thinking"
STATE_SPEAKING = "speaking"
STATE_CONFUSED = "confused"

state_lock = threading.Lock()
current_state = STATE_IDLE
transcript_queue = queue.Queue()
conversation_active_event = threading.Event()

BUTTON_PIN = 21
LONG_PRESS_THRESHOLD = 1.5  # seconds

button = Button(BUTTON_PIN, bounce_time=0.05)

VISITOR_BUTTON_PIN = 12
visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)   # manual fallback trigger

system_paused = threading.Event()   # long-press toggles this
mic_muted = threading.Event()       # short-press toggles this
_press_start_time = None


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state
    eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


def get_state():
    with state_lock:
        return current_state


def _on_button_pressed():
    global _press_start_time
    _press_start_time = time.time()


def _on_button_released():
    global _press_start_time
    if _press_start_time is None:
        return
    duration = time.time() - _press_start_time
    _press_start_time = None

    if duration >= LONG_PRESS_THRESHOLD:
        _toggle_system_paused()
    else:
        if system_paused.is_set():
            return
        _toggle_mic_muted()


def _toggle_system_paused():
    if system_paused.is_set():
        # ---- WAKING UP ----
        print("[button] Long press - WAKING UP")
        system_paused.clear()
        mic_muted.clear()
        display_manager.turn_on()
        threading.Thread(target=interaction_worker, daemon=True).start()
    else:
        # ---- GOING TO SLEEP ----
        print("[button] Long press - SLEEPING (idle mode)")
        system_paused.set()
        mic_muted.set()
        display_manager.turn_off()          # TFT fully off
        eye_manager.set_expression("happy") # OLED stays on, "speaking" look


def _toggle_mic_muted():
    if mic_muted.is_set():
        mic_muted.clear()
        print("[button] Mic ON")
        if not system_paused.is_set():
           display_manager.show_chat()
    else:
        mic_muted.set()
        print("[button] Mic OFF")


def _on_visitor_button_pressed():
    print(f"[button2] Visitor button pressed. Current state: {get_state()}")
    trigger_interaction()


button.when_pressed = _on_button_pressed
button.when_released = _on_button_released
visitor_button.when_pressed = _on_visitor_button_pressed

# ---------------------------------------------------------------------------
# Webcam person detection - fires trigger_interaction() automatically
# when a visitor's face is confirmed in front of the kiosk.
# ---------------------------------------------------------------------------
def _kiosk_is_busy():
    """Detector should stay quiet while paused/asleep or mid-conversation."""
    return system_paused.is_set() or get_state() != STATE_IDLE


person_detector = PersonDetector(
    on_person_detected=lambda: trigger_interaction(),
    camera_index=CAMERA_INDEX,
    confirm_frames=FACE_CONFIRM_FRAMES,
    cooldown_seconds=FACE_DETECT_COOLDOWN_SECONDS,
    detect_interval=FACE_DETECT_INTERVAL,
    is_busy=_kiosk_is_busy,
)

# ---------------------------------------------------------------------------
# Audio: greeting playback + word-by-word screen sync
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    """Speaks the greeting while the TFT reveals it word-by-word and the
    OLED shows happy eyes (set via set_state above), then both switch
    to the chat/idle-listening look once finished."""
    set_state(STATE_GREETING)
    motor_link.wiggle_start()

    greeting_active = threading.Event()
    greeting_active.set()

    def _speak():
        if os.path.exists(GREETING_AUDIO):
            pygame.mixer.music.load(GREETING_AUDIO)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        else:
            print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
            speak_live(GREETING_TEXT, rate=165)
        greeting_active.clear()

    speak_thread = threading.Thread(target=_speak, daemon=True)
    speak_thread.start()

    display_manager.show_greeting(
        GREETING_TEXT,
        is_active=lambda: greeting_active.is_set(),
    )

    speak_thread.join()
    motor_link.wiggle_stop()


# ---------------------------------------------------------------------------
# Speech-to-text (unchanged from your ALSA-based recorder)
# ---------------------------------------------------------------------------
recognizer = sr.Recognizer()


def _record_until_silence():
    temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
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
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    while proc.poll() is None:
        if mic_muted.is_set() or system_paused.is_set():
            proc.terminate()
            proc.wait()
            time.sleep(0.4)
            print("[mic] Recording cut short - mic muted/paused.")
            return None
        time.sleep(0.1)

    if proc.returncode != 0:
        print("[mic] Recording failed.")
        return None

    with wave.open(temp.name, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

    os.remove(temp.name)
    return audio.astype(np.int32)


def _save_and_extract_clean_16bit_mono(recording):
    with wave.open(RAW_MIC_FILE, "wb") as wf:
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

    with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(MIC_SAMPLE_RATE)
        wf_out.writeframes(scaled.tobytes())
    return True


def listen_and_transcribe():
    if mic_muted.is_set():
        print("[mic] Muted - skipping listen.")
        time.sleep(0.3)
        return None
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
    while True:
        while mic_muted.is_set():
            if system_paused.is_set():
                return None
            time.sleep(0.2)

        heard = listen_and_transcribe()
        if heard:
            return heard

        if mic_muted.is_set() or system_paused.is_set():
            continue

        attempt = 0
        while not heard and attempt < MAX_LISTEN_RETRIES:
            if mic_muted.is_set() or system_paused.is_set():
                break
            attempt += 1
            print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
            set_state(STATE_CONFUSED)
            speak_text(REPROMPT_TEXT)
            if system_paused.is_set():
                return None
            set_state(STATE_LISTENING)

            display_manager.set_status("listening")
            heard = listen_and_transcribe()

        if heard:
            return heard
        if mic_muted.is_set() or system_paused.is_set():
            continue

        return None


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Interaction worker: greeting -> (listen -> think -> speak) repeated
# ---------------------------------------------------------------------------
def interaction_worker():
    conversation_active_event.set()

    display_manager.clear_messages()
    play_greeting_and_wait()

    display_manager.show_chat()
    conversation_history = []

    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            if system_paused.is_set():
                print("[mic] Paused mid-conversation - ending silently.")
                break
            print("[mic] Still nothing heard after retries - ending conversation.")
            set_state(STATE_CONFUSED)
            display_manager.set_status("")
            speak_text(GIVE_UP_TEXT)
            display_manager.add_message("bot", GIVE_UP_TEXT)
            time.sleep(1.0)
            break

        display_manager.add_message("user", heard)
        display_manager.set_status("")

        set_state(STATE_THINKING)
        display_manager.set_status("thinking")
        reply = process_query(heard, conversation_history)
        transcript_queue.put((heard, reply))

        display_manager.add_message("bot", reply)
        display_manager.set_status("speaking")
        set_state(STATE_SPEAKING)
        speak_text(reply)
        display_manager.set_status("")
        turns += 1

        if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
            print("[mic] Goodbye phrase detected - ending conversation.")
            break

    conversation_active_event.clear()
    set_state(STATE_IDLE)
    if not system_paused.is_set():
        display_manager.show_idle()


def trigger_interaction():
    if system_paused.is_set():
        print("[trigger] System is paused - ignoring visitor trigger.")
        return
    if get_state() != STATE_IDLE:
        return
    threading.Thread(target=interaction_worker, daemon=True).start()


# ---------------------------------------------------------------------------
# Idle wait loop - webcam + visitor button + control button all drive
# the kiosk now; nothing left to poll on the main thread.
# ---------------------------------------------------------------------------
def idle_wait_loop():
    """Blocks the main thread forever — all real work happens on the
    webcam-detector thread and the gpiozero button callback threads."""
    print("Ready. Webcam is watching for visitors. "
          "You can also press the visitor button, "
          "or long-press the control button to sleep/wake.")
    from signal import pause
    pause()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()
    motor_link.start()

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    person_detector.start()

    print("Ready. Waiting for a visitor via webcam. Ctrl+C to quit.")
    try:
        idle_wait_loop()  # blocks main thread
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        person_detector.stop()
        display_manager.stop()
        eye_manager.stop()
        motor_link.stop()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()