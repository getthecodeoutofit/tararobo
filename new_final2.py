# import os
# import sys
# import time
# import threading
# import queue
# import wave
# import tempfile
# import subprocess

# import numpy as np
# import pygame
# import speech_recognition as sr

# from tts_utils import speak_live
# from llm import ask_llm
# from display import display_manager2
# from eyes import eye_manager
# import motor_link
# import person_detector
# from gpiozero import Button

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # ---------------------------------------------------------------------------
# # Config
# # ---------------------------------------------------------------------------
# GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# GREETING_TEXT = (
#     "Hi....,I am Tara. Welcome to TCS.... "
#     "We have a lot of exciting things happening here. "
#     "I am here to make your visit seamless.... "
#     "How can I help you"
# )

# MIC_SAMPLE_RATE = 48000
# MIC_CHANNELS = 2
# RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# MAX_CONVERSATION_TURNS = 100
# MAX_LISTEN_RETRIES = 3
# REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving

# # Button-triggered approach: drive until fault, with this as a last-resort
# # safety backstop (not the "normal" stop condition).
# APPROACH_MAX_DURATION = 15.0

# # Camera-triggered approach: drive forward for this many seconds, or stop
# # immediately if the ultrasonic sensor reports an edge/fall - whichever
# # happens first. Change this single value to tune the approach duration.
# FORWARD_DURATION_S = 5.0

# # ---------------------------------------------------------------------------
# # Conversation state machine - the single source of truth for BOTH displays.
# # Every call to set_state() automatically updates eye_manager too, so you
# # never have to remember to update the OLED separately.
# # ---------------------------------------------------------------------------
# STATE_IDLE = "idle"
# STATE_GREETING = "greeting"
# STATE_LISTENING = "listening"
# STATE_THINKING = "thinking"
# STATE_SPEAKING = "speaking"
# STATE_CONFUSED = "confused"

# state_lock = threading.Lock()
# current_state = STATE_IDLE
# transcript_queue = queue.Queue()
# conversation_active_event = threading.Event()

# BUTTON_PIN = 21
# LONG_PRESS_THRESHOLD = 1.5  # seconds

# button = Button(BUTTON_PIN, bounce_time=0.05)

# VISITOR_BUTTON_PIN = 12
# visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# system_paused = threading.Event()   # long-press toggles this
# mic_muted = threading.Event()       # short-press toggles this
# _press_start_time = None


# def set_state(new_state):
#     global current_state
#     with state_lock:
#         if current_state != new_state:
#             print(f"[state] {current_state} -> {new_state}")
#             current_state = new_state
#     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# def get_state():
#     with state_lock:
#         return current_state


# # ---------------------------------------------------------------------------
# # Safety: ultrasonic fall/edge detection callback
# # Note: reason will be "EDGE" (or whatever string the Nano sends) now that
# # the sensor is mounted facing down for table-edge detection, rather than
# # the old forward-facing "OBSTACLE" reason. This handler doesn't care which
# # - any FALL report from the Nano halts the robot the same way.
# # ---------------------------------------------------------------------------
# def _on_fall_detected(reason):
#     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
#     # The Arduino has already stopped the motors itself; this just makes
#     # the rest of the app (display/mic/conversation) stand down too.
#     system_paused.set()
#     mic_muted.set()
#     display_manager.turn_off()
#     eye_manager.set_expression("confused")


# motor_link.on_fall_detected = _on_fall_detected


# # ---------------------------------------------------------------------------
# # Button handling
# # ---------------------------------------------------------------------------
# def _on_button_pressed():
#     global _press_start_time
#     _press_start_time = time.time()


# def _on_button_released():
#     global _press_start_time
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             return
#         _toggle_mic_muted()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         mic_muted.clear()
#         motor_link.clear_fault()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         mic_muted.set()
#         display_manager.turn_off()          # TFT fully off
#         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# def _toggle_mic_muted():
#     if mic_muted.is_set():
#         mic_muted.clear()
#         print("[button] Mic ON")
#         if not system_paused.is_set():
#             display_manager.show_chat()
#     else:
#         mic_muted.set()
#         print("[button] Mic OFF")


# def _on_visitor_button_pressed():
#     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
#     # Push button triggers physical movement (forward, ultrasonic edge-monitored),
#     # using the longer safety-backstop duration since it's a manual "go until
#     # something stops you" action rather than a timed approach.
#     trigger_interaction(move=True, approach_duration=APPROACH_MAX_DURATION)


# button.when_pressed = _on_button_pressed
# button.when_released = _on_button_released
# visitor_button.when_pressed = _on_visitor_button_pressed

# # ---------------------------------------------------------------------------
# # Audio: greeting playback + word-by-word screen sync
# # ---------------------------------------------------------------------------
# def play_greeting_and_wait():
#     set_state(STATE_GREETING)

#     greeting_active = threading.Event()
#     greeting_active.set()

#     def _speak():
#         if os.path.exists(GREETING_AUDIO):
#             pygame.mixer.music.load(GREETING_AUDIO)
#             pygame.mixer.music.play()
#             while pygame.mixer.music.get_busy():
#                 time.sleep(0.05)
#         else:
#             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
#             speak_live(GREETING_TEXT, rate=165)
#         greeting_active.clear()

#     speak_thread = threading.Thread(target=_speak, daemon=True)
#     speak_thread.start()

#     display_manager.show_greeting(
#         GREETING_TEXT,
#         is_active=lambda: greeting_active.is_set(),
#     )

#     speak_thread.join()


# # ---------------------------------------------------------------------------
# # Speech-to-text
# # ---------------------------------------------------------------------------
# recognizer = sr.Recognizer()


# def _record_until_silence():
#     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
#     temp.close()

#     cmd = [
#         "arecord",
#         "-D", "plughw:3,0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

#     while proc.poll() is None:
#         if mic_muted.is_set() or system_paused.is_set():
#             proc.terminate()
#             proc.wait()
#             time.sleep(0.4)
#             print("[mic] Recording cut short - mic muted/paused.")
#             return None
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         print("[mic] Recording failed.")
#         return None

#     with wave.open(temp.name, "rb") as wf:
#         frames = wf.readframes(wf.getnframes())
#         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

#     os.remove(temp.name)
#     return audio.astype(np.int32)


# def _save_and_extract_clean_16bit_mono(recording):
#     with wave.open(RAW_MIC_FILE, "wb") as wf:
#         wf.setnchannels(MIC_CHANNELS)
#         wf.setsampwidth(4)
#         wf.setframerate(MIC_SAMPLE_RATE)
#         wf.writeframes(recording.tobytes())

#     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
#     best_channel = int(np.argmax(levels))
#     if levels[best_channel] < 50:
#         return False

#     channel_data = recording[:, best_channel].astype(np.float64)
#     peak = np.abs(channel_data).max()
#     if peak == 0:
#         return False
#     normalized = channel_data / peak * 32000
#     scaled = normalized.astype(np.int16)

#     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
#         wf_out.setnchannels(1)
#         wf_out.setsampwidth(2)
#         wf_out.setframerate(MIC_SAMPLE_RATE)
#         wf_out.writeframes(scaled.tobytes())
#     return True


# def listen_and_transcribe():
#     if mic_muted.is_set():
#         print("[mic] Muted - skipping listen.")
#         time.sleep(0.3)
#         return None
#     recording = _record_until_silence()
#     if recording is None:
#         print("[mic] No speech detected within the wait window.")
#         return None
#     if not _save_and_extract_clean_16bit_mono(recording):
#         print("[mic] No usable signal detected - check wiring/connection.")
#         return None
#     with sr.AudioFile(CLEAN_MIC_FILE) as source:
#         audio = recognizer.record(source)
#     try:
#         return recognizer.recognize_google(audio)
#     except sr.UnknownValueError:
#         print("[mic] Heard something, but couldn't understand it.")
#         return None
#     except sr.RequestError as e:
#         print(f"[mic] Speech API error (check internet): {e}")
#         return None


# def listen_with_retries():
#     while True:
#         while mic_muted.is_set():
#             if system_paused.is_set():
#                 return None
#             time.sleep(0.2)

#         heard = listen_and_transcribe()
#         if heard:
#             return heard

#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         attempt = 0
#         while not heard and attempt < MAX_LISTEN_RETRIES:
#             if mic_muted.is_set() or system_paused.is_set():
#                 break
#             attempt += 1
#             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#             set_state(STATE_CONFUSED)
#             speak_text(REPROMPT_TEXT)
#             if system_paused.is_set():
#                 return None
#             set_state(STATE_LISTENING)

#             display_manager.set_status("listening")
#             heard = listen_and_transcribe()

#         if heard:
#             return heard
#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         return None


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Motion with ultrasonic safety: drive forward and keep going until the
# # ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# # flag via _on_fall_detected), or until max_duration elapses - whichever
# # happens first.
# #
# # For the push button, max_duration is the generous APPROACH_MAX_DURATION
# # backstop (drive until something stops you). For camera-triggered visits,
# # max_duration is the shorter FORWARD_DURATION_S (a real timed approach).
# # ---------------------------------------------------------------------------
# def move_forward_until_alert(max_duration=APPROACH_MAX_DURATION):
#     print(f"[motion] Moving forward until ultrasonic alert (max {max_duration}s)...")
#     motor_link.move_forward(wait=False)

#     start = time.time()
#     while not motor_link.is_faulted():
#         if time.time() - start > max_duration:
#             print("[motion] Max duration reached - stopping.")
#             break
#         time.sleep(APPROACH_POLL_INTERVAL)

#     motor_link.send_stop()

#     if motor_link.is_faulted():
#         print("[motion] Ultrasonic alert triggered - stopped.")
#         return False  # signal caller that a fault occurred

#     return True


# # ---------------------------------------------------------------------------
# # Interaction worker: (optionally move forward) -> greeting ->
# # (listen -> think -> speak) repeated. No backward retreat - the robot
# # stays wherever it ended up.
# # ---------------------------------------------------------------------------
# def interaction_worker(move=False, approach_duration=APPROACH_MAX_DURATION):
#     conversation_active_event.set()

#     if move and not motor_link.is_faulted():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("approaching")
#         moved = move_forward_until_alert(max_duration=approach_duration)
#         if not moved:
#             print("[interaction] Aborting - fault during approach.")
#             conversation_active_event.clear()
#             set_state(STATE_IDLE)
#             return

#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS:
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         print("[mic] Listening...")
#         heard = listen_with_retries()

#         if not heard:
#             if system_paused.is_set():
#                 print("[mic] Paused mid-conversation - ending silently.")
#                 break
#             print("[mic] Still nothing heard after retries - ending conversation.")
#             set_state(STATE_CONFUSED)
#             display_manager.set_status("")
#             speak_text(GIVE_UP_TEXT)
#             display_manager.add_message("bot", GIVE_UP_TEXT)
#             time.sleep(1.0)
#             break

#         display_manager.add_message("user", heard)
#         display_manager.set_status("")

#         set_state(STATE_THINKING)
#         display_manager.set_status("thinking")
#         reply = process_query(heard, conversation_history)
#         transcript_queue.put((heard, reply))

#         display_manager.add_message("bot", reply)
#         display_manager.set_status("speaking")
#         set_state(STATE_SPEAKING)
#         speak_text(reply)
#         display_manager.set_status("")
#         turns += 1

#         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
#             print("[mic] Goodbye phrase detected - ending conversation.")
#             break

#     conversation_active_event.clear()
#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def trigger_interaction(move=False, approach_duration=APPROACH_MAX_DURATION):
#     if system_paused.is_set():
#         print("[button] System is paused - ignoring visitor trigger.")
#         return
#     if get_state() != STATE_IDLE:
#         return
#     threading.Thread(
#         target=interaction_worker,
#         kwargs={"move": move, "approach_duration": approach_duration},
#         daemon=True,
#     ).start()


# # ---------------------------------------------------------------------------
# # Camera presence watch: auto-triggers a conversation whenever the camera
# # sees someone and the robot is idle and not paused. Now that the robot
# # should physically approach a detected visitor, this moves the robot too:
# # forward for FORWARD_DURATION_S seconds, or until the ultrasonic sensor
# # reports an edge (depth >= threshold on the Nano) - whichever comes first.
# #
# # Because trigger_interaction() only fires while state == STATE_IDLE, and
# # interaction_worker() always returns state to STATE_IDLE when it finishes,
# # this naturally repeats: once a visit ends, the next detected person (the
# # same one returning, or someone new) triggers the whole approach+greeting
# # cycle again with no extra bookkeeping needed.
# # ---------------------------------------------------------------------------
# def presence_watch_loop():
#     if not getattr(person_detector, "camera_available", True):
#         print("[presence] Camera unavailable - presence watch disabled, "
#               "visitor button still works.")
#         return
#     while True:
#         if (not system_paused.is_set()
#                 and get_state() == STATE_IDLE
#                 and person_detector.is_person_present()):
#             trigger_interaction(move=True, approach_duration=FORWARD_DURATION_S)
#         time.sleep(PRESENCE_POLL_INTERVAL)


# # ---------------------------------------------------------------------------
# # Idle wait: blocks the main thread. All real work happens on the
# # gpiozero button callbacks and the background threads.
# # ---------------------------------------------------------------------------
# def idle_wait_loop():
#     print("Ready. Press the visitor button, or just stand in view of the camera. "
#           "Long-press the control button to sleep/wake.")
#     from signal import pause
#     pause()


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()
#     motor_link.start()
#     person_detector.start()

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     threading.Thread(target=presence_watch_loop, daemon=True).start()

#     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
#     try:
#         idle_wait_loop()  # blocks main thread
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         display_manager.stop()
#         eye_manager.stop()
#         person_detector.stop()
#         motor_link.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()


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
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# Pause between the end of one conversation and the start of the next
# greeting, so it isn't relentless when nobody actually responds.
POST_CONVERSATION_PAUSE = 5.0

# If nothing has been heard for this long AND the camera no longer sees a
# person, the conversation gives up quietly and returns to idle.
NO_ACTIVITY_TIMEOUT = 5.0
PRESENCE_POLL_INTERVAL = 0.2  # how often main_loop checks the camera for a new visitor

APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving

# Button-triggered approach: drive until fault, with this as a last-resort
# safety backstop (not the "normal" stop condition).
APPROACH_MAX_DURATION = 15.0

# Camera-triggered approach: drive forward for this many seconds, or stop
# immediately if the ultrasonic sensor reports an edge/fall - whichever
# happens first.
FORWARD_DURATION_S = 5.0

TRIGGER_BUTTON_PIN = 12         # short press: trigger conversation. long press: sleep/wake.
LONG_PRESS_THRESHOLD = 1.5      # seconds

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

_stop_event = threading.Event()

system_paused = threading.Event()   # long-press toggles this (sleep/idle mode)
mic_muted = threading.Event()       # set/cleared automatically (e.g. by safety stop)
trigger_event = threading.Event()   # set by short press - "person detected" trigger
_press_start_time = None

# Set to False if the Arduino/Nano isn't connected (e.g. /dev/ttyUSB0 missing).
# Movement is skipped gracefully whenever this is False - everything else
# (mic, camera, greeting, conversation) still works.
motors_available = True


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
# Any FALL/EDGE report from the Nano halts the robot and stands the rest
# of the app down too (display/mic/conversation).
# ---------------------------------------------------------------------------
def _on_fall_detected(reason):
    print(f"[safety] Fall/edge detected: {reason} - halting robot.")
    system_paused.set()
    mic_muted.set()
    display_manager.turn_off()
    eye_manager.set_expression("confused")


motor_link.on_fall_detected = _on_fall_detected


# ---------------------------------------------------------------------------
# Button handling - single button on GPIO 12.
# Short press: trigger a conversation ("person detected"), with the robot
# approaching first (same as before).
# Long press:  toggle sleep (idle/off) <-> awake.
# ---------------------------------------------------------------------------
trigger_button = Button(TRIGGER_BUTTON_PIN, bounce_time=0.2)


def _on_trigger_button_pressed():
    global _press_start_time
    print("[button] Pressed (pin 12)")
    _press_start_time = time.time()


def _on_trigger_button_released():
    global _press_start_time
    print("[button] Released (pin 12)")
    if _press_start_time is None:
        return
    duration = time.time() - _press_start_time
    _press_start_time = None
    print(f"[button] Press duration: {duration:.2f}s")

    if duration >= LONG_PRESS_THRESHOLD:
        _toggle_system_paused()
    else:
        if system_paused.is_set():
            print("[button] Ignored short press - system is paused (long-press to wake).")
            return
        print(f"[button] Trigger set. Current state: {get_state()}")
        trigger_event.set()


def _toggle_system_paused():
    if system_paused.is_set():
        # ---- WAKING UP ----
        print("[button] Long press - WAKING UP")
        system_paused.clear()
        mic_muted.clear()
        if motors_available:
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
        trigger_event.clear()
        display_manager.turn_off()
        eye_manager.set_expression("happy")


trigger_button.when_pressed = _on_trigger_button_pressed
trigger_button.when_released = _on_trigger_button_released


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
        "-D", "plughw:CARD=sndrpigooglevoi,DEV=0",
        "-f", "S16_LE",
        "-r", "48000",
        "-c", "2",
        "-d", "8",
        temp.name,
    ]

    print("[mic] Recording using ALSA...")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    while proc.poll() is None:
        if mic_muted.is_set() or system_paused.is_set():
            proc.terminate()
            proc.wait()
            time.sleep(0.4)
            print("[mic] Recording cut short - mic muted/paused.")
            return None
        time.sleep(0.1)

    if proc.returncode != 0:
        stderr_output = proc.stderr.read().decode(errors="replace").strip()
        print(f"[mic] Recording failed (arecord exit {proc.returncode}): {stderr_output}")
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
    print(f"[mic] Channel levels: {levels} (threshold 50, using channel {best_channel})")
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
    if mic_muted.is_set() or system_paused.is_set():
        print("[mic] Muted/paused - skipping listen.")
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


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Motion with ultrasonic safety: drive forward and keep going until the
# ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# flag via _on_fall_detected), or until max_duration elapses - whichever
# happens first. Skipped gracefully if no motor controller is connected.
# ---------------------------------------------------------------------------
def move_forward_until_alert(max_duration=APPROACH_MAX_DURATION):
    if not motors_available:
        print("[motion] Motors unavailable - skipping movement.")
        return True

    print(f"[motion] Moving forward until ultrasonic alert (max {max_duration}s)...")
    motor_link.move_forward(wait=False)

    start = time.time()
    while not motor_link.is_faulted():
        if time.time() - start > max_duration:
            print("[motion] Max duration reached - stopping.")
            break
        time.sleep(APPROACH_POLL_INTERVAL)

    motor_link.send_stop()

    if motor_link.is_faulted():
        print("[motion] Ultrasonic alert triggered - stopped.")
        return False  # signal caller that a fault occurred

    return True


# ---------------------------------------------------------------------------
# Conversation: (optionally move forward) -> greeting -> (listen -> think ->
# speak) repeated, with a presence+timeout aware give-up condition.
# ---------------------------------------------------------------------------
def run_conversation(move=False, approach_duration=APPROACH_MAX_DURATION):
    if move and (not motors_available or not motor_link.is_faulted()):
        set_state(STATE_LISTENING)
        display_manager.set_status("approaching")
        moved = move_forward_until_alert(max_duration=approach_duration)
        if not moved:
            print("[interaction] Aborting - fault during approach.")
            set_state(STATE_IDLE)
            if not system_paused.is_set():
                display_manager.show_idle()
            return

    display_manager.clear_messages()
    play_greeting_and_wait()

    display_manager.show_chat()
    conversation_history = []

    last_activity_time = time.time()
    turns = 0
    while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")
        print("[mic] Listening...")
        heard = listen_and_transcribe()

        if heard:
            last_activity_time = time.time()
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
            continue

        if system_paused.is_set():
            print("[mic] Paused mid-conversation - ending silently.")
            break

        # Nothing heard this cycle - decide whether to give up or reprompt.
        idle_seconds = time.time() - last_activity_time
        person_here = (
            person_detector.is_person_present()
            if getattr(person_detector, "camera_available", True)
            else True  # no camera to check - fall back to the old behavior
        )

        if idle_seconds >= NO_ACTIVITY_TIMEOUT and not person_here:
            print(f"[mic] No activity for {idle_seconds:.1f}s and no person in frame - "
                  f"returning to idle quietly.")
            break

        print("[mic] Didn't catch that - re-prompting.")
        set_state(STATE_CONFUSED)
        speak_text(REPROMPT_TEXT)
        if system_paused.is_set():
            break
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")

    set_state(STATE_IDLE)
    if not system_paused.is_set():
        display_manager.show_idle()


def main_loop():
    print("Ready. Short-press GPIO 12 to trigger a conversation, or step into "
          "camera view. Long-press GPIO 12 to sleep/wake. Ctrl+C to quit.")

    person_was_present = False

    while not _stop_event.is_set():
        trigger_event.wait(timeout=PRESENCE_POLL_INTERVAL)

        if _stop_event.is_set():
            break

        manual_trigger = trigger_event.is_set()

        camera_trigger = False
        if getattr(person_detector, "camera_available", True):
            present = person_detector.is_person_present()
            if present and not person_was_present:
                camera_trigger = True
            person_was_present = present

        if not (manual_trigger or camera_trigger):
            continue

        trigger_event.clear()

        if system_paused.is_set():
            print("[main] Trigger ignored - system is paused.")
            continue

        if camera_trigger:
            print("[main] Person detected by camera - starting conversation.")
            run_conversation(move=True, approach_duration=FORWARD_DURATION_S)
        else:
            print("[main] Button trigger - starting conversation.")
            run_conversation(move=True, approach_duration=APPROACH_MAX_DURATION)

        if _stop_event.is_set():
            break

        trigger_event.clear()  # ignore any trigger presses that landed mid-conversation
        person_was_present = (
            person_detector.is_person_present()
            if getattr(person_detector, "camera_available", True)
            else False
        )
        print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before ready for next trigger.")
        time.sleep(POST_CONVERSATION_PAUSE)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()

    global motors_available
    try:
        motor_link.start()
        motors_available = True
    except Exception as e:
        print(f"[main] motor_link failed to start (no Arduino/Nano connected?): {e}")
        motors_available = False

    try:
        person_detector.start()
    except Exception as e:
        print(f"[main] person_detector failed to start (no camera?): {e}")
        person_detector.camera_available = False

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    try:
        main_loop()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        _stop_event.set()
        try:
            person_detector.stop()
        except Exception as e:
            print(f"[main] person_detector.stop() error (ignored): {e}")
        try:
            motor_link.stop()
        except Exception as e:
            print(f"[main] motor_link.stop() error (ignored): {e}")
        display_manager.stop()
        eye_manager.stop()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()