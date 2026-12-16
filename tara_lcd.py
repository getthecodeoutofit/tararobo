"""Shared ILI9341 hardware setup."""
from pathlib import Path
import fcntl
import os

import board
import digitalio
from adafruit_rgb_display import ili9341

# ---------------------------------------------------------------------------
# Display hardware setup (shared single instance)
# ---------------------------------------------------------------------------
# Acquire before GPIO setup so a second launch cannot reset a running panel.
_panel_lock = Path(__file__).with_name("display.py").open("rb")
try:
    fcntl.flock(_panel_lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
except BlockingIOError:
    info = os.fstat(_panel_lock.fileno())
    key = f"{os.major(info.st_dev):02x}:{os.minor(info.st_dev):02x}:{info.st_ino}"
    try:
        for entry in Path("/proc/locks").read_text().splitlines():
            fields = entry.split()
            if len(fields) >= 6 and fields[5] == key and fields[1] == "FLOCK":
                pid = fields[4]
                cmd = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
                print(f"LCD lock owner PID {pid}: {cmd[:2]!r}", flush=True)
    except OSError:
        pass
    if os.environ.get("INVOCATION_ID"):
        print("Waiting for the previous display program to release the LCD.", flush=True)
        fcntl.flock(_panel_lock, fcntl.LOCK_EX)
    else:
        raise SystemExit("LCD already in use. Stop the previous display.py or assistant first.")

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

