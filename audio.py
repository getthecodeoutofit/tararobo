"""
list_audio_devices.py
----------------------
Run this once your INMP441 (or any mic) is wired up:

    python3 list_audio_devices.py

Look for your mic in the printed list (max_input_channels > 0), note its
index number on the left, then open assistant_main.py and set:

    MIC_DEVICE_INDEX = <that number>
"""
import sounddevice as sd

print(sd.query_devices())
print("\nDefault input device index:", sd.default.device[0])