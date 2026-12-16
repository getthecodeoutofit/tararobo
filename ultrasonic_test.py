"""
ultrasonic_test.py
-------------------
Standalone sensor test - run this BEFORE running the full emote_assistant.py
to confirm the ultrasonic sensor itself is wired up and working, with
nothing else (pygame, mic, audio) in the way to complicate debugging.

Run:
    python3 ultrasonic_test.py

Expected output: a distance number printing every ~0.3s, changing as you
move your hand toward/away from the sensor. Ctrl+C to stop.
"""

import time
import RPi.GPIO as GPIO

TRIG_PIN = 23   # must match the physical pin you wired TRIG to
ECHO_PIN = 24   # must match the physical pin you wired ECHO to

GPIO.setmode(GPIO.BCM)
GPIO.setup(TRIG_PIN, GPIO.OUT)
GPIO.setup(ECHO_PIN, GPIO.IN)
GPIO.output(TRIG_PIN, False)

print("Settling sensor (2 sec)...")
time.sleep(2)


def measure_distance_cm():
    GPIO.output(TRIG_PIN, True)
    time.sleep(0.00001)
    GPIO.output(TRIG_PIN, False)

    timeout = time.time() + 0.04

    pulse_start = time.time()
    while GPIO.input(ECHO_PIN) == 0:
        pulse_start = time.time()
        if pulse_start > timeout:
            return None

    pulse_end = time.time()
    while GPIO.input(ECHO_PIN) == 1:
        pulse_end = time.time()
        if pulse_end > timeout:
            return None

    pulse_duration = pulse_end - pulse_start
    return (pulse_duration * 34300) / 2


print("Reading distance. Move your hand in front of the sensor. Ctrl+C to stop.\n")

try:
    while True:
        d = measure_distance_cm()
        if d is None:
            print("No echo received (timeout) - check wiring")
        else:
            print(f"Distance: {d:.1f} cm")
        time.sleep(0.3)
except KeyboardInterrupt:
    pass
finally:
    GPIO.cleanup()
    print("\nStopped, GPIO cleaned up.")
