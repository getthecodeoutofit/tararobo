# Greeting_screen.py
# --------------------------

import digitalio
import board
import threading
import time
from PIL import Image, ImageDraw, ImageFont
from adafruit_rgb_display import ili9341

# ---------- Display setup ----------
cs_pin = digitalio.DigitalInOut(board.CE0)
dc_pin = digitalio.DigitalInOut(board.D22)
reset_pin = digitalio.DigitalInOut(board.D27)

spi = board.SPI()

disp = ili9341.ILI9341(
    spi,
    rotation=0,           
    cs=cs_pin,
    dc=dc_pin,
    rst=reset_pin,
    baudrate=24000000,
)

width = disp.width    # 240
height = disp.height  # 320

font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
font = ImageFont.truetype(font_path, 20)

# ---------- Speech timing ----------
WORDS_PER_MINUTE = 165
SECONDS_PER_WORD = 60 / WORDS_PER_MINUTE  # ~0.364 sec/word

GREETING_TEXT = (
    "Hi....,I am Tara. Welcome to TCS.... "
    "We have a lot of exciting things happening here.. "
    "I am here to make your visit seamless.... "
    "How can I help you"
)

# ---------- Shared state ----------
lock = threading.Lock()
current_display_text = ""
screen_active = False   # True when greeting should be showing


def wrap_text(draw, text, font, max_width):
    words = text.split()
    lines = []
    current_line = ""
    for word in words:
        test_line = (current_line + " " + word).strip()
        bbox = draw.textbbox((0, 0), test_line, font=font)
        line_width = bbox[2] - bbox[0]
        if line_width <= max_width:
            current_line = test_line
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    if current_line:
        lines.append(current_line)
    return lines


def draw_greeting_screen(text):
    canvas = Image.new("RGB", (width, height), (20, 20, 30))
    draw = ImageDraw.Draw(canvas)

    max_width = width - 30
    lines = wrap_text(draw, text, font, max_width)

    line_height = 26
    total_text_height = len(lines) * line_height
    y = (height - total_text_height) // 2

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_width = bbox[2] - bbox[0]
        x = (width - line_width) // 2
        draw.text((x, y), line, font=font, fill=(0, 220, 255))
        y += line_height

    disp.image(canvas)


def draw_idle_screen():
    canvas = Image.new("RGB", (width, height), (0, 0, 0))
    disp.image(canvas)


# =========================================================
#  >>> MAIN FUNCTION: call this when ultrasonic sensor
#  detects a person AND the API team's TTS starts speaking
#  the greeting <
# =========================================================
def play_greeting():
    global current_display_text, screen_active

    with lock:
        screen_active = True

    words = GREETING_TEXT.split(" ")
    displayed_so_far = ""

    for word in words:
        with lock:
            if not screen_active:
                break  # person walked away mid-greeting, stop early
            displayed_so_far += (word + " ")
            current_display_text = displayed_so_far.strip()

        draw_greeting_screen(current_display_text)
        time.sleep(SECONDS_PER_WORD)

    # Keep final full greeting on screen for a moment after speech ends
    time.sleep(1.5)
# =========================================================


# =========================================================
#  >>> Call this when ultrasonic sensor no longer detects
#  anyone nearby (person walked away) <
# =========================================================
def stop_greeting_and_go_idle():
    global screen_active
    with lock:
        screen_active = False
    draw_idle_screen()
# =========================================================


# =========================================================
#  DUMMY ULTRASONIC SENSOR SIMULATION
#  Replace this block with real ultrasonic sensor code later
# =========================================================
def dummy_ultrasonic_simulation():
    while True:
        print("Simulating: person detected")
        play_greeting()

        print("Simulating: person left, going idle")
        stop_greeting_and_go_idle()

        time.sleep(5)  # idle pause before next simulated detection
# =========================================================


if __name__ == "__main__":
    draw_idle_screen()

    # Replace this with your real ultrasonic sensor loop
    dummy_ultrasonic_simulation()
