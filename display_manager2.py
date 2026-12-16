"""
display_manager.py
------------------------------------------------------------------
Single owner of the ILI9341 SPI display (2.2"/2.4", 240x320).

Merges the three screens you built separately:
    - idle_screen.py      -> animated "idle" gif/loop  (here: simple idle card)
    - Greeting_screen.py  -> word-by-word greeting reveal
    - chat_ui.py          -> chat bubble history + live input box

Exposes a small state machine so assistant_main.py never touches PIL /
SPI directly - it just calls these functions on state changes:

    init_display()
    start_display_thread()

    go_idle()
    start_greeting(text)          # plays word-by-word, call once greeting starts
    set_live_input(text)          # "Listening...", "Thinking...", partial STT, etc.
    add_chat_message(sender, text)  # sender = "user" | "bot"
    go_chat()                     # switch to chat-bubble view

Only ONE thread ever touches `disp` (the render thread started by
start_display_thread()); every other thread only mutates the small
pieces of shared state below, guarded by `lock`.

IDLE SCREEN NOTE:
While in MODE_IDLE, the render loop now alternates automatically:
    5s -> idle card ("TARA")
    5s -> QR code card ("Scan to connect")
repeating on a 10s cycle for as long as the robot stays idle. This is
purely time-based inside the render loop, so nothing else needs to call
or manage it - go_idle() is still the only thing you call.
"""

import os
import math
import threading
import time

import board
import digitalio
from PIL import Image, ImageDraw, ImageFont
from adafruit_rgb_display import ili9341

# ---------------------------------------------------------------------------
# Display setup (same wiring as your Greeting_screen.py / chat_ui.py)
# ---------------------------------------------------------------------------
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

WIDTH = disp.width    # 240
HEIGHT = disp.height  # 320

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_PATH_REGULAR = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"

font_greeting = ImageFont.truetype(FONT_PATH, 20)
font_chat = ImageFont.truetype(FONT_PATH_REGULAR, 16)
font_chat_small = ImageFont.truetype(FONT_PATH_REGULAR, 13)
font_idle = ImageFont.truetype(FONT_PATH, 22)
font_qr_title = ImageFont.truetype(FONT_PATH, 18)
font_qr_caption = ImageFont.truetype(FONT_PATH_REGULAR, 13)

# ---------------------------------------------------------------------------
# Speech timing (used to pace word-by-word reveal so it roughly matches TTS)
# ---------------------------------------------------------------------------
WORDS_PER_MINUTE = 165
SECONDS_PER_WORD = 60 / WORDS_PER_MINUTE  # ~0.364 sec/word

# ---------------------------------------------------------------------------
# Idle <-> QR timing
# ---------------------------------------------------------------------------
IDLE_CARD_SECONDS = 5.0
IDLE_QR_SECONDS = 5.0
IDLE_CYCLE_SECONDS = IDLE_CARD_SECONDS + IDLE_QR_SECONDS

# Palette (matches the teal/navy used across greeting + idle screens)
COLOR_BG_NAVY = (14, 16, 26)
COLOR_TEAL = (0, 220, 255)
COLOR_TEAL_DIM = (0, 120, 145)
COLOR_WHITE = (235, 240, 245)

QR_IMAGE_PATH = os.path.join(BASE_DIR, "tara-bot-qr.png")

# ---------------------------------------------------------------------------
# Shared state
# ---------------------------------------------------------------------------
lock = threading.Lock()

MODE_IDLE = "idle"
MODE_GREETING = "greeting"
MODE_CHAT = "chat"

_mode = MODE_IDLE
_idle_entered_at = time.time()   # reset whenever we (re)enter idle, so the
                                  # gif/QR cycle always restarts from the gif
_greeting_text_so_far = ""
_greeting_full_text = ""
_live_input_text = ""          # shown in the chat bottom textbox
_chat_messages = []            # list of {"sender": "user"/"bot", "text": ...}

_reveal_thread = None
_reveal_stop = threading.Event()

# QR artwork is loaded once and cached (never mutate the cached copy).
_qr_source_image = None


def _get_qr_image():
    global _qr_source_image
    if _qr_source_image is None:
        if os.path.exists(QR_IMAGE_PATH):
            _qr_source_image = Image.open(QR_IMAGE_PATH).convert("RGB")
        else:
            print(f"[display] QR image not found at {QR_IMAGE_PATH}")
    return _qr_source_image


# ---------------------------------------------------------------------------
# Text wrapping helper (shared by greeting + chat screens)
# ---------------------------------------------------------------------------
def _wrap_text(draw, text, font, max_width):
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


def _draw_centered_text(draw, text, font, y, fill):
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    draw.text(((WIDTH - tw) // 2, y), text, font=font, fill=fill)


# ---------------------------------------------------------------------------
# Screen renderers - each returns a finished PIL Image, drawn from
# whatever is currently in the shared state (caller pushes it to disp)
# ---------------------------------------------------------------------------
def _render_idle():
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
    draw = ImageDraw.Draw(canvas)
    text = "TARA"
    bbox = draw.textbbox((0, 0), text, font=font_idle)
    tw = bbox[2] - bbox[0]
    draw.text(((WIDTH - tw) // 2, HEIGHT // 2 - 10), text, font=font_idle, fill=(0, 160, 200))
    return canvas


def _render_idle_qr(elapsed_in_qr):
    """QR card shown for IDLE_QR_SECONDS out of every idle cycle.
    `elapsed_in_qr` (0..IDLE_QR_SECONDS) drives a subtle scan-line
    animation so it doesn't feel like a static screenshot."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), COLOR_BG_NAVY)
    draw = ImageDraw.Draw(canvas)

    # -- Header --------------------------------------------------------
    _draw_centered_text(draw, "STAY CONNECTED", font_qr_title, 22, COLOR_TEAL)
    draw.line(
        [(WIDTH // 2 - 40, 50), (WIDTH // 2 + 40, 50)],
        fill=COLOR_TEAL_DIM, width=2,
    )

    # -- QR artwork, framed ---------------------------------------------
    qr_size = 168
    qr_img = _get_qr_image()
    frame_x0 = (WIDTH - qr_size) // 2 - 12
    frame_y0 = 66
    frame_x1 = frame_x0 + qr_size + 24
    frame_y1 = frame_y0 + qr_size + 24

    # Soft glow: a couple of expanding, fading rounded rects behind the frame
    for i, alpha_color in enumerate([(20, 30, 45), (16, 24, 38)]):
        pad = 6 + i * 6
        draw.rounded_rectangle(
            [frame_x0 - pad, frame_y0 - pad, frame_x1 + pad, frame_y1 + pad],
            radius=16 + pad, fill=alpha_color,
        )

    # White card behind the QR so it stays scannable regardless of theme
    draw.rounded_rectangle([frame_x0, frame_y0, frame_x1, frame_y1], radius=14, fill=COLOR_WHITE)

    if qr_img is not None:
        resized = qr_img.resize((qr_size, qr_size), Image.NEAREST)
        canvas.paste(resized, (frame_x0 + 12, frame_y0 + 12))
    else:
        _draw_centered_text(draw, "QR unavailable", font_qr_caption, frame_y0 + qr_size // 2, (120, 30, 30))

    # Corner brackets (classic "scan me" viewfinder look), teal accent
    bracket_len = 18
    bracket_w = 3
    corners = [
        (frame_x0 - 4, frame_y0 - 4, 1, 1),   # top-left
        (frame_x1 + 4, frame_y0 - 4, -1, 1),  # top-right
        (frame_x0 - 4, frame_y1 + 4, 1, -1),  # bottom-left
        (frame_x1 + 4, frame_y1 + 4, -1, -1), # bottom-right
    ]
    for cx, cy, dx, dy in corners:
        draw.line([(cx, cy), (cx + dx * bracket_len, cy)], fill=COLOR_TEAL, width=bracket_w)
        draw.line([(cx, cy), (cx, cy + dy * bracket_len)], fill=COLOR_TEAL, width=bracket_w)

    # Animated horizontal scan line sweeping down across the QR card
    sweep_progress = (elapsed_in_qr % IDLE_QR_SECONDS) / IDLE_QR_SECONDS
    scan_y = frame_y0 + 10 + int(sweep_progress * (qr_size + 4))
    # brightness pulses in/out at the top/bottom of the sweep for a softer look
    pulse = 0.5 + 0.5 * math.sin(sweep_progress * math.pi)
    scan_color = tuple(int(c * pulse + 255 * (1 - pulse) * 0.15) for c in COLOR_TEAL)
    draw.line(
        [(frame_x0 + 8, scan_y), (frame_x1 - 8, scan_y)],
        fill=scan_color, width=2,
    )

    # -- Caption ---------------------------------------------------------
    _draw_centered_text(draw, "Scan to chat with TARA online", font_qr_caption, frame_y1 + 20, COLOR_TEAL_DIM)
    _draw_centered_text(draw, "TCS Peepul Park", font_qr_caption, frame_y1 + 38, (90, 100, 115))

    return canvas


def _render_greeting(text_so_far):
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (20, 20, 30))
    draw = ImageDraw.Draw(canvas)

    max_width = WIDTH - 30
    lines = _wrap_text(draw, text_so_far, font_greeting, max_width)

    line_height = 26
    total_text_height = len(lines) * line_height
    y = (HEIGHT - total_text_height) // 2

    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font_greeting)
        line_width = bbox[2] - bbox[0]
        x = (WIDTH - line_width) // 2
        draw.text((x, y), line, font=font_greeting, fill=(0, 220, 255))
        y += line_height

    return canvas


def _render_chat(messages, live_text):
    canvas = Image.new("RGB", (WIDTH, HEIGHT), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)

    # Header
    draw.rectangle([0, 0, WIDTH, 28], fill=(30, 30, 40))
    draw.text((10, 6), "TARA ROBOT", font=font_chat, fill=(255, 255, 255))

    # Bottom input box
    input_box_height = 34
    input_box_top = HEIGHT - input_box_height
    draw.rectangle([0, input_box_top, WIDTH, HEIGHT], fill=(255, 255, 255))
    draw.line([0, input_box_top, WIDTH, input_box_top], fill=(200, 200, 200), width=1)

    draw.ellipse([8, input_box_top + 12, 18, input_box_top + 22], fill=(255, 60, 60))
    display_text = live_text if live_text else "Listening..."
    text_color = (20, 20, 20) if live_text else (150, 150, 150)
    draw.text((26, input_box_top + 9), display_text, font=font_chat_small, fill=text_color)

    # Chat bubbles (most recent at bottom)
    bubble_max_width = int(WIDTH * 0.7)
    y = input_box_top - 8
    recent = messages[-6:]
    rendered = []
    for msg in reversed(recent):
        lines = _wrap_text(draw, msg["text"], font_chat_small, bubble_max_width - 16)
        line_height = 16
        bubble_height = (len(lines) * line_height) + 14
        rendered.append((msg, lines, bubble_height))

    for msg, lines, bubble_height in rendered:
        y -= bubble_height
        if y < 30:
            break
        if msg["sender"] == "user":
            bubble_color = (0, 122, 255)
            bubble_text_color = (255, 255, 255)
            x_right = WIDTH - 8
            x_left = x_right - bubble_max_width
        else:
            bubble_color = (220, 220, 225)
            bubble_text_color = (20, 20, 20)
            x_left = 8
            x_right = x_left + bubble_max_width

        draw.rounded_rectangle([x_left, y, x_right, y + bubble_height], radius=10, fill=bubble_color)

        line_y = y + 7
        for line in lines:
            draw.text((x_left + 8, line_y), line, font=font_chat_small, fill=bubble_text_color)
            line_y += 16
        y -= 6

    return canvas


# ---------------------------------------------------------------------------
# Public API - called from assistant_main.py
# ---------------------------------------------------------------------------
def init_display():
    """Clears the panel. Call once at startup."""
    disp.image(Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0)))


def go_idle():
    """Stop any word-reveal in progress and switch to the idle card.
    Also resets the idle timer so the gif<->QR cycle always restarts
    from the gif side whenever we re-enter idle (rather than possibly
    resuming mid-QR from a previous idle period)."""
    global _mode, _idle_entered_at
    _reveal_stop.set()
    with lock:
        _mode = MODE_IDLE
        _idle_entered_at = time.time()


def go_chat():
    """Switch to the chat-bubble view (keeps existing message history)."""
    global _mode
    with lock:
        _mode = MODE_CHAT


def set_live_input(text):
    """Update the text shown in the bottom input box, e.g. 'Listening...',
    'Thinking...', or a partial/final transcript."""
    global _live_input_text
    with lock:
        _live_input_text = text


def add_chat_message(sender, text):
    """sender = 'user' or 'bot'. Appends a finished bubble and clears the
    live input box."""
    global _live_input_text
    with lock:
        _chat_messages.append({"sender": sender, "text": text})
        _live_input_text = ""


def clear_chat_history():
    with lock:
        _chat_messages.clear()


def start_greeting(text, blocking=False):
    """Reveals `text` word-by-word (paced at WORDS_PER_MINUTE) on the
    greeting screen. Runs in its own thread so it can play alongside
    audio playback in assistant_main.py. Call go_idle() or go_chat() to
    interrupt it early (e.g. visitor walks away).

    If blocking=True, waits for the reveal to finish before returning
    (useful if you want text timing to fully drive the pacing instead of
    audio length).
    """
    global _mode, _greeting_text_so_far, _greeting_full_text, _reveal_thread

    _reveal_stop.clear()
    with lock:
        _mode = MODE_GREETING
        _greeting_full_text = text
        _greeting_text_so_far = ""

    def _run():
        words = text.split(" ")
        so_far = ""
        for word in words:
            if _reveal_stop.is_set():
                return
            so_far += (word + " ")
            with lock:
                global _greeting_text_so_far
                _greeting_text_so_far = so_far.strip()
            time.sleep(SECONDS_PER_WORD)

    _reveal_thread = threading.Thread(target=_run, daemon=True)
    _reveal_thread.start()
    if blocking:
        _reveal_thread.join()


def reveal_bot_reply(text, blocking=False):
    """Same word-by-word reveal, but for a bot reply inside the chat view.
    Adds the message once as an empty bubble is unnecessary here - instead
    we build the bubble up progressively by re-adding it with growing text
    on each tick, which is simplest given the chat renderer just reads the
    last item in _chat_messages."""
    global _reveal_thread

    _reveal_stop.clear()
    with lock:
        _chat_messages.append({"sender": "bot", "text": ""})
        idx = len(_chat_messages) - 1
        global _live_input_text
        _live_input_text = ""

    def _run():
        words = text.split(" ")
        so_far = ""
        for word in words:
            if _reveal_stop.is_set():
                return
            so_far += (word + " ")
            with lock:
                _chat_messages[idx]["text"] = so_far.strip()
            time.sleep(SECONDS_PER_WORD)

    _reveal_thread = threading.Thread(target=_run, daemon=True)
    _reveal_thread.start()
    if blocking:
        _reveal_thread.join()


def start_display_thread(fps=20):
    """Starts the single render loop. Call once at startup, after
    init_display()."""
    def _loop():
        period = 1.0 / fps
        while True:
            with lock:
                mode = _mode
                greeting_text = _greeting_text_so_far
                messages = list(_chat_messages)
                live_text = _live_input_text
                idle_entered_at = _idle_entered_at

            if mode == MODE_IDLE:
                idle_elapsed = (time.time() - idle_entered_at) % IDLE_CYCLE_SECONDS
                if idle_elapsed < IDLE_CARD_SECONDS:
                    frame = _render_idle()
                else:
                    frame = _render_idle_qr(idle_elapsed - IDLE_CARD_SECONDS)
            elif mode == MODE_GREETING:
                frame = _render_greeting(greeting_text)
            else:
                frame = _render_chat(messages, live_text)

            disp.image(frame)
            time.sleep(period)

    t = threading.Thread(target=_loop, daemon=True)
    t.start()
    return t