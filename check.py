# """
# mic_test_complete.py
# ---------------------
# Complete test for INMP441 I2S microphone on Raspberry Pi (card 3, device 0).

# What it does:
#   1. Records 5 seconds of audio from the mic using arecord (card 3).
#   2. Checks signal levels on both channels (left/right).
#   3. Extracts whichever channel has real signal into a clean mono WAV.
#   4. Tells you clearly whether the mic is working.

# Run:
#     python3 mic_test_complete.py

# Requirements:
#     pip install numpy
#     (arecord/aplay come from alsa-utils, already installed on Raspberry Pi OS)
# """

# import subprocess
# import wave
# import numpy as np

# RECORD_DEVICE = "plughw:3,0"   # your INMP441 - card 3, device 0
# PLAYBACK_DEVICE = "plughw:2,0" # your working speaker - card 2 (bcm2835 Headphones)
# SAMPLE_RATE = 48000
# CHANNELS = 2
# DURATION = 5
# RAW_FILENAME = "test.wav"
# CLEAN_FILENAME = "mic_clean.wav"


# def record_clip():
#     print(f"Recording {DURATION}s from mic... SPEAK NOW (clearly, close to mic)")
#     subprocess.run([
#         "arecord", "-D", RECORD_DEVICE,
#         "-f", "S32_LE",
#         "-r", str(SAMPLE_RATE),
#         "-c", str(CHANNELS),
#         "-d", str(DURATION),
#         RAW_FILENAME
#     ], check=True)
#     print("Recording done.\n")


# def analyze_and_extract():
#     with wave.open(RAW_FILENAME, 'rb') as wf:
#         n_channels = wf.getnchannels()
#         sampwidth = wf.getsampwidth()
#         framerate = wf.getframerate()
#         n_frames = wf.getnframes()
#         raw = wf.readframes(n_frames)

#     print(f"Channels: {n_channels}, Sample width: {sampwidth} bytes, Rate: {framerate} Hz, Frames: {n_frames}\n")

#     data = np.frombuffer(raw, dtype=np.int32).reshape(-1, n_channels)

#     levels = []
#     for ch in range(n_channels):
#         channel_data = data[:, ch]
#         avg = np.abs(channel_data).mean()
#         peak = np.abs(channel_data).max()
#         nonzero = np.count_nonzero(channel_data)
#         levels.append(avg)
#         print(f"Channel {ch}: avg={avg:.2f}, peak={peak}, non-zero samples={nonzero}/{len(channel_data)}")

#     # pick whichever channel has the stronger signal
#     best_channel = int(np.argmax(levels))
#     best_level = levels[best_channel]
#     print(f"\nStrongest signal on channel {best_channel} (avg={best_level:.2f})")

#     if best_level < 50:
#         print("[WARNING] Very low/no signal on both channels - mic may not be capturing audio.")
#         print("    Check wiring: VDD->3.3V, GND->GND, SD->GPIO20, SCK->GPIO18, WS->GPIO19, L/R->GND")
#         return None

#     print("[OK] Mic is capturing real audio signal.\n")

#     # save the good channel as a clean mono WAV for playback / STT use
#     clean_data = data[:, best_channel]
#     with wave.open(CLEAN_FILENAME, 'wb') as wf_out:
#         wf_out.setnchannels(1)
#         wf_out.setsampwidth(4)
#         wf_out.setframerate(framerate)
#         wf_out.writeframes(clean_data.tobytes())

#     print(f"Saved clean mono recording to: {CLEAN_FILENAME}")
#     return CLEAN_FILENAME


# def play_back(filename):
#     print(f"\nPlaying back {filename} through speaker...")
#     subprocess.run([
#         "aplay", "-D", PLAYBACK_DEVICE, filename
#     ], check=True)


# if __name__ == "__main__":
#     record_clip()
#     clean_file = analyze_and_extract()
#     if clean_file:
#         play_back(clean_file)









# """
# test_inmp441.py
# ----------------
# Standalone INMP441 diagnostic - records 5 seconds and reports whether
# real signal was captured, independent of the full assistant pipeline.

# Before running:
# 1. Confirm wiring: INMP441 VDD->3.3V, GND->GND, WS->GPIO19, SCK->GPIO18,
#    SD->GPIO20 (matches the standard 'googlevoicehat-soundcard' overlay
#    pinout, which also works for a bare INMP441 wired the same way)
# 2. In /boot/firmware/config.txt make sure you have:
#        dtoverlay=googlevoicehat-soundcard
#    (yes - same overlay works for a bare INMP441, since it's the same
#    I2S protocol the voiceHAT board expects. If you're on a HiFiBerry
#    or other I2S overlay instead, adjust to match your specific board.)
# 3. sudo reboot after any config.txt change
# 4. Run: arecord -l   and confirm the card is listed before running this
# """
# import sounddevice as sd
# import numpy as np
# import wave

# DEVICE_INDEX = None       # None = auto-pick default input; set explicitly if needed
# SAMPLE_RATE = 48000
# CHANNELS = 2               # I2S mono mics usually appear as one channel of a stereo stream
# DURATION = 5
# OUTFILE = "inmp441_test.wav"

# def main():
#     print("Available input devices:")
#     print(sd.query_devices())
#     print(f"\nRecording {DURATION}s from device index: {DEVICE_INDEX or '(default)'}")
#     print("Speak now...")

#     recording = sd.rec(int(DURATION * SAMPLE_RATE),
#                         samplerate=SAMPLE_RATE,
#                         channels=CHANNELS,
#                         dtype='int32',
#                         device=DEVICE_INDEX)
#     sd.wait()
#     print("Done recording.")

#     # Per-channel peak/mean - INMP441 will usually only show real signal
#     # on ONE of the two channels depending on L/R select wiring on the WS pin
#     for ch in range(CHANNELS):
#         data = recording[:, ch]
#         peak = np.abs(data).max()
#         mean = np.abs(data).mean()
#         print(f"Channel {ch}: peak={peak}, mean_level={mean:.1f}")

#     best_channel = int(np.argmax([np.abs(recording[:, c]).mean() for c in range(CHANNELS)]))
#     best_peak = np.abs(recording[:, best_channel]).max()

#     if best_peak < 1000:
#         print("\n[RESULT] Essentially silent on both channels.")
#         print("  -> Check wiring (esp. SD data line and L/R WS pin)")
#         print("  -> Check dtoverlay=googlevoicehat-soundcard is in config.txt")
#         print("  -> Confirm 3.3V power (NOT 5V - INMP441 is a 3.3V part)")
#     else:
#         print(f"\n[RESULT] Signal detected on channel {best_channel} "
#               f"(peak={best_peak}). Mic appears to be working.")

#     with wave.open(OUTFILE, 'wb') as wf:
#         wf.setnchannels(CHANNELS)
#         wf.setsampwidth(4)
#         wf.setframerate(SAMPLE_RATE)
#         wf.writeframes(recording.tobytes())
#     print(f"Saved raw recording to {OUTFILE} - play with: aplay {OUTFILE}")

# if __name__ == "__main__":
#     main()



"""
mic_test.py
-----------
Standalone test for the INMP441 I2S mic - no LLM/TTS/kiosk logic involved,
just: list devices -> record a few seconds -> show a live level meter ->
save a WAV you can play back to confirm it actually captured your voice.

Run:
    python3 mic_test.py            # lists devices, then records 5s
    python3 mic_test.py 8          # records using device index 8
    python3 mic_test.py 8 10       # device index 8, for 10 seconds

Requires (same as assistant_main.py):
    pip install sounddevice numpy
"""

import sys
import wave
import numpy as np
import sounddevice as sd

SAMPLE_RATE = 48000
CHANNELS = 2          # INMP441 over I2S typically shows up as stereo
DTYPE = "int32"
OUT_RAW = "mic_test_raw.wav"
OUT_CLEAN = "mic_test_clean16.wav"


def list_devices():
    print("\n=== Available audio input devices ===")
    for i, d in enumerate(sd.query_devices()):
        if d["max_input_channels"] > 0:
            print(f"  [{i}] {d['name']}  "
                  f"(in ch: {d['max_input_channels']}, "
                  f"default sr: {d['default_samplerate']:.0f})")
    print("======================================\n")


def record(device_index, seconds):
    print(f"[mic_test] Recording {seconds}s from device "
          f"{device_index if device_index is not None else '(system default)'} "
          f"... speak now!")

    chunk_frames = int(0.1 * SAMPLE_RATE)  # 100ms chunks for the live meter
    total_chunks = int(seconds / 0.1)
    collected = []

    with sd.InputStream(samplerate=SAMPLE_RATE, channels=CHANNELS,
                         dtype=DTYPE, device=device_index) as stream:
        for _ in range(total_chunks):
            block, _ = stream.read(chunk_frames)
            collected.append(block.copy())
            level = np.abs(block).mean()
            bar_len = min(50, int(level / 20000))
            print(f"\rlevel: {level:9.0f} |{'#' * bar_len}{'.' * (50 - bar_len)}", end="")

    print("\n[mic_test] Done recording.")
    return np.concatenate(collected, axis=0)


def save_wavs(recording):
    with wave.open(OUT_RAW, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(4)  # int32 = 4 bytes
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(recording.tobytes())
    print(f"[mic_test] Saved raw recording -> {OUT_RAW}")

    levels = [np.abs(recording[:, ch]).mean() for ch in range(CHANNELS)]
    best_channel = int(np.argmax(levels))
    print(f"[mic_test] Channel levels: {[f'{l:.0f}' for l in levels]} "
          f"-> using channel {best_channel}")

    if levels[best_channel] < 50:
        print("[mic_test] WARNING: signal level is basically silence. "
              "Check wiring (L/R select pin, SD/SCK/WS lines) or try a "
              "different device index.")
        return

    channel_data = recording[:, best_channel].astype(np.float64)
    peak = np.abs(channel_data).max()
    normalized = channel_data / peak * 32000
    scaled = normalized.astype(np.int16)

    with wave.open(OUT_CLEAN, "wb") as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(SAMPLE_RATE)
        wf_out.writeframes(scaled.tobytes())
    print(f"[mic_test] Saved cleaned 16-bit mono -> {OUT_CLEAN}  "
          f"(play this one back to check clarity)")


def main():
    list_devices()

    device_index = int(sys.argv[1]) if len(sys.argv) > 1 else None
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 5.0

    try:
        recording = record(device_index, seconds)
    except Exception as e:
        print(f"\n[mic_test] Failed to open input stream: {e}")
        print("[mic_test] Try a different device index from the list above, "
              "e.g. `python3 mic_test.py 2`")
        sys.exit(1)

    save_wavs(recording)
    print("\n[mic_test] Play it back, e.g.:")
    print(f"    aplay {OUT_CLEAN}")


if __name__ == "__main__":
    main()