"""Play hi.gif continuously on the entire LCD."""
from pathlib import Path
import os
import sys
import time

if __name__ == "__main__":
    env = Path(__file__).resolve().parent / "venv"
    python = env / "bin" / "python"
    if python.is_file() and Path(sys.prefix) != env:
        os.execv(python, [str(python), *sys.argv])
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["OMP_NUM_THREADS"] = "1"
    print("Opening the LCD on SPI0 CE0...", flush=True)

from PIL import Image, ImageSequence
from tara_lcd import disp, WIDTH, HEIGHT


def frames():
    with Image.open(Path(__file__).with_name("hi.gif")) as gif:
        # The LCD has no alpha channel. Resolve transparent pixels using
        # the GIF's own background palette entry, which stays fixed across frames.
        offset = 3 * gif.info["background"]
        color = tuple(gif.getpalette()[offset:offset + 3])
        for frame in ImageSequence.Iterator(gif):
            rgba = frame.convert("RGBA").resize((WIDTH, HEIGHT), Image.Resampling.BILINEAR)
            image = Image.new("RGB", rgba.size, color)
            image.paste(rgba, mask=rgba.getchannel("A"))
            yield image


def packed_frames(source):
    import numpy as np
    for image in source:
        r, g, b = np.asarray(image, dtype=np.uint16).transpose(2, 0, 1)
        pixels = ((r & 248) << 8) | ((g & 252) << 3) | (b >> 3)
        yield pixels.astype(">u2").tobytes()


def changes(previous, current):
    """Find a small set of LCD writes that recreate the next RGB565 frame."""
    import numpy as np
    # Compare the packed pixels exactly. Five horizontal bands avoid a large
    # transfer across unchanged space between moving parts of the robot.
    before = np.frombuffer(previous, dtype=np.uint16).reshape(HEIGHT, WIDTH)
    after = np.frombuffer(current, dtype=np.uint16).reshape(HEIGHT, WIDTH)
    changed = before != after
    for top in range(0, HEIGHT, 64):
        band = changed[top:top+64]
        rows = np.flatnonzero(band.any(axis=1))
        if not rows.size:
            continue
        cols = np.flatnonzero(band.any(axis=0))
        x0, x1 = int(cols[0]), int(cols[-1])
        y0, y1 = top + int(rows[0]), top + int(rows[-1])
        yield x0, y0, x1, y1, after[y0:y1+1, x0:x1+1].tobytes()


def play(greeting=None):
    from concurrent.futures import ThreadPoolExecutor
    remaining = packed_frames(frames())
    previous = next(remaining)
    disp._block(0, 0, WIDTH - 1, HEIGHT - 1, previous)
    print("First hi.gif frame sent. Press Ctrl+C to stop.", flush=True)
    cache = [previous]
    idle_updates = {}
    was_idle = True
    # Prepare the next frame while SPI sends the current one.
    with ThreadPoolExecutor(max_workers=1) as worker:
        pending = worker.submit(next, remaining, None)
        index = 1
        deadline = time.monotonic()
        while True:
            if index == len(cache) and pending is not None:
                pixels = pending.result()
                if pixels is None:
                    pending = None
                    print(f"Looping {len(cache)} frames.", flush=True)
                else:
                    cache.append(pixels)
                    pending = worker.submit(next, remaining, None)
            index %= len(cache)
            deadline = max(deadline, time.monotonic()) + 0.060
            frame = cache[index]
            pixels = greeting.overlay(frame, time.monotonic()) if greeting is not None else frame
            idle = pixels is frame
            # Each idle frame always has the same predecessor, including at
            # wraparound. A caption transition needs the actual last pixels.
            if idle and was_idle:
                if index not in idle_updates:
                    idle_updates[index] = tuple(changes(previous, pixels))
                blocks = idle_updates[index]
            else:
                blocks = changes(previous, pixels)
            for block in blocks:
                disp._block(*block)
            previous, was_idle = pixels, idle
            index += 1
            time.sleep(max(0, deadline - time.monotonic()))


if __name__ == "__main__":
    greeting = None
    try:
        if "--gif-only" not in sys.argv:
            try:
                from visitor_greeting import Greeting
                greeting = Greeting(WIDTH)
            except (ImportError, OSError, RuntimeError) as exc:
                print(f"Face greeting unavailable: {exc}. Continuing with hi.gif.", flush=True)
        play(greeting)
    except KeyboardInterrupt:
        pass
    finally:
        if greeting is not None:
            greeting.close()
else:
    # Existing assistant scripts import this interface.
    from tara_ui import display_manager
