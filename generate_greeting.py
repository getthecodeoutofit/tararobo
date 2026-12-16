"""
generate_greeting.py
---------------------
Pre-generates the hardcoded greeting audio ONCE and saves it as a .wav file.
This is important: doing TTS live every time a person walks in adds
1-3 seconds of lag on a Pi. Pre-baking the audio makes playback instant.

Run this once (or whenever you change GREETING_TEXT):
    python3 generate_greeting.py

Requires:
    sudo apt-get install espeak-ng

Note on GREETING_TEXT: stacked dots ("....") force long, flat pauses in
Piper's synthesis regardless of energy tuning in tts_utils.py. Short
sentences with normal punctuation (and the occasional "!") read as far
more energetic than dot-heavy text.
"""

import os

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

GREETING_TEXT = (
    "Hi! What's up, buddy? Great to see you! I am Tara, welcome to TCS. "
    "We have a lot of exciting things happening here, and I'm here to make "
    "your visit seamless. How can I help you?"
)
OUTPUT_FILE = os.path.join(BASE_DIR, "greeting.wav")
# Path to a downloaded Piper voice model (.onnx). See tts_utils.py's setup
# notes for how to download one. Swap this to any other voice you download
# (e.g. voices/en_US-kristin-medium.onnx or voices/en_GB-jenny_dioco-medium.onnx
# for a more expressive base voice than amy-low).
VOICE = os.path.join(BASE_DIR, "voices", "en_US-amy-low.onnx")
RATE = 165         # 165 = Piper's natural pace; lower = slower, higher = faster


def generate():
    from tts_utils import speak_to_file, list_voices
    print("Available voices (pick one and set VOICE above if you want a different sound):")
    list_voices()
    speak_to_file(GREETING_TEXT, OUTPUT_FILE, voice=VOICE, rate=RATE)
    print(f"\nSaved greeting audio -> {OUTPUT_FILE}")


if __name__ == "__main__":
    generate()

# ---------------------------------------------------------------------------
# ALTERNATIVE (much more natural-sounding voice, but needs internet + costs
# a network call). Good option if the Pi has reliable office WiFi:
#
#   pip install gTTS
#
#   from gtts import gTTS
#   gTTS(text=GREETING_TEXT, lang="en", tld="co.in").save("greeting.mp3")
#
# If you use gTTS, change OUTPUT_FILE to "greeting.mp3" and note that
# pygame.mixer plays mp3 fine, so no other code changes are needed.
# ---------------------------------------------------------------------------