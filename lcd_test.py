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
    rotation=90,
    cs=cs_pin,
    dc=dc_pin,
    rst=reset_pin,
    baudrate=24000000,
)

width = disp.height   # 320
height = disp.width   # 240

font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
font_small = ImageFont.truetype(font_path, 13)
font = ImageFont.truetype(font_path, 16)

# ---------- Shared state ----------
chat_messages = []       # finished messages (bubbles)
live_input_text = ""     # currently-being-spoken text, shown in bottom textbox
lock = threading.Lock()


# =========================================================
#  >>> FUNCTION 1: Call this for FINISHED messages <
#  Use this once STT has a complete sentence, or the LLM
#  has a complete reply.
#  sender = "user" -> what the person said (final, complete)
#  sender = "bot"  -> what the LLM replied
# =========================================================
def add_message(sender, text):
    with lock:
        chat_messages.append({"sender": sender, "text": text})
# =========================================================


# =========================================================
#  >>> FUNCTION 2: Call this WHILE user is still speaking <
#  Use this for live/partial speech-to-text updates, so the
#  bottom textbox shows words appearing as they're recognized
#  (like a live captions effect). Call it repeatedly with the
#  growing partial text; call it with "" to clear the box.
# =========================================================
def update_live_input(partial_text):
    global live_input_text
    with lock:
        live_input_text = partial_text
# =========================================================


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


def draw_chat_screen():
    canvas = Image.new("RGB", (width, height), (245, 245, 245))
    draw = ImageDraw.Draw(canvas)

    # ----- Header bar -----
    draw.rectangle([0, 0, width, 28], fill=(30, 30, 40))
    draw.text((10, 6), "AI Assistant", font=font, fill=(255, 255, 255))

    # ----- Bottom input textbox area -----
    input_box_height = 34
    input_box_top = height - input_box_height
    draw.rectangle([0, input_box_top, width, height], fill=(255, 255, 255))
    draw.line([0, input_box_top, width, input_box_top], fill=(200, 200, 200), width=1)

    with lock:
        current_live_text = live_input_text
        messages = chat_messages[-6:]

    # Draw live speech text inside the input box (mic icon substitute: a dot)
    draw.ellipse([8, input_box_top + 12, 18, input_box_top + 22], fill=(255, 60, 60))
    display_text = current_live_text if current_live_text else "Listening..."
    text_color = (20, 20, 20) if current_live_text else (150, 150, 150)
    draw.text((26, input_box_top + 9), display_text, font=font_small, fill=text_color)

    # ----- Chat bubbles area (above input box) -----
    bubble_max_width = int(width * 0.7)
    y = input_box_top - 8
    rendered_bubbles = []

    for msg in reversed(messages):
        lines = wrap_text(draw, msg["text"], font_small, bubble_max_width - 16)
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
            x_right = width - 8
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
            draw.text((x_left + 8, line_y), line, font=font_small, fill=bubble_text_color)
            line_y += 16

        y -= 6

    disp.image(canvas)


def display_loop():
    while True:
        draw_chat_screen()
        time.sleep(0.15)  # slightly faster refresh, since live text updates often


# =========================================================
#  DUMMY TEST DATA — remove this block once real STT/LLM
#  code calls add_message() / update_live_input() directly
# =========================================================
def dummy_test_feed():
    time.sleep(2)

    # Simulate live typing effect for user's speech
    partial = ""
    for word in ["What", "is", "the", "time", "now?"]:
        partial += (word + " ")
        update_live_input(partial.strip())
        time.sleep(0.4)

    time.sleep(0.5)
    add_message("user", "What is the time now?")
    update_live_input("")  # clear textbox after sending

    time.sleep(1.5)
    add_message("bot", "It is currently 3:45 PM.")

    time.sleep(2)
    partial = ""
    for word in ["Tell", "me", "a", "joke"]:
        partial += (word + " ")
        update_live_input(partial.strip())
        time.sleep(0.4)

    time.sleep(0.5)
    add_message("user", "Tell me a joke")
    update_live_input("")

    time.sleep(1.5)
    add_message("bot", "Why don't robots ever panic? They have great circuit-breakers!")
# =========================================================


if __name__ == "__main__":
    t1 = threading.Thread(target=display_loop, daemon=True)
    t1.start()

    # Remove this line later once real STT/LLM data is connected
    t2 = threading.Thread(target=dummy_test_feed, daemon=True)
    t2.start()

    while True:
        time.sleep(1)

# source ~/lcd_project/lcd_env/bin/activate