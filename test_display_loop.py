"""Replay the actual Tara animation into a memory-backed ILI9341."""
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image  # Load the image plugin registry before mocking hardware imports.


class LoopComplete(Exception):
    pass


class DisplayTest(unittest.TestCase):
    def test_full_animation_and_changing_captions(self):
        panel = np.zeros((320, 240), dtype=np.uint16)
        sent = 0
        def write(x0, y0, x1, y1, data):
            nonlocal sent
            panel[y0:y1+1, x0:x1+1] = np.frombuffer(data, np.uint16).reshape(y1-y0+1, x1-x0+1)
            sent += len(data)

        lcd = SimpleNamespace(WIDTH=240, HEIGHT=320, disp=SimpleNamespace(_block=write))
        spec = importlib.util.spec_from_file_location("display_test", Path(__file__).with_name("display.py"))
        display = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"tara_lcd": lcd, "tara_ui": SimpleNamespace(display_manager=None)}):
            spec.loader.exec_module(display)

        images = list(display.frames())
        frames = list(display.packed_frames(images))
        n = len(frames)
        self.assertGreater(n, 1)
        expected = frames[0]
        tick = 0
        def overlay(frame, now):
            nonlocal tick, expected
            self.assertTrue(panel.tobytes() == expected, f"Bad LCD frame {tick}")
            if tick == n*3:
                raise LoopComplete
            tick += 1
            self.assertTrue(frame == frames[tick % n])
            # Cross the second loop boundary with a caption still visible.
            if n+5 <= tick < 2*n+3:
                height = 50 if tick < n+25 else 90
                length = height * 240 * 2
                frame = frame[:-length] + bytes([tick//8 % 256])*length
            expected = frame
            return frame

        greeting = SimpleNamespace(overlay=overlay)
        with patch.object(display, "frames", return_value=iter(images)), \
             patch.object(display, "time", SimpleNamespace(sleep=lambda _: None, monotonic=lambda: 0)), \
             self.assertRaises(LoopComplete):
            display.play(greeting)
        ratio = sent / ((tick + 1) * panel.nbytes)
        print(f"[test] {tick} frame transitions incl. captions, {ratio:.1%} of full-frame bytes")
        self.assertLess(ratio, .70)
