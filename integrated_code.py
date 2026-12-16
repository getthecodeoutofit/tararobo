#!/usr/bin/env python3
"""
TARA - Autonomous Person-Following Robot + Voice Conversation + OLED Face
------------------------------------------------------------------------
PIR wake -> YOLOv8n (NCNN) detection -> follow person
On first confirmed person: stop, greet, listen -> LLM -> speak (loop)
On conversation end: resume following the same person
Downward ultrasonic = fall/cliff safety override (always active)
OLED eyes reflect whatever state TARA is in.

HARDWARE
--------
Motors (L298N):      ENA=GPIO12 IN1=GPIO23 IN2=GPIO24 ENB=GPIO13 IN3=GPIO27 IN4=GPIO22
PIR (HC-SR501):       GPIO4
Cliff ultrasonic:     TRIG=GPIO5 ECHO=GPIO6
OLED (SH1106, I2C):   0x3C
Mic (I2S, e.g. INMP441): 3.3V=pin1, GND=pin6/9, BCLK=GPIO18(pin12),
                          LRCLK=GPIO19(pin35), DIN=GPIO20(pin38)
  -> requires dtparam=i2s=on + dtoverlay=googlevoicehat-soundcard in config.txt
  -> run `arecord -l` and set MIC_ALSA_DEVICE below to match
"""

import RPi.GPIO as GPIO
import time
import threading
import math
import os
import wave
import tempfile
import subprocess
import numpy as np
import pygame
import speech_recognition as sr

from picamera2 import Picamera2
from ultralytics import YOLO
from luma.core.interface.serial import i2c
from luma.core.render import canvas
from luma.oled.device import sh1106

from bg_music import init_bg_music, start_bg_music, stop_bg_music
from tts_utils import speak_live
from llm import ask_llm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ================================================================
# PIN CONFIGURATION (BCM numbering)
# ================================================================
ENA = 12   # moved from 18 -> conflicted with I2S BCLK
IN1 = 23
IN2 = 24
ENB = 13   # moved from 19 -> conflicted with I2S LRCLK
IN3 = 27
IN4 = 22
PIR_PIN = 4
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
# PIR / IDLE PARAMETERS
# ================================================================
PIR_WARMUP_SECONDS = 5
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
# TODO: run `arecord -l` on the Pi and set this to match, e.g. "plughw:3,0"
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
GPIO.setup(PIR_PIN, GPIO.IN)
GPIO.setup(CLIFF_TRIG, GPIO.OUT)
GPIO.setup(CLIFF_ECHO, GPIO.IN)
GPIO.output(CLIFF_TRIG, False)

pwm_a = GPIO.PWM(ENA, PWM_FREQUENCY)
pwm_b = GPIO.PWM(ENB, PWM_FREQUENCY)
pwm_a.start(0)
pwm_b.start(0)

# ================================================================
# OLED SETUP
# ================================================================
serial = i2c(port=1, address=0x3C)
device = sh1106(serial, width=128, height=64, rotate=0)

WIDTH = device.width
HEIGHT = device.height
CENTER_X = WIDTH // 2
CENTER_Y = HEIGHT // 2
EYE_RADIUS = 28
PUPIL_RADIUS = 12
MAX_OFFSET = EYE_RADIUS - PUPIL_RADIUS - 3
EYE_SPACING = 68
LEFT_CX = CENTER_X - EYE_SPACING // 2
RIGHT_CX = CENTER_X + EYE_SPACING // 2
EYE_TOP = CENTER_Y - EYE_RADIUS

# ================================================================
# SHARED STATE (single source of truth for OLED + everything else)
# ================================================================
face_state_lock = threading.Lock()
current_face_state = "idle"

def set_face_state(new_state):
    global current_face_state
    with face_state_lock:
        if current_face_state != new_state:
            current_face_state = new_state

def get_face_state():
    with face_state_lock:
        return current_face_state

# ================================================================
# OLED DRAWING
# ================================================================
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

def frame_idle(t):
    lx = 0.15 * math.sin(t * 0.6)
    ly = 0.1 * math.sin(t * 0.4)
    blink_phase = (t % 4.0)
    openness = 1.0
    if blink_phase > 3.8:
        openness = 1.0 - (blink_phase - 3.8) / 0.2 * 0.9
    with canvas(device) as draw:
        draw_eyes(draw, lx, ly, openness=openness)

def frame_happy(t):
    bounce = int(2 * math.sin(t * 4))
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y + bounce, shape="arc_happy")
        draw_single_eye(draw, RIGHT_CX, CENTER_Y + bounce, shape="arc_happy")

def frame_listening(t):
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
    lx = 0.5 * math.sin(t * 0.7)
    ly = -0.5 + 0.1 * math.sin(t * 0.9)
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y, lx, ly, openness=1.0)
        draw_single_eye(draw, RIGHT_CX, CENTER_Y, lx, ly, openness=1.0)
        draw_eyebrow(draw, LEFT_CX, EYE_TOP, tilt=0.6, raise_amt=0.8)
        draw_eyebrow(draw, RIGHT_CX, EYE_TOP, tilt=0.0, raise_amt=0.2)

def frame_confused(t):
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

def oled_display_loop():
    t0 = time.time()
    while True:
        try:
            state = get_face_state()
            t = time.time() - t0
            FRAME_FUNCS.get(state, frame_idle)(t)
        except OSError as e:
            print(f"⚠️ OLED I2C error (non-fatal): {e}")
            time.sleep(0.1)
        except Exception as e:
            print(f"⚠️ Unexpected OLED error (non-fatal): {e}")
            time.sleep(0.1)
        time.sleep(0.03)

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
        set_face_state("confused")
        speak_text(REPROMPT_TEXT)
        set_face_state("listening")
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
    set_face_state("happy")
    start_bg_music()
    play_greeting_and_wait()
    stop_bg_music()

    conversation_history = []
    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        set_face_state("listening")
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            set_face_state("confused")
            speak_text(GIVE_UP_TEXT)
            time.sleep(1.0)
            break

        set_face_state("thinking")
        print(f"[Visitor]: {heard}")
        reply = ask_llm(heard, history=conversation_history)
        print(f"[Tara]: {reply}")

        set_face_state("happy")
        speak_text(reply)
        turns += 1

        if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
            print("[mic] Goodbye phrase detected - ending conversation.")
            break

    print("[conversation] Ended - resuming follow behavior.")

# ================================================================
# ACTIVE FOLLOW SESSION (runs after PIR wake)
# ================================================================
def run_active_follow_session(model, picam2):
    print("\n🚶 Motion detected -> starting active follow session")
    set_face_state("idle")
    last_person_seen = time.time()
    last_pir_motion = time.time()
    person_ever_confirmed = False

    while True:
        if is_edge_detected():
            stop_motors()
            set_face_state("confused")
            print("⚠️ EDGE DETECTED - halting immediately")
            time.sleep(0.1)
            continue

        if GPIO.input(PIR_PIN):
            last_pir_motion = time.time()

        frame = picam2.capture_array()
        found, center_x, area, box = detect_largest_person(model, frame)

        if found:
            last_person_seen = time.time()

            if not person_ever_confirmed:
                # Camera has just verified a real person -> OLED + mic fire together
                person_ever_confirmed = True
                run_conversation()   # blocks; robot stays stopped throughout
                # After conversation, fall through and resume following below
                last_person_seen = time.time()
                last_pir_motion = time.time()
                continue

            set_face_state("happy")
            left_speed, right_speed, status = compute_follow_speeds(center_x, area)
            set_both_motors(left_speed, right_speed)
            print(f"{status:<16} | center_x={center_x:<4} area={int(area):<6} "
                  f"L={left_speed:.1f} R={right_speed:.1f}")
        else:
            stop_motors()
            set_face_state("thinking")
            print("NO_PERSON_IN_FRAME | holding position")

        no_person_elapsed = time.time() - last_person_seen
        no_pir_elapsed = time.time() - last_pir_motion

        if no_person_elapsed > NO_PERSON_IN_CAMERA_TIMEOUT and no_pir_elapsed > NO_MOTION_TIMEOUT:
            print("💤 No person and no motion for a while -> returning to idle")
            stop_motors()
            set_face_state("idle")
            return

        time.sleep(0.01)

# ================================================================
# MAIN
# ================================================================
def main():
    print("\n" + "="*60)
    print("TARA - PIR-GATED YOLO FOLLOW + VOICE CONVERSATION + OLED FACE")
    print("="*60)

    pygame.mixer.init()
    init_bg_music()

    print(f"PIR warming up ({PIR_WARMUP_SECONDS}s)... keep area still.")
    time.sleep(PIR_WARMUP_SECONDS)
    print("✓ PIR ready.\n")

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

    oled_thread = threading.Thread(target=oled_display_loop, daemon=True)
    oled_thread.start()
    print("✓ OLED display thread started")

    print("\nEntering idle/watch mode. Waiting for PIR motion...\n")
    set_face_state("idle")

    try:
        while True:
            if is_edge_detected():
                stop_motors()
                set_face_state("confused")
                time.sleep(0.1)
                continue

            if GPIO.input(PIR_PIN):
                run_active_follow_session(model, picam2)
                set_face_state("idle")
                print("\n💤 Back to idle. Watching PIR for next motion event...")
            else:
                time.sleep(0.2)

    except KeyboardInterrupt:
        print("\n\n⚠ Program interrupted by user")
    finally:
        cleanup()
        picam2.stop()
        pygame.quit()
        print("\n✓ Program ended successfully")

if __name__ == "__main__":
    main()