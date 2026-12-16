#!/usr/bin/env python3
"""
TARA - Autonomous Person-Following Robot + Voice Conversation
-----------------------------------------------------------------------
Starts following immediately on launch, no trigger needed.
YOLOv8n (NCNN) detection -> follow person
On first confirmed person: stop, greet, listen -> LLM -> speak (loop)
On conversation end: resume following the same person
When the person is lost for too long, the robot goes back to searching/idle
and automatically starts a new follow session.
Downward ultrasonic = fall/cliff safety override (always active)

HARDWARE
--------
Motors (L298N):      ENA=GPIO12 IN1=GPIO23 IN2=GPIO24 ENB=GPIO13 IN3=GPIO27 IN4=GPIO22
Cliff ultrasonic:     TRIG=GPIO5 ECHO=GPIO6
Mic (I2S, e.g. INMP441): 3.3V=pin1, GND=pin6/9, BCLK=GPIO18(pin12),
                          LRCLK=GPIO19(pin35), DIN=GPIO20(pin38)
  -> requires dtparam=i2s=on + dtoverlay=googlevoicehat-soundcard in config.txt
  -> run `arecord -l` and set MIC_ALSA_DEVICE below to match
"""

import time
import os
import wave
import tempfile
import subprocess
import numpy as np
import pygame
import speech_recognition as sr

import RPi.GPIO as GPIO
from picamera2 import Picamera2
from ultralytics import YOLO

from bg_music import init_bg_music, start_bg_music, stop_bg_music
from tts_utils import speak_live
from llm import ask_llm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ================================================================
# PIN CONFIGURATION (BCM numbering)
# ================================================================
ENA = 12
IN1 = 23
IN2 = 24
ENB = 13
IN3 = 27
IN4 = 22
CLIFF_TRIG = 5
CLIFF_ECHO = 6

# ================================================================
# MOTOR PARAMETERS
# ================================================================
MAX_SPEED = 100
MIN_SPEED = 70
PWM_FREQUENCY = 100

# ================================================================
# CAMERA / DETECTION PARAMETERS
# ================================================================
FRAME_WIDTH = 640
FRAME_HEIGHT = 480
CENTER_DEADZONE = 0.15
STOP_SIZE_RATIO = 0.55
MAX_PERSON_AREA = FRAME_WIDTH * FRAME_HEIGHT * STOP_SIZE_RATIO
FOLLOW_BASE_SPEED = 40
SEARCH_SPEED = 25
YOLO_CONF_THRESHOLD = 0.5

# ================================================================
# IDLE / SESSION PARAMETERS
# ================================================================
NO_MOTION_TIMEOUT = 8.0
NO_PERSON_IN_CAMERA_TIMEOUT = 4.0

# ================================================================
# CLIFF / FALL DETECTION PARAMETERS
# ================================================================
CLIFF_THRESHOLD_CM = 30
CLIFF_CHECK_TIMEOUT = 0.03

# ================================================================
# MIC / VOICE CONFIG
# ================================================================
MIC_ALSA_DEVICE = "plughw:3,0"
MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2
RECORD_SECONDS = 8

RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")
GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 100
MAX_LISTEN_RETRIES = 3
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

recognizer = sr.Recognizer()

# ================================================================
# GPIO SETUP
# ================================================================
GPIO.setmode(GPIO.BCM)
GPIO.setwarnings(False)

for pin in [ENA, IN1, IN2, ENB, IN3, IN4]:
    GPIO.setup(pin, GPIO.OUT)
GPIO.setup(CLIFF_TRIG, GPIO.OUT)
GPIO.setup(CLIFF_ECHO, GPIO.IN)
GPIO.output(CLIFF_TRIG, False)

pwm_a = GPIO.PWM(ENA, PWM_FREQUENCY)
pwm_b = GPIO.PWM(ENB, PWM_FREQUENCY)
pwm_a.start(0)
pwm_b.start(0)

# ================================================================
# MOTOR CONTROL
# ================================================================
def set_both_motors(left_speed, right_speed):
    left_speed = max(-MAX_SPEED, min(MAX_SPEED, left_speed))
    right_speed = max(-MAX_SPEED, min(MAX_SPEED, right_speed))

    if left_speed > 0:
        GPIO.output(IN1, GPIO.HIGH); GPIO.output(IN2, GPIO.LOW)
    elif left_speed < 0:
        GPIO.output(IN1, GPIO.LOW); GPIO.output(IN2, GPIO.HIGH)
    else:
        GPIO.output(IN1, GPIO.LOW); GPIO.output(IN2, GPIO.LOW)

    abs_left = abs(left_speed)
    if 0 < abs_left < MIN_SPEED:
        abs_left = MIN_SPEED
    pwm_a.ChangeDutyCycle(abs_left)

    if right_speed > 0:
        GPIO.output(IN3, GPIO.HIGH); GPIO.output(IN4, GPIO.LOW)
    elif right_speed < 0:
        GPIO.output(IN3, GPIO.LOW); GPIO.output(IN4, GPIO.HIGH)
    else:
        GPIO.output(IN3, GPIO.LOW); GPIO.output(IN4, GPIO.LOW)

    abs_right = abs(right_speed)
    if 0 < abs_right < MIN_SPEED:
        abs_right = MIN_SPEED
    pwm_b.ChangeDutyCycle(abs_right)

def stop_motors():
    set_both_motors(0, 0)

def cleanup():
    stop_motors()
    pwm_a.stop()
    pwm_b.stop()
    GPIO.cleanup()
    print("\n✓ GPIO cleaned up")

# ================================================================
# CLIFF / FALL DETECTION
# ================================================================
def get_cliff_distance():
    GPIO.output(CLIFF_TRIG, True)
    time.sleep(0.00001)
    GPIO.output(CLIFF_TRIG, False)

    timeout = time.time() + CLIFF_CHECK_TIMEOUT
    pulse_start = time.time()
    while GPIO.input(CLIFF_ECHO) == 0:
        if time.time() > timeout:
            return -1
        pulse_start = time.time()

    pulse_end = time.time()
    while GPIO.input(CLIFF_ECHO) == 1:
        if time.time() > timeout:
            return -1
        pulse_end = time.time()

    duration = pulse_end - pulse_start
    return round((duration * 34300) / 2, 1)

def is_edge_detected():
    dist = get_cliff_distance()
    if dist == -1 or dist > CLIFF_THRESHOLD_CM:
        return True
    return False

# ================================================================
# YOLO PERSON DETECTION
# ================================================================
def detect_largest_person(model, frame):
    results = model(frame, classes=[0], verbose=False, conf=YOLO_CONF_THRESHOLD)
    boxes = results[0].boxes
    if len(boxes) == 0:
        return False, 0, 0, None

    best_area = 0
    best_box = None
    for box in boxes:
        x1, y1, x2, y2 = box.xyxy[0].tolist()
        area = (x2 - x1) * (y2 - y1)
        if area > best_area:
            best_area = area
            best_box = (int(x1), int(y1), int(x2 - x1), int(y2 - y1))

    x, y, w, h = best_box
    center_x = x + w // 2
    return True, center_x, best_area, best_box

def compute_follow_speeds(center_x, area):
    if area >= MAX_PERSON_AREA:
        return 0, 0, "TARGET_REACHED"

    error = (center_x - FRAME_WIDTH / 2) / (FRAME_WIDTH / 2)
    turn_adjustment = error * 35
    proximity_factor = 1.0 - min(area / MAX_PERSON_AREA, 1.0)
    speed = FOLLOW_BASE_SPEED + (proximity_factor * 15)

    if abs(error) <= CENTER_DEADZONE:
        left_speed = right_speed = speed
        status = "CENTERED"
    else:
        left_speed = speed - turn_adjustment
        right_speed = speed + turn_adjustment
        status = "TRACKING_LEFT" if error < 0 else "TRACKING_RIGHT"

    return left_speed, right_speed, status

# ================================================================
# VOICE: record / transcribe / speak
# ================================================================
def _record_fixed_duration():
    temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temp.close()
    cmd = [
        "arecord", "-D", MIC_ALSA_DEVICE,
        "-f", "S16_LE", "-r", str(MIC_SAMPLE_RATE),
        "-c", str(MIC_CHANNELS), "-d", str(RECORD_SECONDS),
        temp.name,
    ]
    print("[mic] Recording...")
    try:
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except subprocess.CalledProcessError:
        print("[mic] Recording failed.")
        os.remove(temp.name)
        return None

    with wave.open(temp.name, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16)
        audio = audio.reshape(-1, MIC_CHANNELS)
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
    recording = _record_fixed_duration()
    if recording is None:
        return None
    if not _save_and_extract_clean_16bit_mono(recording):
        print("[mic] No usable signal - check wiring.")
        return None
    with sr.AudioFile(CLEAN_MIC_FILE) as source:
        audio = recognizer.record(source)
    try:
        return recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        print("[mic] Heard something, couldn't understand it.")
        return None
    except sr.RequestError as e:
        print(f"[mic] Speech API error: {e}")
        return None

def listen_with_retries():
    heard = listen_and_transcribe()
    attempt = 0
    while not heard and attempt < MAX_LISTEN_RETRIES:
        attempt += 1
        print(f"[mic] Retry {attempt}/{MAX_LISTEN_RETRIES}")
        speak_text(REPROMPT_TEXT)
        heard = listen_and_transcribe()
    return heard

def speak_text(text):
    duck_bg = globals().get("duck_bg_music")
    unduck_bg = globals().get("unduck_bg_music")
    if duck_bg: duck_bg()
    speak_live(text, rate=165)
    if unduck_bg: unduck_bg()

def play_greeting_and_wait():
    if not os.path.exists(GREETING_AUDIO):
        speak_live("Hi.... What's up, buddy? Great to see you. I am Tara.")
        return
    pygame.mixer.music.load(GREETING_AUDIO)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.05)

# ================================================================
# CONVERSATION (runs while robot is stopped)
# ================================================================
def run_conversation():
    """Stationary listen -> think -> speak loop. Returns when done."""
    stop_motors()
    start_bg_music()
    play_greeting_and_wait()
    stop_bg_music()

    conversation_history = []
    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            speak_text(GIVE_UP_TEXT)
            time.sleep(1.0)
            break

        print(f"[Visitor]: {heard}")
        reply = ask_llm(heard, history=conversation_history)
        print(f"[Tara]: {reply}")

        speak_text(reply)
        turns += 1

        if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
            print("[mic] Goodbye phrase detected - ending conversation.")
            break

    print("[conversation] Ended - resuming follow behavior.")

# ================================================================
# ACTIVE FOLLOW SESSION (runs after spacebar trigger)
# ================================================================
def run_active_follow_session(model, picam2):
    print("\n🚶 Starting active follow session")
    last_person_seen = time.time()
    person_ever_confirmed = False

    while True:
        if is_edge_detected():
            stop_motors()
            print("⚠️ EDGE DETECTED - halting immediately")
            time.sleep(0.1)
            continue

        frame = picam2.capture_array()
        found, center_x, area, box = detect_largest_person(model, frame)

        if found:
            last_person_seen = time.time()

            if not person_ever_confirmed:
                person_ever_confirmed = True
                run_conversation()   # blocks; robot stays stopped throughout
                last_person_seen = time.time()
                continue

            left_speed, right_speed, status = compute_follow_speeds(center_x, area)
            set_both_motors(left_speed, right_speed)
            print(f"{status:<16} | center_x={center_x:<4} area={int(area):<6} "
                  f"L={left_speed:.1f} R={right_speed:.1f}")
        else:
            stop_motors()
            print("NO_PERSON_IN_FRAME | holding position")

        no_person_elapsed = time.time() - last_person_seen

        if no_person_elapsed > NO_PERSON_IN_CAMERA_TIMEOUT:
            print("💤 No person for a while -> returning to idle")
            stop_motors()
            return

        time.sleep(0.01)

# ================================================================
# MAIN
# ================================================================
def main():
    print("\n" + "="*60)
    print("TARA - AUTONOMOUS YOLO FOLLOW + VOICE CONVERSATION")
    print("="*60)

    pygame.mixer.init()
    init_bg_music()

    print("Loading YOLO NCNN model...")
    model = YOLO("yolov8n_ncnn_model")
    print("✓ Model loaded")

    print("Initializing camera...")
    picam2 = Picamera2()
    config = picam2.create_preview_configuration(
        main={"size": (FRAME_WIDTH, FRAME_HEIGHT), "format": "RGB888"}
    )
    picam2.configure(config)
    picam2.start()
    time.sleep(2)
    print("✓ Camera ready")

    print("\nStarting immediately - no trigger required.\n")

    try:
        while True:
            if is_edge_detected():
                stop_motors()
                time.sleep(0.1)
                continue

            run_active_follow_session(model, picam2)
            print("\n🔁 Session ended - restarting follow session...")

    except KeyboardInterrupt:
        print("\n\n⚠ Program interrupted by user")
    finally:
        cleanup()
        picam2.stop()
        pygame.quit()
        print("\n✓ Program ended successfully")

if __name__ == "__main__":
    main()
