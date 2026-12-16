# actuation/motor_controller.py
import sys
import os
sys.path.append(os.path.dirname(os.path.dirname(__file__)))
import config
import time

try:
    import RPi.GPIO as GPIO
    GPIO_AVAILABLE = True
except Exception:
    GPIO_AVAILABLE = False
    print("GPIO not available - motors disabled")


class MotorController:
    def __init__(self):
        self.pins = {
            'ENA': 24, 'IN1': 17, 'IN2': 18,
            'ENB': 25, 'IN3': 27, 'IN4': 23
        }
        if GPIO_AVAILABLE:
            GPIO.setmode(GPIO.BCM)
            GPIO.setwarnings(False)
            for pin in self.pins.values():
                GPIO.setup(pin, GPIO.OUT)
                GPIO.output(pin, GPIO.LOW)
            print("Motor controller ready")
        else:
            print("Motor controller in simulation mode")

    def confirmation_spin(self):
        print("ACTUATION: Confirmation spin")
        if GPIO_AVAILABLE:
            GPIO.output(self.pins['IN1'], GPIO.HIGH)
            GPIO.output(self.pins['IN2'], GPIO.LOW)
            GPIO.output(self.pins['IN3'], GPIO.HIGH)
            GPIO.output(self.pins['IN4'], GPIO.LOW)
            GPIO.output(self.pins['ENA'], GPIO.HIGH)
            GPIO.output(self.pins['ENB'], GPIO.HIGH)
            time.sleep(config.CONFIRM_SPIN_DURATION)
            self.stop()

    def rescan_pulse(self):
        print("ACTUATION: Rescan pulse")
        if GPIO_AVAILABLE:
            GPIO.output(self.pins['IN1'], GPIO.HIGH)
            GPIO.output(self.pins['IN2'], GPIO.LOW)
            GPIO.output(self.pins['IN3'], GPIO.HIGH)
            GPIO.output(self.pins['IN4'], GPIO.LOW)
            GPIO.output(self.pins['ENA'], GPIO.HIGH)
            GPIO.output(self.pins['ENB'], GPIO.HIGH)
            time.sleep(config.RESCAN_PULSE_DURATION)
            self.stop()

    def stop(self):
        if GPIO_AVAILABLE:
            for pin in self.pins.values():
                GPIO.output(pin, GPIO.LOW)

    def cleanup(self):
        if GPIO_AVAILABLE:
            self.stop()
            GPIO.cleanup()
            print("GPIO cleaned up")
