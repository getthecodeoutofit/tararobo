# from gpiozero import Button
# from signal import pause
# import time

# BUTTON_PIN = 12

# button = Button(BUTTON_PIN, bounce_time=0.2)

# _press_time = None

# def pressed():
#     global _press_time
#     _press_time = time.time()
#     print("PRESSED")

# def released():
#     global _press_time
#     if _press_time is None:
#         print("RELEASED (no matching press?)")
#         return
#     dur = time.time() - _press_time
#     print(f"RELEASED - held for {dur:.2f}s")
#     _press_time = None

# button.when_pressed = pressed
# button.when_released = released

# print(f"Watching GPIO {BUTTON_PIN}. Press the button... (Ctrl+C to quit)")
# print(f"Current raw state: is_pressed={button.is_pressed}")
# pause()



from gpiozero import Button
from signal import pause
import time

BUTTON_PIN = 12

button = Button(BUTTON_PIN, bounce_time=0.2)

_press_time = None

def pressed():
    global _press_time
    _press_time = time.time()
    print("PRESSED")

def released():
    global _press_time
    if _press_time is None:
        print("RELEASED (no matching press?)")
        return
    dur = time.time() - _press_time
    print(f"RELEASED - held for {dur:.2f}s")
    _press_time = None

button.when_pressed = pressed
button.when_released = released

print(f"Watching GPIO {BUTTON_PIN}. Press the button... (Ctrl+C to quit)")
print(f"Current raw state: is_pressed={button.is_pressed}")
pause()