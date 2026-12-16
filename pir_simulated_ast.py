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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Hardware config — flip these once wiring is done
# ---------------------------------------------------------------------------
SIMULATE_PIR = True      # PIR is on the Nano, not connected yet -> simulate
SIMULATE_BUTTON = False  # Push button not wired yet -> simulate

# --- PIR (via Arduino Nano, sends "PIR:1" / "PIR:0" over serial USB) -------
PIR_SERIAL_PORT = "/dev/ttyUSB0"   # check with: ls /dev/tty*  (change as needed)
PIR_BAUD_RATE = 9600

# --- Push button (directly on Pi GPIO once wired) ---------------------------
BUTTON_GPIO_PIN = 16  # BCM numbering, change to whatever pin you use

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

MIC_OFF_TEXT = "Mic is off right now. Press the button when you're ready to talk."

TRIGGER_DELAY_SECONDS = 3

# ---------------------------------------------------------------------------
# Conversation state machine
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

# Mic on/off toggle state, controlled by the push button
mic_enabled = threading.Event()
mic_enabled.set()  # mic starts ON by default


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state
    eye_manager.set_state(new_state)


def get_state():
    with state_lock:
        return current_state


# ---------------------------------------------------------------------------
# PIR sensor listener (via Nano over serial), with simulate fallback
# ---------------------------------------------------------------------------
pir_triggered_event = threading.Event()


def pir_listener_real():
    """Reads 'PIR:1' lines from the Nano over serial and sets the event."""
    import serial  # pyserial — pip install pyserial --break-system-packages
    while True:
        try:
            with serial.Serial(PIR_SERIAL_PORT, PIR_BAUD_RATE, timeout=1) as ser:
                print(f"[pir] Connected to Nano on {PIR_SERIAL_PORT}")
                while True:
                    line = ser.readline().decode(errors="ignore").strip()
                    if not line:
                        continue
                    if "PIR:1" in line or line == "1":
                        print("[pir] Motion detected.")
                        pir_triggered_event.set()
        except Exception as e:
            print(f"[pir] Serial error ({e}) — retrying in 3s...")
            time.sleep(3)


def pir_listener_simulate():
    """No PIR wired yet — press Enter in the terminal to simulate motion."""
    print("[pir][SIM] Press ENTER in this terminal to simulate PIR motion detected.")
    while True:
        input()
        print("[pir][SIM] Simulated motion detected.")
        pir_triggered_event.set()


def start_pir_listener():
    target = pir_listener_simulate if SIMULATE_PIR else pir_listener_real
    threading.Thread(target=target, daemon=True).start()


# ---------------------------------------------------------------------------
# Push button listener (mic on/off), with simulate fallback
# ---------------------------------------------------------------------------
def button_listener_real():
    """Toggles mic_enabled each time the physical button is pressed."""
    from gpiozero import Button  # pip install gpiozero --break-system-packages
    button = Button(BUTTON_GPIO_PIN, bounce_time=0.1)

    def on_press():
        if mic_enabled.is_set():
            mic_enabled.clear()
            print("[button] Mic turned OFF.")
        else:
            mic_enabled.set()
            print("[button] Mic turned ON.")

    button.when_pressed = on_press
    while True:
        time.sleep(1)


def button_listener_simulate():
    """No button wired yet — type 'm' + Enter in the terminal to toggle mic."""
    print("[button][SIM] Type 'm' + Enter anytime to toggle mic ON/OFF.")
    while True:
        cmd = input()
        if cmd.strip().lower() == "m":
            if mic_enabled.is_set():
                mic_enabled.clear()
                print("[button][SIM] Mic turned OFF.")
            else:
                mic_enabled.set()
                print("[button][SIM] Mic turned ON.")


def start_button_listener():
    target = button_listener_simulate if SIMULATE_BUTTON else button_listener_real
    threading.Thread(target=target, daemon=True).start()


# ---------------------------------------------------------------------------
# Audio: greeting playback + word-by-word screen sync
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    set_state(STATE_GREETING)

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


# ---------------------------------------------------------------------------
# Speech-to-text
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
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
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


def wait_for_mic_enabled():
    """Blocks (in a light poll loop) while the mic is toggled off, letting
    the visitor know so they're not left wondering why nothing happens."""
    if mic_enabled.is_set():
        return
    print("[mic] Mic is OFF — waiting for button press to re-enable.")
    set_state(STATE_CONFUSED)
    display_manager.set_status("mic off")
    speak_text(MIC_OFF_TEXT)
    while not mic_enabled.is_set():
        time.sleep(0.2)
    display_manager.set_status("")


def listen_with_retries():
    wait_for_mic_enabled()
    heard = listen_and_transcribe()
    attempt = 0
    while not heard and attempt < MAX_LISTEN_RETRIES:
        attempt += 1
        print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
        set_state(STATE_CONFUSED)
        speak_text(REPROMPT_TEXT)
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")
        wait_for_mic_enabled()
        heard = listen_and_transcribe()
    return heard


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
    display_manager.show_idle()


def trigger_interaction():
    if get_state() != STATE_IDLE:
        return
    threading.Thread(target=interaction_worker, daemon=True).start()


# ---------------------------------------------------------------------------
# PIR-driven trigger loop (replaces the old timer-based auto_trigger_loop)
# ---------------------------------------------------------------------------
def pir_trigger_loop():
    print("[main] Waiting for PIR motion to trigger greeting...")
    while True:
        while get_state() != STATE_IDLE:
            time.sleep(0.2)

        pir_triggered_event.wait()   # blocks until PIR fires
        pir_triggered_event.clear()

        if get_state() == STATE_IDLE:
            print("[main] PIR motion -> triggering interaction.")
            trigger_interaction()

        while get_state() != STATE_IDLE:
            time.sleep(0.2)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    start_pir_listener()
    start_button_listener()

    print("Ready. Waiting for PIR motion. Ctrl+C to quit.")
    try:
        pir_trigger_loop()  # blocks main thread
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        display_manager.stop()
        eye_manager.stop()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()