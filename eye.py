"""
Ultrasonic-Triggered Robot Eye Expressions
--------------------------------------------
Hardware:
    - HC-SR04 ultrasonic distance sensor
    - 1.3" OLED (SH1106, I2C) display
    - Raspberry Pi 5

Behavior:
    - IDLE:      no one nearby -> neutral/idle eyes
    - Person approaches within TRIGGER_DISTANCE -> switches to HAPPY (greeting)
    - Person stays close and "asks a question" (simulated via keyboard input
      in this hardcoded version, since we have no mic) -> switches to THINKING
    - After "answering" -> switches back to HAPPY
    - If the "question" is marked irrelevant -> switches to CONFUSED
    - Person moves away beyond distance -> switches back to IDLE

Since only the ultrasonic sensor + Pi + display are available (no mic/button),
this version uses the TERMINAL as a stand-in for "the user asking a question" -
type a question when prompted and press Enter. You can later swap this input()
call for a real mic/voice-recognition module without touching the eye code.

Setup (run once):
    source ~/oled-env/bin/activate
    pip install luma.oled pillow gpiozero lgpio

Run:
    python3 sensor_eye_expressions.py
"""

import time
import random
import math
import threading
from gpiozero import DistanceSensor
from luma.core.interface.serial import i2c
from luma.core.render import canvas
from luma.oled.device import sh1106

# ---- Ultrasonic sensor setup ----
TRIG_PIN = 23   # GPIO23 = physical pin 16
ECHO_PIN = 24   # GPIO24 = physical pin 18
TRIGGER_DISTANCE = 0.6   # meters (~60 cm) - person is "close enough"
LEAVE_DISTANCE = 0.8     # meters - slightly further, avoids flicker at the edge

sensor = DistanceSensor(echo=ECHO_PIN, trigger=TRIG_PIN, max_distance=2.0)

# ---- Display setup ----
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


# ---------------------------------------------------------------------
# Core drawing primitives
# ---------------------------------------------------------------------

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


# ---------------------------------------------------------------------
# Expression frame renderers - each draws ONE frame (called repeatedly
# in a loop by the state machine below, so they can be interrupted
# instantly when the state changes)
# ---------------------------------------------------------------------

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
    """Happy greeting - upward arcs with a little bounce."""
    bounce = int(2 * math.sin(t * 4))
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y + bounce, shape="arc_happy")
        draw_single_eye(draw, RIGHT_CX, CENTER_Y + bounce, shape="arc_happy")


def frame_thinking(t):
    """Thinking - full-size eyes, gaze rolls upward/sideways, quizzical brow."""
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
    "thinking": frame_thinking,
    "confused": frame_confused,
}


# ---------------------------------------------------------------------
# Shared state - modified by the sensor thread + input thread,
# read continuously by the display loop
# ---------------------------------------------------------------------

state_lock = threading.Lock()
current_state = "idle"          # idle | happy | thinking | confused
person_present = False
confused_until = 0.0            # timestamp - stay confused until this time


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state


def get_state():
    with state_lock:
        return current_state


# ---------------------------------------------------------------------
# Ultrasonic sensing thread: switches idle <-> happy based on distance
# ---------------------------------------------------------------------

def sensor_loop():
    global person_present
    while True:
        dist = sensor.distance  # meters
        if not person_present and dist < TRIGGER_DISTANCE:
            person_present = True
            # only greet with happy if we're not mid-conversation
            # (i.e. don't override thinking/confused if already talking)
            if get_state() == "idle":
                set_state("happy")

        elif person_present and dist > LEAVE_DISTANCE:
            person_present = False
            # person walked away -> go back to idle regardless of state
            set_state("idle")

        time.sleep(0.2)


# ---------------------------------------------------------------------
# "Question" input thread - stand-in for a mic/voice module.
# Since we only have the ultrasonic sensor + Pi + display, we simulate
# the "user asking a question" via typed terminal input:
#   - type a normal question + Enter  -> thinking, then happy (answered)
#   - type nothing / gibberish / start with '?' -> confused
#   - type 'bye' -> back to idle manually (optional)
# ---------------------------------------------------------------------

# Very small hardcoded "relevance" check since there's no real NLU/mic here.
# Anything that contains at least one of these keywords is treated as a
# "relevant" question worth thinking+answering; anything else is "confused".
KNOWN_TOPICS = ["time", "weather", "name", "help", "hello", "hi", "who", "what", "how", "why"]


def is_relevant(text):
    text = text.lower().strip()
    if len(text) == 0:
        return False
    return any(word in text for word in KNOWN_TOPICS)


def input_loop():
    while True:
        # Only accept "questions" while a person is actually detected as present
        if not person_present:
            time.sleep(0.3)
            continue

        try:
            text = input("Type a question for the robot (or press Enter to skip): ")
        except EOFError:
            time.sleep(1)
            continue

        if not person_present:
            # person left while typing - ignore stale input
            continue

        if text.strip() == "":
            continue

        if is_relevant(text):
            set_state("thinking")
            time.sleep(2.5)  # simulate "processing" time before answering
            if person_present:
                set_state("happy")
        else:
            set_state("confused")
            time.sleep(2.5)
            if person_present:
                set_state("happy")


# ---------------------------------------------------------------------
# Main display loop - continuously renders whatever the current state is
# ---------------------------------------------------------------------

def display_loop():
    t0 = time.time()
    while True:
        state = get_state()
        t = time.time() - t0
        frame_func = FRAME_FUNCS.get(state, frame_idle)
        frame_func(t)
        time.sleep(0.03)


if __name__ == "__main__":
    print("Starting sensor-driven eye expressions. Press Ctrl+C to stop.")
    print(f"Trigger distance: {TRIGGER_DISTANCE} m | Leave distance: {LEAVE_DISTANCE} m")

    try:
        sensor_thread = threading.Thread(target=sensor_loop, daemon=True)
        input_thread = threading.Thread(target=input_loop, daemon=True)
        sensor_thread.start()
        input_thread.start()

        display_loop()  # runs on the main thread

    except KeyboardInterrupt:
        print("\nStopped.")
        device.clear()
