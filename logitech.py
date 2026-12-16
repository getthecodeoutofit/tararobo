"""Logitech USB webcam preview and optional speech captions for TARA."""
from contextlib import contextmanager
from pathlib import Path
import select
import subprocess
import time


def camera_path():
    for video in sorted(Path("/sys/class/video4linux").glob("video*")):
        if (video / "index").read_text().strip() != "0":
            continue
        if any((p / "idVendor").is_file() and (p / "idVendor").read_text().strip() == "046d"
               for p in video.resolve().parents):
            if not (Path("/dev") / video.name).exists():
                raise RuntimeError(f"Cannot access /dev/{video.name}")
            return "/dev/" + video.name
    raise RuntimeError("Logitech webcam unavailable")


def preview():
    return subprocess.Popen(["ffplay", "-an", "-hide_banner", "-loglevel", "error",
                             "-window_title", "Logitech camera - Q to close",
                             "-f", "v4l2", "-video_size", "640x480", camera_path()])


def _microphone_cards():
    for usb in Path("/proc/asound").glob("card*/usbid"):
        try:
            if usb.read_text().startswith("046d:"):
                yield usb.parent.name[4:]
        except FileNotFoundError:
            continue  # unplugged during discovery


def microphone_index(names):
    for card in _microphone_cards():
        for index, name in enumerate(names):
            if name and f"(hw:{card},0)" in name:
                return index
    raise RuntimeError("Logitech microphone unavailable")


class _PCMSource:
    """Read exact 20 ms blocks even when a pipe splits an ALSA period."""

    SAMPLE_RATE = 16000
    SAMPLE_WIDTH = 2
    CHUNK = 320

    def __init__(self, pipe, cancel):
        self.pipe = pipe
        self.cancel = cancel
        self.stream = self
        # Confirm the device is producing samples before starting the greeting.
        self.first = self._read_period(self.CHUNK)

    def read(self, frames):
        if self.first is not None:
            if frames != self.CHUNK:
                raise ValueError("Expected a 320-sample Logitech frame")
            data, self.first = self.first, None
            return data
        return self._read_period(frames)

    def _read_period(self, frames):
        size = frames * self.SAMPLE_WIDTH
        data = bytearray()
        deadline = time.monotonic() + 1.0
        while len(data) < size:
            if self.cancel.is_set():
                return b""
            if not select.select([self.pipe], [], [], .1)[0]:
                if time.monotonic() >= deadline:
                    raise OSError("Logitech microphone stalled")
                continue
            chunk = self.pipe.read(size - len(data))
            if not chunk:
                raise OSError("Logitech microphone disconnected")
            data.extend(chunk)
        return bytes(data)


@contextmanager
def alsa_microphone(cancel):
    """Open just the USB input without probing every PortAudio device."""
    card = next(_microphone_cards(), None)
    if card is None:
        raise RuntimeError("Logitech microphone unavailable")
    command = ["arecord", "-q", "-D", f"plughw:{card},0", "-t", "raw", "-f", "S16_LE",
               "-c", "1", "-r", "16000", "--period-size=320", "--buffer-size=3200"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, bufsize=0) as recorder:
        try:
            source = _PCMSource(recorder.stdout, cancel)
            print(f"[mic] Logitech ALSA card {card}, WebRTC speech detection", flush=True)
            yield source
        finally:
            if recorder.poll() is None:
                recorder.terminate()
                try:
                    recorder.wait(timeout=.25)
                except subprocess.TimeoutExpired:
                    recorder.kill()


def listen(display):
    """Send each completed phrase to Google Speech Recognition."""
    import speech_recognition as sr
    recognizer = sr.Recognizer()
    recognizer.operation_timeout = 8
    try:
        index = microphone_index(sr.Microphone.list_microphone_names())
        with sr.Microphone(device_index=index, sample_rate=16000) as source:
            display.set_status("Calibrating...")
            recognizer.adjust_for_ambient_noise(source, duration=0.6)
            while True:
                display.set_status("listening")
                audio = recognizer.listen(source, phrase_time_limit=8)
                display.set_status("Transcribing...")
                try:
                    text = recognizer.recognize_google(audio, language="en-IN")
                except sr.UnknownValueError:
                    text = "Please repeat that."
                except sr.RequestError as error:
                    print(error)
                    text = "Speech service unavailable."
                display.update_live_input(text)
    except (OSError, RuntimeError, AssertionError, AttributeError) as error:
        print("Logitech mic:", error)
        display.set_status("Mic unavailable")


if __name__ == "__main__":
    try:
        raise SystemExit(preview().wait())
    except (RuntimeError, OSError) as error:
        raise SystemExit(str(error))
