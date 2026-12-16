"""Local face-triggered Tara greeting. Camera frames stay in memory."""
from aux_voice import Visit, warm_up
import threading
import wave
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from generate_greeting import GREETING_TEXT, OUTPUT_FILE


class Greeting:
    def __init__(self, width):
        import logitech
        import person_detector
        self.detector = person_detector
        self.width = width
        self.font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
        self.label = self.font.font_variant(size=14)
        self.last_caption = None
        self.started = None
        self.visit = None
        self.session = None
        self.duration = len(GREETING_TEXT.split()) * 60 / 165
        self.sound = Path(OUTPUT_FILE).is_file()
        if self.sound:
            with wave.open(OUTPUT_FILE) as wav:
                self.duration = wav.getnframes() / wav.getframerate()
        self.pages = self._captions(width)
        self.detector.start(camera_index=logitech.camera_path, faces_only=True)
        threading.Thread(target=warm_up, daemon=True).start()

    @staticmethod
    def _captions(width):
        import numpy as np
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 16)
        lines = [""]
        for word in GREETING_TEXT.split():
            line = (lines[-1] + " " + word).strip()
            if font.getlength(line) > width - 10:
                lines.append(word)
            else:
                lines[-1] = line
        pages = []
        for i in range(0, len(lines), 2):
            image = Image.new("RGB", (width, 50), "#102442")
            draw = ImageDraw.Draw(image)
            for row, line in enumerate(lines[i:i+2]):
                draw.text((width // 2, 14 + row * 22), line, font=font, anchor="mm", fill="white")
            r, g, b = np.asarray(image, dtype=np.uint16).transpose(2, 0, 1)
            pages.append((((r & 248) << 8) | ((g & 252) << 3) | (b >> 3)).astype(">u2").tobytes())
        return pages

    def transcript(self, caption):
        if caption == self.last_caption:
            return self.strip
        import numpy as np
        status, text = caption
        lines = [""]
        for word in text.split():
            line = (lines[-1] + " " + word).strip()
            if self.font.getlength(line) > self.width - 16:
                lines.append(word)
            else:
                lines[-1] = line
        image = Image.new("RGB", (self.width, 90), "#102442")
        draw = ImageDraw.Draw(image)
        draw.text((8, 4), status, font=self.label, fill="#74f5df")
        for row, line in enumerate(lines[-3:]):
            draw.text((8, 24 + 20 * row), line, font=self.font, fill="white")
        r, g, b = np.asarray(image, dtype=np.uint16).transpose(2, 0, 1)
        self.strip = (((r & 248) << 8) | ((g & 252) << 3) | (b >> 3)).astype(">u2").tobytes()
        self.last_caption = caption
        return self.strip

    def overlay(self, pixels, now):
        session, visible = self.detector.face_state()
        if session is not self.session:
            if self.visit:
                self.visit.cancel.set()
            self.visit = None
            self.session = session
            self.last_caption = self.strip = None
        if session is None or not visible:
            return pixels
        if self.visit is None:
            self.started = now
            print("Face confirmed. Greeting through AUX.", flush=True)
            self.visit = Visit(
                visible=lambda: self.detector.face_state() == (session, True),
                connected=lambda: self.detector.same_session(session),
            )
            self.visit.thread.start()
        if self.visit.finished:
            return pixels
        caption = self.visit.caption
        if caption is not None:
            page = self.transcript(caption)
        else:
            progress = min(1, (now - self.started) / self.duration)
            page = self.pages[min(len(self.pages) - 1, int(progress * len(self.pages)))]
        return pixels[:-len(page)] + page

    def close(self):
        if self.visit:
            self.visit.cancel.set()
            self.visit.thread.join(timeout=0.5)
        self.detector.stop()
