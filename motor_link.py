# # motor_link.py
# #
# # Serial bridge to the Arduino motor/ultrasonic controller.
# # Exposes directional moves (forward/backward) and a fall/edge-detection
# # callback so the rest of the app (main.py) can react (e.g. pause the
# # conversation, alert, log) whenever the ultrasonic sensor sees a sudden
# # drop or obstacle.

# import threading
# import time
# import serial

# SERIAL_PORT = "/dev/ttyUSB0"   # confirmed via `ls /dev/tty*` - Nano's CH340 chip
# BAUD_RATE = 9600

# _ser = None
# _reader_thread = None
# _stop_reader = threading.Event()

# # Set by main.py: called with a reason string ("OBSTACLE", "EDGE_DETECTED", etc.)
# # whenever the Arduino reports a fall/edge/obstacle event.
# on_fall_detected = None

# # Set (internally) so callers can block-wait for a move to finish if needed.
# _move_done_event = threading.Event()
# _fault_event = threading.Event()


# def start():
#     global _ser, _reader_thread
#     _ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
#     time.sleep(2)  # let the Arduino reset after the serial connection opens
#     _stop_reader.clear()
#     _reader_thread = threading.Thread(target=_read_loop, daemon=True)
#     _reader_thread.start()
#     print("[motor_link] Connected and listening.")


# def stop():
#     _stop_reader.set()
#     if _ser and _ser.is_open:
#         try:
#             send_stop()
#         except Exception:
#             pass
#         _ser.close()
#     print("[motor_link] Stopped.")


# def _read_loop():
#     while not _stop_reader.is_set():
#         if not _ser or not _ser.is_open:
#             time.sleep(0.1)
#             continue
#         try:
#             line = _ser.readline().decode(errors="ignore").strip()
#         except Exception:
#             continue
#         if not line:
#             continue

#         print(f"[motor_link] <- {line}")

#         if line.startswith("FALL"):
#             reason = line.split(" ", 1)[1] if " " in line else "UNKNOWN"
#             _fault_event.set()
#             _move_done_event.set()  # unblock anyone waiting on a move
#             if on_fall_detected:
#                 on_fall_detected(reason)
#         elif line == "MOVE_DONE":
#             _move_done_event.set()
#         elif line == "FAULT_CLEARED":
#             pass  # informational only


# def _send(cmd):
#     if not _ser or not _ser.is_open:
#         print(f"[motor_link] Not connected, dropping command: {cmd}")
#         return
#     _ser.write((cmd + "\n").encode())


# def move_forward(wait=False, timeout=7.0):
#     """Drive forward (approach the visitor). Runs continuously on the
#     Arduino side until a STOP command or a fault (obstacle/edge) occurs.
#     If wait=True, blocks until MOVE_DONE or a fault is reported."""
#     if _fault_event.is_set():
#         print("[motor_link] Refusing to move - fault not cleared yet.")
#         return False
#     _move_done_event.clear()
#     _send("FORWARD")
#     if wait:
#         _move_done_event.wait(timeout)
#     return not _fault_event.is_set()


# def move_backward(wait=False, timeout=7.0):
#     """Drive backward (retreat after the conversation ends)."""
#     if _fault_event.is_set():
#         print("[motor_link] Refusing to move - fault not cleared yet.")
#         return False
#     _move_done_event.clear()
#     _send("BACKWARD")
#     if wait:
#         _move_done_event.wait(timeout)
#     return not _fault_event.is_set()


# def send_stop():
#     _send("STOP")


# def clear_fault():
#     """Call this once the app has safely handled a fall/edge/obstacle
#     event (e.g. after checking the robot is clear again)."""
#     _fault_event.clear()
#     _send("CLEAR_FAULT")


# def is_faulted():
#     return _fault_event.is_set()
# motor_link.py
#
# Serial bridge to the Arduino motor/ultrasonic controller.
# Exposes directional moves (forward/backward) and a fall/edge-detection
# callback so the rest of the app (main.py) can react (e.g. pause the
# conversation, alert, log) whenever the ultrasonic sensor sees a sudden
# drop or obstacle.
#
# Resilience: USB-serial links to a Nano can drop mid-write, most often
# because the motors brown out the USB rail for an instant. Every public
# function here is safe to call even if the port is disconnected - they
# return False/no-op instead of raising, and a background thread keeps
# retrying to reopen the port. Callers (main.py) should never see a
# SerialException from this module.

import threading
import time
import serial

SERIAL_PORT = "/dev/ttyUSB0"   # confirmed via `ls /dev/tty*` - Nano's CH340 chip
BAUD_RATE = 9600
RECONNECT_INTERVAL_S = 2.0     # how often to retry opening the port if it's down

_ser = None
_ser_lock = threading.Lock()   # guards all access to _ser (open/close/read/write)
_reader_thread = None
_reconnect_thread = None
_stop_reader = threading.Event()

# True once the port is open and usable. Checked by is_connected() and
# used internally to decide whether to attempt writes/reads.
_connected = threading.Event()

# Set by main.py: called with a reason string ("OBSTACLE", "EDGE_DETECTED", etc.)
# whenever the Arduino reports a fall/edge/obstacle event.
on_fall_detected = None

# Set by main.py: called with no args if the serial link drops out
# unexpectedly (so the app can pause itself, since it can no longer
# trust the ultrasonic safety sensor while disconnected).
on_disconnected = None

# Set (internally) so callers can block-wait for a move to finish if needed.
_move_done_event = threading.Event()
_fault_event = threading.Event()


def start():
    global _reader_thread, _reconnect_thread
    _stop_reader.clear()
    _try_open()  # attempt immediately so a normally-working port starts right away
    _reader_thread = threading.Thread(target=_read_loop, daemon=True)
    _reader_thread.start()
    _reconnect_thread = threading.Thread(target=_reconnect_loop, daemon=True)
    _reconnect_thread.start()
    print("[motor_link] Started.")


def stop():
    _stop_reader.set()
    with _ser_lock:
        if _ser and _ser.is_open:
            try:
                _ser.write(b"STOP\n")
            except Exception:
                pass
            try:
                _ser.close()
            except Exception:
                pass
    _connected.clear()
    print("[motor_link] Stopped.")


def is_connected():
    return _connected.is_set()


def _try_open():
    """Attempt to (re)open the serial port. Safe to call repeatedly."""
    global _ser
    with _ser_lock:
        if _ser and _ser.is_open:
            return True
        try:
            _ser = serial.Serial(SERIAL_PORT, BAUD_RATE, timeout=1)
            time.sleep(2)  # let the Arduino reset after the serial connection opens
            _connected.set()
            print("[motor_link] Connected.")
            return True
        except Exception as e:
            _ser = None
            _connected.clear()
            print(f"[motor_link] Could not open {SERIAL_PORT}: {e}")
            return False


def _handle_disconnect(context=""):
    """Call whenever a read/write fails. Marks us disconnected, drops the
    stale port object, and treats it like a fault so nothing tries to move
    blind - we can no longer trust the ultrasonic safety sensor."""
    global _ser
    was_connected = _connected.is_set()
    with _ser_lock:
        if _ser:
            try:
                _ser.close()
            except Exception:
                pass
        _ser = None
    _connected.clear()
    _fault_event.set()          # refuse further moves until reconnected + cleared
    _move_done_event.set()      # unblock anyone waiting on a move

    if was_connected:
        print(f"[motor_link] Disconnected ({context}). Will keep retrying.")
        if on_disconnected:
            on_disconnected()


def _reconnect_loop():
    while not _stop_reader.is_set():
        if not _connected.is_set():
            _try_open()
        time.sleep(RECONNECT_INTERVAL_S)


def _read_loop():
    while not _stop_reader.is_set():
        if not _connected.is_set():
            time.sleep(0.2)
            continue

        with _ser_lock:
            ser = _ser
        if ser is None:
            time.sleep(0.1)
            continue

        try:
            line = ser.readline().decode(errors="ignore").strip()
        except Exception as e:
            _handle_disconnect(f"read error: {e}")
            continue

        if not line:
            continue

        print(f"[motor_link] <- {line}")

        if line.startswith("FALL"):
            # Expected format: "FALL EDGE_DETECTED <distance>"
            # distance < 0 means no echo at all (true off-the-table edge).
            # distance >= 0 means the ultrasonic threshold was simply
            # reached (e.g. a normal timed approach stopping at range) -
            # callers should treat these two cases differently.
            parts = line.split(" ")
            reason = parts[1] if len(parts) > 1 else "UNKNOWN"
            distance = None
            if len(parts) > 2:
                try:
                    distance = float(parts[2])
                except ValueError:
                    distance = None
            _fault_event.set()
            _move_done_event.set()  # unblock anyone waiting on a move
            if on_fall_detected:
                on_fall_detected(reason, distance)
        elif line == "MOVE_DONE":
            _move_done_event.set()
        elif line == "FAULT_CLEARED":
            pass  # informational only


def _send(cmd):
    """Returns True if the write succeeded, False otherwise. Never raises."""
    if not _connected.is_set():
        print(f"[motor_link] Not connected, dropping command: {cmd}")
        return False

    write_error = None
    with _ser_lock:
        ser = _ser
        if ser is None or not ser.is_open:
            write_error = "port not open"
        else:
            try:
                ser.write((cmd + "\n").encode())
            except Exception as e:
                write_error = str(e)

    if write_error is not None:
        # _handle_disconnect takes _ser_lock itself, so call it after
        # releasing the lock above.
        _handle_disconnect(f"write error sending {cmd}: {write_error}")
        return False

    return True


def move_forward(wait=False, timeout=7.0):
    """Drive forward (approach the visitor). Runs continuously on the
    Arduino side until a STOP command or a fault (obstacle/edge) occurs.
    If wait=True, blocks until MOVE_DONE or a fault is reported.
    Returns False immediately if disconnected or already faulted."""
    if _fault_event.is_set() or not _connected.is_set():
        print("[motor_link] Refusing to move - fault active or not connected.")
        return False
    _move_done_event.clear()
    if not _send("FORWARD"):
        return False
    if wait:
        _move_done_event.wait(timeout)
    return not _fault_event.is_set()


def move_backward(wait=False, timeout=7.0):
    """Drive backward (retreat after the conversation ends)."""
    if _fault_event.is_set() or not _connected.is_set():
        print("[motor_link] Refusing to move - fault active or not connected.")
        return False
    _move_done_event.clear()
    if not _send("BACKWARD"):
        return False
    if wait:
        _move_done_event.wait(timeout)
    return not _fault_event.is_set()


def send_stop():
    """Best-effort stop. Safe to call even if disconnected (no-ops)."""
    _send("STOP")


def clear_fault():
    """Call this once the app has safely handled a fall/edge/obstacle
    event (e.g. after checking the robot is clear again). No-ops if we're
    not currently connected - fault will need clearing again once we are."""
    if not _connected.is_set():
        print("[motor_link] Not connected - fault will remain set until reconnected.")
        return
    _fault_event.clear()
    _send("CLEAR_FAULT")


def is_faulted():
    return _fault_event.is_set()