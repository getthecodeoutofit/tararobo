"""
display.py
------------------------------------------------------------------
Single ILI9341 display driver for the Tara kiosk. Combines what used
to be three separate scripts (idle_screen.py, Greeting_screen.py,
chat_ui.py) into one module that assistant_main.py can drive.

Screens:
    IDLE     -> looping GIF (hi.gif)
    GREETING -> greeting sentence appears word-by-word, synced to speech
    CHAT     -> chat bubble UI (user + bot messages), bottom status bar
                shows "Listening...", "Thinking...", or "Speaking..."

Usage from assistant_main.py:
    from display import display_manager

    display_manager.start()                # starts the render thread
    display_manager.show_idle()
    display_manager.show_greeting(text)     # blocks until fully drawn,
                                             # paced to match TTS timing
    display_manager.show_chat()
    display_manager.add_message("user", "What time is it?")
    display_manager.add_message("bot", "It's 3:45 PM.")
    display_manager.set_status("listening")  # "listening"|"thinking"|"speaking"|""
"""

from pathlib import Path
import fcntl
import threading
import time

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageSequence
from tara_lcd import disp, WIDTH, HEIGHT

FONT_DIR = "/usr/share/fonts/truetype/dejavu/"
font_greeting = ImageFont.truetype(FONT_DIR + "DejaVuSans-Bold.ttf", 20)
font_chat = ImageFont.truetype(FONT_DIR + "DejaVuSans.ttf", 16)
font_chat_small = ImageFont.truetype(FONT_DIR + "DejaVuSans.ttf", 13)

GIF_PATH = Path(__file__).with_name("hi.gif")
CAPTION_HEIGHT = 94

WORDS_PER_MINUTE = 165
SECONDS_PER_WORD = 60 / WORDS_PER_MINUTE  # ~0.364 sec/word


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


class DisplayManager:
    """Owns all screen state and the render thread. Every public method is
    safe to call from any thread (sensor thread, interaction worker, etc)."""

    SCREEN_IDLE = "idle"
    SCREEN_GREETING = "greeting"
    SCREEN_CHAT = "chat"
    SCREEN_OFF = "off"  

    def __init__(self):
        self.lock = threading.Lock()
        self.screen = self.SCREEN_IDLE

        self.caption_height = 0
        self._idle_frames = self._iter_idle_frames()
        self._last_idle = None

        # greeting screen state
        self._greeting_text = ""

        # chat screen state
        self.chat_messages = []     # [{"sender": "user"/"bot", "text": str}]
        self.live_input_text = ""   # partial/live caption, "" when idle
        self.status_text = ""       # "Listening...", "Thinking...", "Speaking..."

        self._render_thread = None
        self._running = False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def start(self, *, foreground=False):
        if self._render_thread is not None:
            return
        self._running = True
        if foreground:
            self._render_loop()
            return
        self._render_thread = threading.Thread(target=self._render_loop, daemon=True)
        self._render_thread.start()

    def stop(self):
        self._running = False

    # ------------------------------------------------------------------
    # Screen switching
    # ------------------------------------------------------------------
    def show_idle(self):
        with self.lock:
            self.screen = self.SCREEN_IDLE

    def show_chat(self):
        with self.lock:
            self.screen = self.SCREEN_CHAT
    def turn_off(self):          # <-- ADD THIS METHOD
        """Blanks the panel completely (used for sleep/idle-lock mode)."""
        with self.lock:
            self.screen = self.SCREEN_OFF

    def turn_on(self):           # <-- ADD THIS METHOD
        """Wakes the panel back up to the idle screen."""
        with self.lock:
            self.screen = self.SCREEN_IDLE

    # ------------------------------------------------------------------
    # Chat screen updates
    # ------------------------------------------------------------------
    def add_message(self, sender, text):
        with self.lock:
            self.chat_messages.append({"sender": sender, "text": text})

    def clear_messages(self):
        with self.lock:
            self.chat_messages = []

    def update_live_input(self, partial_text):
        with self.lock:
            self.live_input_text = partial_text

    def set_status(self, status):
        """status: 'listening' | 'thinking' | 'speaking' | '' """
        label_map = {
            "listening": "Listening...",
            "thinking": "Thinking...",
            "speaking": "Speaking...",
            "": "",
        }
        with self.lock:
            self.status_text = label_map.get(status, status)

    # ------------------------------------------------------------------
    # Greeting screen (word-by-word, synced to speech)
    # ------------------------------------------------------------------
    def show_greeting(self, text, seconds_per_word=SECONDS_PER_WORD,
                       hold_after=1.5, is_active=None):
        """Blocking call: switches to the greeting screen and reveals
        `text` one word at a time, paced to match TTS. Call this from a
        thread that runs alongside (or just before) speak_live(text) so
        the reveal roughly tracks the spoken audio.

        is_active: optional callable() -> bool; if it returns False the
        reveal stops early (e.g. person walked away mid-greeting).
        """
        with self.lock:
            self.screen = self.SCREEN_GREETING
            self._greeting_text = ""

        words = text.split(" ")
        so_far = ""
        for word in words:
            if is_active is not None and not is_active():
                break
            so_far += (word + " ")
            with self.lock:
                self._greeting_text = so_far.strip()
            time.sleep(seconds_per_word)

        time.sleep(hold_after)

    # ------------------------------------------------------------------
    # Frame builders
    # ------------------------------------------------------------------
    def _decode_idle_frames(self):
        area = HEIGHT - self.caption_height
        with Image.open(GIF_PATH) as gif:
            background = (0, 150, 250)  # hi.gif blue, independent of transparency palette
            for frame in ImageSequence.Iterator(gif):
                # Transparent palette entries change RGB values between frames.
                rgba = frame.convert("RGBA")
                rgba.thumbnail((WIDTH, area))
                robot = Image.new("RGB", rgba.size, background)
                robot.paste(rgba, mask=rgba.getchannel("A"))
                yield robot, background, frame.info.get("duration", 30) / 1000

    def _iter_idle_frames(self):
        cache = []
        for item in self._decode_idle_frames():
            cache.append(item)
            yield item
        while True:
            yield from cache

    def _draw_idle(self):
        robot, background, duration = next(self._idle_frames)
        top = HEIGHT - self.caption_height
        frame = Image.new("RGB", (WIDTH, HEIGHT), background)
        frame.paste(robot, ((WIDTH - robot.width) // 2, (top - robot.height) // 2))
        if self.caption_height:
            with self.lock:
                status, caption = self.status_text, self.live_input_text
            draw = ImageDraw.Draw(frame)
            draw.rectangle((0, top, WIDTH, HEIGHT), fill="#101925")
            draw.line((0, top, WIDTH, top), fill="#326276")
            draw.text((10, top + 6), status or "TARA", font=font_chat_small, fill="#70e5dc")
            lines = _wrap_text(draw, caption, font_chat, WIDTH - 20)
            for row, line in enumerate(lines[-3:]):
                draw.text((10, top + 26 + row * 20), line, font=font_chat, fill="white")
        # Update only the changed rectangle, without clearing the panel.
        if self._last_idle is None:
            disp.image(frame, rotation=0)
        else:
            box = ImageChops.difference(frame, self._last_idle).getbbox()
            if box:
                disp.image(frame.crop(box), rotation=0, x=box[0], y=box[1])
        self._last_idle = frame
        return duration

    def _draw_off(self):
            blank = Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0))
            disp.image(blank)

    def _draw_greeting(self, text):
        canvas = Image.new("RGB", (WIDTH, HEIGHT), (20, 20, 30))
        draw = ImageDraw.Draw(canvas)

        max_width = WIDTH - 30
        lines = _wrap_text(draw, text, font_greeting, max_width)

        line_height = 26
        total_text_height = len(lines) * line_height
        y = (HEIGHT - total_text_height) // 2

        for line in lines:
            bbox = draw.textbbox((0, 0), line, font=font_greeting)
            line_width = bbox[2] - bbox[0]
            x = (WIDTH - line_width) // 2
            draw.text((x, y), line, font=font_greeting, fill=(0, 220, 255))
            y += line_height

        disp.image(canvas)

    def _draw_chat(self):
        canvas = Image.new("RGB", (WIDTH, HEIGHT), (245, 245, 245))
        draw = ImageDraw.Draw(canvas)

        # Header
        draw.rectangle([0, 0, WIDTH, 28], fill=(30, 30, 40))
        draw.text((10, 6), "TARA ROBOT", font=font_chat, fill=(255, 255, 255))

        # Bottom status/input bar
        input_box_height = 34
        input_box_top = HEIGHT - input_box_height
        draw.rectangle([0, input_box_top, WIDTH, HEIGHT], fill=(255, 255, 255))
        draw.line([0, input_box_top, WIDTH, input_box_top], fill=(200, 200, 200), width=1)

        with self.lock:
            live_text = self.live_input_text
            status = self.status_text
            messages = list(self.chat_messages[-6:])

        dot_color = (255, 60, 60) if (live_text or status == "Listening...") else (180, 180, 180)
        draw.ellipse([8, input_box_top + 12, 18, input_box_top + 22], fill=dot_color)

        display_text = live_text if live_text else (status if status else "")
        text_color = (20, 20, 20) if (live_text or status) else (150, 150, 150)
        draw.text((26, input_box_top + 9), display_text, font=font_chat_small, fill=text_color)

        # Chat bubbles
        bubble_max_width = int(WIDTH * 0.7)
        y = input_box_top - 8
        rendered_bubbles = []

        for msg in reversed(messages):
            lines = _wrap_text(draw, msg["text"], font_chat_small, bubble_max_width - 16)
            line_height = 16
            bubble_height = (len(lines) * line_height) + 14
            rendered_bubbles.append((msg, lines, bubble_height))

        for msg, lines, bubble_height in rendered_bubbles:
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

            draw.rounded_rectangle(
                [x_left, y, x_right, y + bubble_height],
                radius=10,
                fill=bubble_color,
            )

            line_y = y + 7
            for line in lines:
                draw.text((x_left + 8, line_y), line, font=font_chat_small, fill=bubble_text_color)
                line_y += 16

            y -= 6

        disp.image(canvas)

    # ------------------------------------------------------------------
    # Render loop
    # ------------------------------------------------------------------
    def _render_loop(self):
        while self._running:
            with self.lock:
                screen = self.screen
                greeting_text = self._greeting_text

            if screen != self.SCREEN_IDLE:
                self._last_idle = None
            if screen == self.SCREEN_IDLE:
                started = time.monotonic()
                duration = self._draw_idle()
                # Budget 50 ms per frame, including the SPI transfer.
                time.sleep(max(0, started + max(duration, 0.050) - time.monotonic()))
            elif screen == self.SCREEN_GREETING:
                self._draw_greeting(greeting_text)
                time.sleep(0.1)
            elif screen == self.SCREEN_OFF:        # <-- ADD THIS BRANCH
                self._draw_off()
                time.sleep(0.3)
            else:  # SCREEN_CHAT
                self._draw_chat()
                time.sleep(0.15)




# Single shared instance used by assistant_main.py
display_manager = DisplayManager()
