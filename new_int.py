"""
assistant_main_lcd.py
------------------------------------------------------------------
Merged runtime for the reception kiosk - Raspberry Pi 4.

This is assistant_main.py (mic -> STT -> ask_llm() -> TTS conversation
loop) with:
    * the ultrasonic sensor removed entirely - the ONLY trigger is
      pressing ENTER (no distance sensor code, no fallback branching)
    * the OLED "eyes" display replaced with the ILI9341 LCD screens
      from test_lcd_full_sequence.py: idle GIF loop -> word-by-word
      greeting reveal -> live chat bubble UI, wired to the real
      mic/STT/LLM/TTS pipeline instead of the old demo messages.

Flow: press ENTER -> idle GIF stops -> greeting text reveals + plays
audio -> chat UI comes up -> mic listens for a question -> question is
answered by llm.ask_llm() (RAG over knowledge/) -> answer is spoken +
shown as a bubble -> loop until goodbye phrase / turn cap / listen
retries exhausted -> back to idle GIF, waiting for the next ENTER.

HARDWARE (Pi 4)
----------------
    - ILI9341 SPI LCD: CS -> CE0, DC -> GPIO22, RESET -> GPIO27
    - INMP441 I2S mic (recorded here via `arecord -D plughw:3,0` - adjust
      to match `arecord -l` on your Pi if your card/device numbers differ)
    - Speaker/amp for greeting.wav playback + TTS

Requires:
    sudo apt-get install portaudio19-dev python3-pyaudio flac espeak-ng \
                          libatlas-base-dev
    pip install -r requirements.txt   (must include adafruit-circuitpython-rgb-display,
                                        pillow, pygame, SpeechRecognition, numpy)

Run:
    python3 assistant_main_lcd.py
"""
# from bg_music import init_bg_music, start_bg_music, stop_bg_music
import sys
import os
import time
import threading
import queue
import wave
import numpy as np
import subprocess
import tempfile
import pygame
import speech_recognition as sr

import digitalio
import board
from PIL import Image, ImageDraw, ImageFont, ImageSequence
from adafruit_rgb_display import ili9341

from tts_utils import speak_live
from llm import ask_llm

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# LCD display setup (ILI9341 over SPI) - straight from test_lcd_full_sequence.py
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

width = disp.width    # 240
height = disp.height  # 320

FONT_DIR = "/usr/share/fonts/truetype/dejavu"
font_greeting = ImageFont.truetype(f"{FONT_DIR}/DejaVuSans-Bold.ttf", 20)
font_chat = ImageFont.truetype(f"{FONT_DIR}/DejaVuSans-Bold.ttf", 16)
font_chat_small = ImageFont.truetype(f"{FONT_DIR}/DejaVuSans-Bold.ttf", 13)

GIF_PATH = os.path.join(BASE_DIR, "hi.gif")
GIF_BORDER = 15
GIF_FRAME_DELAY = 0.08

WORDS_PER_MINUTE = 165
SECONDS_PER_WORD = 60 / WORDS_PER_MINUTE

GREETING_TEXT = (
    "Hi....,I am Tara. Welcome to TCS.... "
    "We have a lot of exciting things happening here.. "
    "I am here to make your visit seamless.... "
    "How can I help you"
)

lcd_lock = threading.Lock()
spi_lock = threading.Lock()       # guards every disp.image() call - the ILI9341
                                   # driver is NOT thread-safe for concurrent writes,
                                   # and two threads drawing at once WILL segfault.
_idle_gif_frames = None
idle_active = threading.Event()   # set while the idle GIF loop should keep animating
idle_stopped = threading.Event()  # set once the idle loop has actually exited
idle_stopped.set()                # true at startup (idle loop hasn't started yet)


def safe_disp_image(canvas):
    with spi_lock:
        disp.image(canvas)

chat_messages = []      # [{"sender": "user"/"bot", "text": ...}, ...]
live_input_text = ""    # shown in the input box row (e.g. "Listening...", "Thinking...")


def wrap_text(draw, text, font, max_width):
    words = text.split()
    lines, current_line = [], ""
    for word in words:
        test_line = (current_line + " " + word).strip()
        bbox = draw.textbbox((0, 0), test_line, font=font)
        if bbox[2] - bbox[0] <= max_width:
            current_line = test_line
        else:
            if current_line:
                lines.append(current_line)
            current_line = word
    if current_line:
        lines.append(current_line)
    return lines


def _load_idle_gif_frames():
    global _idle_gif_frames
    if _idle_gif_frames is not None:
        return _idle_gif_frames
    if not os.path.exists(GIF_PATH):
        print(f"[lcd] {GIF_PATH} not found - idle screen will just be a black frame.")
        _idle_gif_frames = [Image.new("RGB", (width, height), (0, 0, 0))]
        return _idle_gif_frames

    gif = Image.open(GIF_PATH)
    inner_w = width - (GIF_BORDER * 2)
    inner_h = height - (GIF_BORDER * 2)
    frames = []
    for frame in ImageSequence.Iterator(gif):
        frame = frame.convert("RGB").resize((inner_w, inner_h))
        canvas = Image.new("RGB", (width, height), (0, 0, 0))
        canvas.paste(frame, (GIF_BORDER, GIF_BORDER))
        frames.append(canvas)
    _idle_gif_frames = frames
    print(f"[lcd] Loaded {len(frames)} idle GIF frames.")
    return frames


def draw_idle_screen():
    """Blocking loop - cycles hi.gif frames until idle_active is cleared
    (i.e. as soon as ENTER triggers the next interaction)."""
    frames = _load_idle_gif_frames()
    idle_active.set()
    idle_stopped.clear()
    i = 0
    try:
        while idle_active.is_set():
            safe_disp_image(frames[i % len(frames)])
            i += 1
            time.sleep(GIF_FRAME_DELAY)
    finally:
        idle_stopped.set()


def draw_greeting_screen(text):
    canvas = Image.new("RGB", (width, height), (20, 20, 30))
    draw = ImageDraw.Draw(canvas)
    lines = wrap_text(draw, text, font_greeting, width - 30)
    line_height = 26
    y = (height - len(lines) * line_height) // 2
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font_greeting)
        x = (width - (bbox[2] - bbox[0])) // 2
        draw.text((x, y), line, font=font_greeting, fill=(0, 220, 255))
        y += line_height
    safe_disp_image(canvas)


def play_greeting_reveal():
    """Word-by-word text reveal on the LCD, timed to roughly match the
    greeting audio's speaking rate. Runs in parallel with the actual
    audio playback (started by the caller)."""
    words = GREETING_TEXT.split(" ")
    shown = ""
    for word in words:
        shown += word + " "
        draw_greeting_screen(shown.strip())
        time.sleep(SECONDS_PER_WORD)
    time.sleep(0.5)


def draw_chat_screen():
    canvas = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)

    draw.rectangle([0, 0, width, 28], fill=(30, 30, 40))
    draw.text((10, 6), "TARA ROBOT", font=font_chat, fill=(255, 255, 255))

    input_box_height = 34
    input_box_top = height - input_box_height
    draw.rectangle([0, input_box_top, width, height], fill=(255, 255, 255))
    draw.line([0, input_box_top, width, input_box_top], fill=(200, 200, 200), width=1)

    with lcd_lock:
        current_live_text = live_input_text
        messages = chat_messages[-6:]

    draw.ellipse([8, input_box_top + 12, 18, input_box_top + 22], fill=(255, 60, 60))
    display_text = current_live_text if current_live_text else "Listening..."
    text_color = (20, 20, 20) if current_live_text else (150, 150, 150)
    draw.text((26, input_box_top + 9), display_text, font=font_chat_small, fill=text_color)

    bubble_max_width = int(width * 0.7)
    y = input_box_top - 8
    rendered_bubbles = []
    for msg in reversed(messages):
        lines = wrap_text(draw, msg["text"], font_chat_small, bubble_max_width - 16)
        bubble_height = (len(lines) * 16) + 14
        rendered_bubbles.append((msg, lines, bubble_height))

    for msg, lines, bubble_height in rendered_bubbles:
        y -= bubble_height
        if y < 30:
            break
        if msg["sender"] == "user":
            bubble_color, bubble_text_color, x_right = (0, 122, 255), (255, 255, 255), width - 8
            x_left = x_right - bubble_max_width
        else:
            bubble_color, bubble_text_color, x_left = (220, 220, 225), (20, 20, 20), 8
            x_right = x_left + bubble_max_width

        draw.rounded_rectangle([x_left, y, x_right, y + bubble_height], radius=10, fill=bubble_color)
        line_y = y + 7
        for line in lines:
            draw.text((x_left + 8, line_y), line, font=font_chat_small, fill=bubble_text_color)
            line_y += 16
        y -= 6

    safe_disp_image(canvas)


def add_message(sender, text):
    with lcd_lock:
        chat_messages.append({"sender": sender, "text": text})


def update_live_input(partial_text):
    global live_input_text
    with lcd_lock:
        live_input_text = partial_text


def reset_chat_screen():
    global chat_messages, live_input_text
    with lcd_lock:
        chat_messages = []
        live_input_text = ""


# Chat-screen refresh loop: runs while a conversation is active, so the
# input-box status text ("Listening...", "Thinking...") and new bubbles
# show up live instead of only redrawing on state changes.
chat_screen_active = threading.Event()


def chat_screen_loop():
    while chat_screen_active.is_set():
        draw_chat_screen()
        time.sleep(0.15)


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")

MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2

RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 100
MAX_LISTEN_RETRIES = 3
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# ---------------------------------------------------------------------------
# Shared state between the interaction worker thread and the display loop
# ---------------------------------------------------------------------------
state_lock = threading.Lock()
current_state = "idle"
transcript_queue = queue.Queue()
conversation_active_event = threading.Event()


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state


def get_state():
    with state_lock:
        return current_state


# ---------------------------------------------------------------------------
# Audio: playing the hardcoded greeting (in parallel with the LCD reveal)
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    reveal_thread = threading.Thread(target=play_greeting_reveal, daemon=True)
    if not os.path.exists(GREETING_AUDIO):
        print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - "
              f"run generate_greeting.py first. Falling back to live TTS.")
        reveal_thread.start()
        speak_live("Hi....What's up, buddy?... Great to see you. I am Tara. Welcome to TCS..... "
                   "We have a lot of exciting things happening here. I am here to make your "
                   "visit seamless...How can I help you.")
        reveal_thread.join()
        return
    reveal_thread.start()
    pygame.mixer.music.load(GREETING_AUDIO)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        time.sleep(0.05)
    reveal_thread.join()


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
recognizer = sr.Recognizer()


def _record_until_silence():
    """Records a fixed window via ALSA arecord (same path that worked in
    your microphone tests). Adjust -D plughw:3,0 to match `arecord -l`
    on your Pi if the card/device index is different."""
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
        os.remove(temp.name)
        return None

    with wave.open(temp.name, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16)
        audio = audio.reshape(-1, 2)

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
    update_live_input("Listening...")
    heard = listen_and_transcribe()
    attempt = 0
    while not heard and attempt < MAX_LISTEN_RETRIES:
        attempt += 1
        print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
        set_state("confused")
        add_message("bot", REPROMPT_TEXT)
        speak_text(REPROMPT_TEXT)
        set_state("listening")
        update_live_input("Listening...")
        heard = listen_and_transcribe()
    return heard


def speak_text(text):
    duck_bg_music()
    speak_live(text, rate=165)
    unduck_bg_music()


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Interaction worker: greeting -> (listen[with retries] -> think -> speak)
# repeated -> ends only after all retries are exhausted, a goodbye phrase,
# or the turn cap
# ---------------------------------------------------------------------------
def interaction_worker():
    conversation_active_event.set()
    set_state("greeting")

    idle_active.clear()          # stop idle GIF loop
    idle_stopped.wait(timeout=1.0)   # don't draw anything else until it's confirmed stopped -
                                      # concurrent disp.image() calls from two threads segfault

    # start_bg_music()
    play_greeting_and_wait()
    # stop_bg_music()

    reset_chat_screen()
    chat_screen_active.set()
    threading.Thread(target=chat_screen_loop, daemon=True).start()

    conversation_history = []

    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        set_state("listening")
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            print("[mic] Still nothing heard after retries - ending conversation.")
            set_state("confused")
            add_message("bot", GIVE_UP_TEXT)
            speak_text(GIVE_UP_TEXT)
            time.sleep(1.0)
            break

        add_message("user", heard)
        update_live_input("")

        set_state("thinking")
        update_live_input("Thinking...")
        reply = process_query(heard, conversation_history)
        transcript_queue.put((heard, reply))

        set_state("speaking")
        update_live_input("")
        add_message("bot", reply)
        speak_text(reply)
        turns += 1

        if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
            print("[mic] Goodbye phrase detected - ending conversation.")
            break

    chat_screen_active.clear()
    time.sleep(0.2)
    conversation_active_event.clear()
    set_state("idle")
    threading.Thread(target=draw_idle_screen, daemon=True).start()


def trigger_interaction():
    if get_state() != "idle":
        return  # already mid-interaction, ignore new triggers
    threading.Thread(target=interaction_worker, daemon=True).start()


def keyboard_trigger_loop():
    """The ONLY trigger source: press ENTER to start a conversation."""
    print("[input] Press ENTER to start a conversation with a visitor. Ctrl+C to quit.")
    while True:
        try:
            input()
        except EOFError:
            print("[input] stdin gave EOF - ENTER key input isn't reaching this process "
                  "(run in a real terminal, not an IDE/background process).")
            time.sleep(1)
            continue
        print(f"[input] ENTER detected. Current state: {get_state()}")
        trigger_interaction()


def transcript_printer_loop():
    """Just drains transcript_queue to the console; the LCD chat screen
    itself is drawn by chat_screen_loop while a conversation is active."""
    while True:
        heard, reply = transcript_queue.get()
        print(f"[transcript] You: {heard}")
        print(f"[transcript] Assistant: {reply}")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()
    # init_bg_music()

    threading.Thread(target=transcript_printer_loop, daemon=True).start()
    threading.Thread(target=keyboard_trigger_loop, daemon=True).start()

    print("Ready. Waiting at idle screen for ENTER to trigger a visitor. Ctrl+C to quit.")
    try:
        draw_idle_screen()  # blocks the main thread, animates idle GIF until interrupted
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        idle_active.clear()
        chat_screen_active.clear()
        pygame.quit()
        sys.exit(0)
        


if __name__ == "__main__":
    main()