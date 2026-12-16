"""
eyes.py
------------------------------------------------------------------
SH1106 OLED "eyes" display for the Tara kiosk. This runs ALONGSIDE the
ILI9341 screen handled by display.py - two separate physical displays,
both driven off the same conversation state in assistant_main.py.

There is no sensor or keyboard-question logic in here anymore (that
used to live in the standalone sensor_eye_expressions.py). This module
only knows how to draw one frame per expression; assistant_main.py
tells it which expression to show by calling eye_manager.set_state(...)
at the same points it already updates its own state machine.

Usage from assistant_main.py:
    from eyes import eye_manager

    eye_manager.start()                 # starts the render thread
    eye_manager.set_state("idle")       # idle | greeting | listening |
                                         # thinking | speaking | confused
"""

import math
import threading
import time

from luma.core.interface.serial import i2c
from luma.core.render import canvas
from luma.oled.device import sh1106

# ---------------------------------------------------------------------
# Display setup
# ---------------------------------------------------------------------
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
# Expression frame renderers - each draws ONE frame; the render loop
# calls the current one repeatedly so switching expressions is instant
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
    """Happy / greeting / speaking - upward arcs with a little bounce."""
    bounce = int(2 * math.sin(t * 4))
    with canvas(device) as draw:
        draw_single_eye(draw, LEFT_CX, CENTER_Y + bounce, shape="arc_happy")
        draw_single_eye(draw, RIGHT_CX, CENTER_Y + bounce, shape="arc_happy")


def frame_listening(t):
    """Actively listening - eyes wide and centered, pulsing outer ring."""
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

# Maps assistant_main.py conversation states -> eye expressions
STATE_TO_EXPRESSION = {
    "idle": "idle",
    "greeting": "happy",
    "listening": "listening",
    "thinking": "thinking",
    "speaking": "happy",
    "confused": "confused",
}


class EyeManager:
    """Owns the OLED render thread. set_state() is safe to call from any
    thread (it's a cheap, lock-protected write)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.expression = "idle"
        self._render_thread = None
        self._running = False

    def start(self):
        if self._render_thread is not None:
            return
        self._running = True
        self._render_thread = threading.Thread(target=self._render_loop, daemon=True)
        self._render_thread.start()

    def stop(self):
        self._running = False

    def set_state(self, assistant_state):
        """Pass one of assistant_main.py's STATE_* values (e.g. 'listening',
        'thinking'). Unknown values fall back to 'idle'."""
        expression = STATE_TO_EXPRESSION.get(assistant_state, "idle")
        with self.lock:
            self.expression = expression

    def set_expression(self, expression):
        """Lower-level setter if you ever want to bypass the state map and
        name an eye expression directly (idle/happy/listening/thinking/confused)."""
        with self.lock:
            self.expression = expression

    def _render_loop(self):
        t0 = time.time()
        while self._running:
            with self.lock:
                expression = self.expression
            t = time.time() - t0
            FRAME_FUNCS.get(expression, frame_idle)(t)
            time.sleep(0.03)


# Single shared instance used by assistant_main.py
eye_manager = EyeManager()
