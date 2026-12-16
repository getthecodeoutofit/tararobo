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
import person_detector
from gpiozero import Button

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

PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving
APPROACH_MAX_DURATION = 15.0  # safety backstop (seconds) in case the sensor never fires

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
visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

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


# ---------------------------------------------------------------------------
# Safety: ultrasonic fall/edge detection callback
# ---------------------------------------------------------------------------
def _on_fall_detected(reason):
    print(f"[safety] Fall/edge detected: {reason} - halting robot.")
    # The Arduino has already stopped the motors itself; this just makes
    # the rest of the app (display/mic/conversation) stand down too.
    system_paused.set()
    mic_muted.set()
    display_manager.turn_off()
    eye_manager.set_expression("confused")


motor_link.on_fall_detected = _on_fall_detected


# ---------------------------------------------------------------------------
# Button handling
# ---------------------------------------------------------------------------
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
        # Just clear the pause and return to idle. Do NOT start a
        # conversation directly here - presence_watch_loop (camera) or
        # the visitor button will call trigger_interaction() once
        # someone is actually detected in frame. This is what makes
        # camera detection work again after a sleep/wake cycle instead
        # of the greeting firing blind.
        print("[button] Long press - WAKING UP")
        system_paused.clear()
        mic_muted.clear()
        motor_link.clear_fault()
        display_manager.turn_on()
        eye_manager.set_expression("idle")
        set_state(STATE_IDLE)
        display_manager.show_idle()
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
# Audio: greeting playback + word-by-word screen sync
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    """Speaks the greeting while the TFT reveals it word-by-word and the
    OLED shows happy eyes (set via set_state above), then both switch
    to the chat/idle-listening look once finished."""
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

    # Reveal text on screen in sync with the speech; stops early if the
    # speech thread finishes first (is_active checks greeting_active).
    display_manager.show_greeting(
        GREETING_TEXT,
        is_active=lambda: greeting_active.is_set(),
    )

    speak_thread.join()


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
        # Wait silently while muted — not a failure, not an attempt
        while mic_muted.is_set():
            if system_paused.is_set():
                return None
            time.sleep(0.2)

        heard = listen_and_transcribe()
        if heard:
            return heard

        # Got muted mid-record (or paused) — go back to silent waiting, don't count as a failure
        if mic_muted.is_set() or system_paused.is_set():
            continue

        # Genuine "didn't understand" — normal retry+reprompt flow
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
            continue   # muted during retries — wait silently, don't give up

        return None    # genuinely gave up, mute/pause never involved


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Motion with ultrasonic safety: drive in the given direction and keep
# going until the ultrasonic sensor raises a fall/edge alert (motor_link
# sets its fault flag via _on_fall_detected), or until a maximum safety
# timeout elapses as a last-resort backstop. Used for BOTH the forward
# approach and the backward retreat so an edge is caught either way -
# the Arduino polls the HC-SR04 continuously regardless of direction.
# ---------------------------------------------------------------------------
def move_until_alert(direction):
    """direction: 'forward' or 'backward'"""
    print(f"[motion] Moving {direction} until ultrasonic alert...")

    if direction == "forward":
        motor_link.move_forward(wait=False)
    elif direction == "backward":
        motor_link.move_backward(wait=False)
    else:
        raise ValueError(f"Unknown direction: {direction}")

    start = time.time()
    while not motor_link.is_faulted():
        if time.time() - start > APPROACH_MAX_DURATION:
            print(f"[motion] Max {direction} duration reached - stopping as a precaution.")
            break
        time.sleep(APPROACH_POLL_INTERVAL)

    motor_link.send_stop()

    if motor_link.is_faulted():
        print(f"[motion] Ultrasonic alert triggered during {direction} move - stopped.")
        return False  # signal caller that a fault occurred

    return True


# ---------------------------------------------------------------------------
# Interaction worker: approach -> greeting -> (listen -> think -> speak)
# repeated -> retreat
# ---------------------------------------------------------------------------
def interaction_worker():
    conversation_active_event.set()

    # Only physically approach if a person is actually there right now and
    # the robot isn't in a safety fault state.
    if person_detector.is_person_present() and not motor_link.is_faulted():
        set_state(STATE_LISTENING)
        display_manager.set_status("approaching")
        moved = move_until_alert("forward")
        if not moved:
            # Fault fired mid-move (fall/edge detected) - bail out cleanly.
            print("[interaction] Aborting - fault during approach.")
            conversation_active_event.clear()
            set_state(STATE_IDLE)
            return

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
        # Conversation is over - retreat back to the resting position,
        # unless a fault already happened along the way. Uses the same
        # ultrasonic-monitored move as the approach, so an edge during
        # the retreat is caught too.
        if not motor_link.is_faulted():
            retreated = move_until_alert("backward")
            if not retreated:
                print("[interaction] Fault during retreat - staying put until CLEAR_FAULT.")


def trigger_interaction():
    if system_paused.is_set():
        print("[button] System is paused - ignoring visitor trigger.")
        return
    if get_state() != STATE_IDLE:
        return
    threading.Thread(target=interaction_worker, daemon=True).start()


# ---------------------------------------------------------------------------
# Camera presence watch: auto-triggers a conversation whenever the camera
# sees someone and the robot is idle and not paused. This is what makes
# detection "just work" continuously, including right after a wake-up,
# since this loop never stops running once main() starts it.
# ---------------------------------------------------------------------------
def presence_watch_loop():
    while True:
        if (not system_paused.is_set()
                and get_state() == STATE_IDLE
                and person_detector.is_person_present()):
            trigger_interaction()
        time.sleep(PRESENCE_POLL_INTERVAL)


# ---------------------------------------------------------------------------
# Idle wait: blocks the main thread. All real work happens on the
# gpiozero button callbacks and the background threads (presence watch,
# motor link reader). The ultrasonic sensor is used for fall/edge safety,
# not as the visitor-detection trigger - that's the camera's job.
# ---------------------------------------------------------------------------
def idle_wait_loop():
    print("Ready. Press the visitor button, or just stand in view of the camera. "
          "Long-press the control button to sleep/wake.")
    from signal import pause
    pause()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()
    motor_link.start()
    person_detector.start()

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    threading.Thread(target=presence_watch_loop, daemon=True).start()

    print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
    try:
        idle_wait_loop()  # blocks main thread
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        display_manager.stop()
        eye_manager.stop()
        person_detector.stop()
        motor_link.stop()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()