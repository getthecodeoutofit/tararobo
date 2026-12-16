# import os
# import sys
# import time
# import threading
# import queue
# import wave
# import tempfile
# import subprocess

# import numpy as np
# import pygame
# import speech_recognition as sr

# from tts_utils import speak_live
# from llm import ask_llm
# from display import display_manager
# from eyes import eye_manager
# from gpiozero import Button

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # ---------------------------------------------------------------------------
# # Config
# # ---------------------------------------------------------------------------
# GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# GREETING_TEXT = (
#     "Hi....,I am Tara. Welcome to TCS.... "
#     "We have a lot of exciting things happening here. "
#     "I am here to make your visit seamless.... "
#     "How can I help you"
# )

# MIC_SAMPLE_RATE = 48000
# MIC_CHANNELS = 2
# RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# MAX_CONVERSATION_TURNS = 100
# MAX_LISTEN_RETRIES = 3
# REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # Pause between the end of one conversation and the start of the next
# # greeting, so it isn't relentless when nobody actually responds.
# POST_CONVERSATION_PAUSE = 5.0

# BUTTON_PIN = 21                 # short press: mute/unmute mic. long press: sleep/wake.
# LONG_PRESS_THRESHOLD = 1.5      # seconds

# TRIGGER_BUTTON_PIN = 12         # manual "person detected" trigger

# # ---------------------------------------------------------------------------
# # Conversation state machine - the single source of truth for BOTH displays.
# # Every call to set_state() automatically updates eye_manager too, so you
# # never have to remember to update the OLED separately.
# # ---------------------------------------------------------------------------
# STATE_IDLE = "idle"
# STATE_GREETING = "greeting"
# STATE_LISTENING = "listening"
# STATE_THINKING = "thinking"
# STATE_SPEAKING = "speaking"
# STATE_CONFUSED = "confused"

# state_lock = threading.Lock()
# current_state = STATE_IDLE
# transcript_queue = queue.Queue()

# _stop_event = threading.Event()

# system_paused = threading.Event()   # long-press toggles this (sleep/idle mode)
# mic_muted = threading.Event()       # short-press toggles this
# trigger_event = threading.Event()   # set by the person-detector trigger button
# _press_start_time = None


# def set_state(new_state):
#     global current_state
#     with state_lock:
#         if current_state != new_state:
#             print(f"[state] {current_state} -> {new_state}")
#             current_state = new_state
#     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# def get_state():
#     with state_lock:
#         return current_state


# # ---------------------------------------------------------------------------
# # Button handling
# # ---------------------------------------------------------------------------
# button = Button(BUTTON_PIN, bounce_time=0.2)
# trigger_button = Button(TRIGGER_BUTTON_PIN, bounce_time=0.2)


# def _on_button_pressed():
#     global _press_start_time
#     print("[button] Pressed (pin 21)")
#     _press_start_time = time.time()


# def _on_button_released():
#     global _press_start_time
#     print("[button] Released (pin 21)")
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None
#     print(f"[button] Press duration: {duration:.2f}s")

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             print("[button] Ignored short press - system is paused.")
#             return
#         _toggle_mic_muted()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         mic_muted.clear()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         mic_muted.set()
#         display_manager.turn_off()
#         eye_manager.set_expression("happy")


# def _toggle_mic_muted():
#     if mic_muted.is_set():
#         mic_muted.clear()
#         print("[button] Mic ON")
#         if not system_paused.is_set():
#             display_manager.show_chat()
#     else:
#         mic_muted.set()
#         print("[button] Mic OFF")


# def _on_trigger_button_pressed():
#     print(f"[button2] Trigger button pressed (pin 12). Current state: {get_state()}")
#     if system_paused.is_set():
#         print("[button2] System paused - ignoring trigger.")
#         return
#     trigger_event.set()


# button.when_pressed = _on_button_pressed
# button.when_released = _on_button_released
# trigger_button.when_pressed = _on_trigger_button_pressed


# # ---------------------------------------------------------------------------
# # Audio: greeting playback + word-by-word screen sync
# # ---------------------------------------------------------------------------
# def play_greeting_and_wait():
#     set_state(STATE_GREETING)

#     greeting_active = threading.Event()
#     greeting_active.set()

#     def _speak():
#         if os.path.exists(GREETING_AUDIO):
#             pygame.mixer.music.load(GREETING_AUDIO)
#             pygame.mixer.music.play()
#             while pygame.mixer.music.get_busy():
#                 time.sleep(0.05)
#         else:
#             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
#             speak_live(GREETING_TEXT, rate=165)
#         greeting_active.clear()

#     speak_thread = threading.Thread(target=_speak, daemon=True)
#     speak_thread.start()

#     display_manager.show_greeting(
#         GREETING_TEXT,
#         is_active=lambda: greeting_active.is_set(),
#     )

#     speak_thread.join()


# # ---------------------------------------------------------------------------
# # Speech-to-text
# # ---------------------------------------------------------------------------
# recognizer = sr.Recognizer()


# def _record_until_silence():
#     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
#     temp.close()

#     cmd = [
#         "arecord",
#         "-D", "plughw:2,0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

#     while proc.poll() is None:
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         stderr_output = proc.stderr.read().decode(errors="replace").strip()
#         print(f"[mic] Recording failed (arecord exit {proc.returncode}): {stderr_output}")
#         return None

#     with wave.open(temp.name, "rb") as wf:
#         frames = wf.readframes(wf.getnframes())
#         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

#     os.remove(temp.name)
#     return audio.astype(np.int32)


# def _save_and_extract_clean_16bit_mono(recording):
#     with wave.open(RAW_MIC_FILE, "wb") as wf:
#         wf.setnchannels(MIC_CHANNELS)
#         wf.setsampwidth(4)
#         wf.setframerate(MIC_SAMPLE_RATE)
#         wf.writeframes(recording.tobytes())

#     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
#     best_channel = int(np.argmax(levels))
#     if levels[best_channel] < 50:
#         return False

#     channel_data = recording[:, best_channel].astype(np.float64)
#     peak = np.abs(channel_data).max()
#     if peak == 0:
#         return False
#     normalized = channel_data / peak * 32000
#     scaled = normalized.astype(np.int16)

#     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
#         wf_out.setnchannels(1)
#         wf_out.setsampwidth(2)
#         wf_out.setframerate(MIC_SAMPLE_RATE)
#         wf_out.writeframes(scaled.tobytes())
#     return True


# def listen_and_transcribe():
#     if mic_muted.is_set() or system_paused.is_set():
#         print("[mic] Muted/paused - skipping listen.")
#         time.sleep(0.3)
#         return None
#     recording = _record_until_silence()
#     if recording is None:
#         print("[mic] No speech detected within the wait window.")
#         return None
#     if not _save_and_extract_clean_16bit_mono(recording):
#         print("[mic] No usable signal detected - check wiring/connection.")
#         return None
#     with sr.AudioFile(CLEAN_MIC_FILE) as source:
#         audio = recognizer.record(source)
#     try:
#         return recognizer.recognize_google(audio)
#     except sr.UnknownValueError:
#         print("[mic] Heard something, but couldn't understand it.")
#         return None
#     except sr.RequestError as e:
#         print(f"[mic] Speech API error (check internet): {e}")
#         return None


# def listen_with_retries():
#     while mic_muted.is_set():
#         if system_paused.is_set():
#             return None
#         time.sleep(0.2)

#     heard = listen_and_transcribe()
#     if heard:
#         return heard
#     if system_paused.is_set():
#         return None

#     attempt = 0
#     while not heard and attempt < MAX_LISTEN_RETRIES:
#         if mic_muted.is_set() or system_paused.is_set():
#             break
#         attempt += 1
#         print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#         set_state(STATE_CONFUSED)
#         speak_text(REPROMPT_TEXT)
#         if system_paused.is_set():
#             return None
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         heard = listen_and_transcribe()

#     return heard


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Conversation: greeting -> (listen -> think -> speak) repeated.
# # Fully stationary, no buttons, no camera - runs continuously.
# # ---------------------------------------------------------------------------
# def run_conversation():
#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         print("[mic] Listening...")
#         heard = listen_with_retries()

#         if not heard:
#             if system_paused.is_set():
#                 print("[mic] Paused mid-conversation - ending silently.")
#                 break
#             print("[mic] Still nothing heard after retries - ending conversation.")
#             set_state(STATE_CONFUSED)
#             display_manager.set_status("")
#             speak_text(GIVE_UP_TEXT)
#             display_manager.add_message("bot", GIVE_UP_TEXT)
#             time.sleep(1.0)
#             break

#         display_manager.add_message("user", heard)
#         display_manager.set_status("")

#         set_state(STATE_THINKING)
#         display_manager.set_status("thinking")
#         reply = process_query(heard, conversation_history)
#         transcript_queue.put((heard, reply))

#         display_manager.add_message("bot", reply)
#         display_manager.set_status("speaking")
#         set_state(STATE_SPEAKING)
#         speak_text(reply)
#         display_manager.set_status("")
#         turns += 1

#         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
#             print("[mic] Goodbye phrase detected - ending conversation.")
#             break

#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def main_loop():
#     print("Ready. Press the trigger button (GPIO 12) to start a conversation. "
#           "Short-press GPIO 21 to mute/unmute mic. Long-press GPIO 21 to sleep/wake. "
#           "Ctrl+C to quit.")
#     while not _stop_event.is_set():
#         trigger_event.wait(timeout=0.2)
#         if _stop_event.is_set():
#             break
#         if not trigger_event.is_set():
#             continue
#         trigger_event.clear()

#         if system_paused.is_set():
#             print("[main] Trigger ignored - system is paused.")
#             continue

#         run_conversation()
#         if _stop_event.is_set():
#             break
#         trigger_event.clear()  # ignore any trigger presses that landed mid-conversation
#         print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before ready for next trigger.")
#         time.sleep(POST_CONVERSATION_PAUSE)


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     try:
#         main_loop()
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         _stop_event.set()
#         display_manager.stop()
#         eye_manager.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()
# import os
# import sys
# import time
# import threading
# import queue
# import wave
# import tempfile
# import subprocess

# import numpy as np
# import pygame
# import speech_recognition as sr

# from tts_utils import speak_live
# from llm import ask_llm
# from display import display_manager
# from eyes import eye_manager
# from gpiozero import Button

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # ---------------------------------------------------------------------------
# # Config
# # ---------------------------------------------------------------------------
# GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# GREETING_TEXT = (
#     "Hi....,I am Tara. Welcome to TCS.... "
#     "We have a lot of exciting things happening here. "
#     "I am here to make your visit seamless.... "
#     "How can I help you"
# )

# MIC_SAMPLE_RATE = 48000
# MIC_CHANNELS = 2
# RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# MAX_CONVERSATION_TURNS = 100
# MAX_LISTEN_RETRIES = 3
# REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # Pause between the end of one conversation and the start of the next
# # greeting, so it isn't relentless when nobody actually responds.
# POST_CONVERSATION_PAUSE = 5.0

# TRIGGER_BUTTON_PIN = 12         # short press: trigger conversation. long press: sleep/wake.
# LONG_PRESS_THRESHOLD = 1.5      # seconds

# # ---------------------------------------------------------------------------
# # Conversation state machine - the single source of truth for BOTH displays.
# # Every call to set_state() automatically updates eye_manager too, so you
# # never have to remember to update the OLED separately.
# # ---------------------------------------------------------------------------
# STATE_IDLE = "idle"
# STATE_GREETING = "greeting"
# STATE_LISTENING = "listening"
# STATE_THINKING = "thinking"
# STATE_SPEAKING = "speaking"
# STATE_CONFUSED = "confused"

# state_lock = threading.Lock()
# current_state = STATE_IDLE
# transcript_queue = queue.Queue()

# _stop_event = threading.Event()

# system_paused = threading.Event()   # long-press toggles this (sleep/idle mode)
# trigger_event = threading.Event()   # set by short press - "person detected" trigger
# _press_start_time = None


# def set_state(new_state):
#     global current_state
#     with state_lock:
#         if current_state != new_state:
#             print(f"[state] {current_state} -> {new_state}")
#             current_state = new_state
#     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# def get_state():
#     with state_lock:
#         return current_state


# # ---------------------------------------------------------------------------
# # Button handling - single button on GPIO 12.
# # Short press: trigger a conversation ("person detected").
# # Long press:  toggle sleep (idle/off) <-> awake.
# # ---------------------------------------------------------------------------
# trigger_button = Button(TRIGGER_BUTTON_PIN, bounce_time=0.2)


# def _on_trigger_button_pressed():
#     global _press_start_time
#     print("[button] Pressed (pin 12)")
#     _press_start_time = time.time()


# def _on_trigger_button_released():
#     global _press_start_time
#     print("[button] Released (pin 12)")
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None
#     print(f"[button] Press duration: {duration:.2f}s")

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             print("[button] Ignored short press - system is paused (long-press to wake).")
#             return
#         print(f"[button] Trigger set. Current state: {get_state()}")
#         trigger_event.set()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         trigger_event.clear()
#         display_manager.turn_off()
#         eye_manager.set_expression("happy")


# trigger_button.when_pressed = _on_trigger_button_pressed
# trigger_button.when_released = _on_trigger_button_released


# # ---------------------------------------------------------------------------
# # Audio: greeting playback + word-by-word screen sync
# # ---------------------------------------------------------------------------
# def play_greeting_and_wait():
#     set_state(STATE_GREETING)

#     greeting_active = threading.Event()
#     greeting_active.set()

#     def _speak():
#         if os.path.exists(GREETING_AUDIO):
#             pygame.mixer.music.load(GREETING_AUDIO)
#             pygame.mixer.music.play()
#             while pygame.mixer.music.get_busy():
#                 time.sleep(0.05)
#         else:
#             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
#             speak_live(GREETING_TEXT, rate=165)
#         greeting_active.clear()

#     speak_thread = threading.Thread(target=_speak, daemon=True)
#     speak_thread.start()

#     display_manager.show_greeting(
#         GREETING_TEXT,
#         is_active=lambda: greeting_active.is_set(),
#     )

#     speak_thread.join()


# # ---------------------------------------------------------------------------
# # Speech-to-text
# # ---------------------------------------------------------------------------
# recognizer = sr.Recognizer()


# def _record_until_silence():
#     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
#     temp.close()

#     cmd = [
#         "arecord",
#         "-D", "plughw:2,0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

#     while proc.poll() is None:
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         stderr_output = proc.stderr.read().decode(errors="replace").strip()
#         print(f"[mic] Recording failed (arecord exit {proc.returncode}): {stderr_output}")
#         return None

#     with wave.open(temp.name, "rb") as wf:
#         frames = wf.readframes(wf.getnframes())
#         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

#     os.remove(temp.name)
#     return audio.astype(np.int32)


# def _save_and_extract_clean_16bit_mono(recording):
#     with wave.open(RAW_MIC_FILE, "wb") as wf:
#         wf.setnchannels(MIC_CHANNELS)
#         wf.setsampwidth(4)
#         wf.setframerate(MIC_SAMPLE_RATE)
#         wf.writeframes(recording.tobytes())

#     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
#     best_channel = int(np.argmax(levels))
#     if levels[best_channel] < 50:
#         return False

#     channel_data = recording[:, best_channel].astype(np.float64)
#     peak = np.abs(channel_data).max()
#     if peak == 0:
#         return False
#     normalized = channel_data / peak * 32000
#     scaled = normalized.astype(np.int16)

#     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
#         wf_out.setnchannels(1)
#         wf_out.setsampwidth(2)
#         wf_out.setframerate(MIC_SAMPLE_RATE)
#         wf_out.writeframes(scaled.tobytes())
#     return True


# def listen_and_transcribe():
#     if system_paused.is_set():
#         print("[mic] Paused - skipping listen.")
#         time.sleep(0.3)
#         return None
#     recording = _record_until_silence()
#     if recording is None:
#         print("[mic] No speech detected within the wait window.")
#         return None
#     if not _save_and_extract_clean_16bit_mono(recording):
#         print("[mic] No usable signal detected - check wiring/connection.")
#         return None
#     with sr.AudioFile(CLEAN_MIC_FILE) as source:
#         audio = recognizer.record(source)
#     try:
#         return recognizer.recognize_google(audio)
#     except sr.UnknownValueError:
#         print("[mic] Heard something, but couldn't understand it.")
#         return None
#     except sr.RequestError as e:
#         print(f"[mic] Speech API error (check internet): {e}")
#         return None


# def listen_with_retries():
#     heard = listen_and_transcribe()
#     if heard:
#         return heard
#     if system_paused.is_set():
#         return None

#     attempt = 0
#     while not heard and attempt < MAX_LISTEN_RETRIES:
#         if system_paused.is_set():
#             break
#         attempt += 1
#         print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#         set_state(STATE_CONFUSED)
#         speak_text(REPROMPT_TEXT)
#         if system_paused.is_set():
#             return None
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         heard = listen_and_transcribe()

#     return heard


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Conversation: greeting -> (listen -> think -> speak) repeated.
# # Fully stationary, no buttons, no camera - runs continuously.
# # ---------------------------------------------------------------------------
# def run_conversation():
#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         print("[mic] Listening...")
#         heard = listen_with_retries()

#         if not heard:
#             if system_paused.is_set():
#                 print("[mic] Paused mid-conversation - ending silently.")
#                 break
#             print("[mic] Still nothing heard after retries - ending conversation.")
#             set_state(STATE_CONFUSED)
#             display_manager.set_status("")
#             speak_text(GIVE_UP_TEXT)
#             display_manager.add_message("bot", GIVE_UP_TEXT)
#             time.sleep(1.0)
#             break

#         display_manager.add_message("user", heard)
#         display_manager.set_status("")

#         set_state(STATE_THINKING)
#         display_manager.set_status("thinking")
#         reply = process_query(heard, conversation_history)
#         transcript_queue.put((heard, reply))

#         display_manager.add_message("bot", reply)
#         display_manager.set_status("speaking")
#         set_state(STATE_SPEAKING)
#         speak_text(reply)
#         display_manager.set_status("")
#         turns += 1

#         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
#             print("[mic] Goodbye phrase detected - ending conversation.")
#             break

#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def main_loop():
#     print("Ready. Short-press GPIO 12 to trigger a conversation. "
#           "Long-press GPIO 12 to sleep/wake. Ctrl+C to quit.")
#     while not _stop_event.is_set():
#         trigger_event.wait(timeout=0.2)
#         if _stop_event.is_set():
#             break
#         if not trigger_event.is_set():
#             continue
#         trigger_event.clear()

#         if system_paused.is_set():
#             print("[main] Trigger ignored - system is paused.")
#             continue

#         run_conversation()
#         if _stop_event.is_set():
#             break
#         trigger_event.clear()  # ignore any trigger presses that landed mid-conversation
#         print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before ready for next trigger.")
#         time.sleep(POST_CONVERSATION_PAUSE)


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     try:
#         main_loop()
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         _stop_event.set()
#         display_manager.stop()
#         eye_manager.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()
# import os
# import sys
# import time
# import threading
# import queue
# import wave
# import tempfile
# import subprocess

# import numpy as np
# import pygame
# import speech_recognition as sr

# from tts_utils import speak_live
# from llm import ask_llm
# from display import display_manager
# from eyes import eye_manager
# from gpiozero import Button
# import person_detector

# BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # ---------------------------------------------------------------------------
# # Config
# # ---------------------------------------------------------------------------
# GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# GREETING_TEXT = (
#     "Hi....,I am Tara. Welcome to TCS.... "
#     "We have a lot of exciting things happening here. "
#     "I am here to make your visit seamless.... "
#     "How can I help you"
# )

# MIC_SAMPLE_RATE = 48000
# MIC_CHANNELS = 2
# RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# MAX_CONVERSATION_TURNS = 100
# MAX_LISTEN_RETRIES = 3
# REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # Pause between the end of one conversation and the start of the next
# # greeting, so it isn't relentless when nobody actually responds.
# POST_CONVERSATION_PAUSE = 5.0

# # If nothing has been heard for this long AND the camera no longer sees a
# # person, the conversation gives up quietly and returns to idle.
# NO_ACTIVITY_TIMEOUT = 5.0
# PRESENCE_POLL_INTERVAL = 0.2  # how often main_loop checks the camera for a new visitor

# TRIGGER_BUTTON_PIN = 12         # short press: trigger conversation. long press: sleep/wake.
# LONG_PRESS_THRESHOLD = 1.5      # seconds

# # ---------------------------------------------------------------------------
# # Conversation state machine - the single source of truth for BOTH displays.
# # Every call to set_state() automatically updates eye_manager too, so you
# # never have to remember to update the OLED separately.
# # ---------------------------------------------------------------------------
# STATE_IDLE = "idle"
# STATE_GREETING = "greeting"
# STATE_LISTENING = "listening"
# STATE_THINKING = "thinking"
# STATE_SPEAKING = "speaking"
# STATE_CONFUSED = "confused"

# state_lock = threading.Lock()
# current_state = STATE_IDLE
# transcript_queue = queue.Queue()

# _stop_event = threading.Event()

# system_paused = threading.Event()   # long-press toggles this (sleep/idle mode)
# trigger_event = threading.Event()   # set by short press - "person detected" trigger
# _press_start_time = None


# def set_state(new_state):
#     global current_state
#     with state_lock:
#         if current_state != new_state:
#             print(f"[state] {current_state} -> {new_state}")
#             current_state = new_state
#     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# def get_state():
#     with state_lock:
#         return current_state


# # ---------------------------------------------------------------------------
# # Button handling - single button on GPIO 12.
# # Short press: trigger a conversation ("person detected").
# # Long press:  toggle sleep (idle/off) <-> awake.
# # ---------------------------------------------------------------------------
# trigger_button = Button(TRIGGER_BUTTON_PIN, bounce_time=0.2)


# def _on_trigger_button_pressed():
#     global _press_start_time
#     print("[button] Pressed (pin 12)")
#     _press_start_time = time.time()


# def _on_trigger_button_released():
#     global _press_start_time
#     print("[button] Released (pin 12)")
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None
#     print(f"[button] Press duration: {duration:.2f}s")

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             print("[button] Ignored short press - system is paused (long-press to wake).")
#             return
#         print(f"[button] Trigger set. Current state: {get_state()}")
#         trigger_event.set()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         trigger_event.clear()
#         display_manager.turn_off()
#         eye_manager.set_expression("happy")


# trigger_button.when_pressed = _on_trigger_button_pressed
# trigger_button.when_released = _on_trigger_button_released


# # ---------------------------------------------------------------------------
# # Audio: greeting playback + word-by-word screen sync
# # ---------------------------------------------------------------------------
# def play_greeting_and_wait():
#     set_state(STATE_GREETING)

#     greeting_active = threading.Event()
#     greeting_active.set()

#     def _speak():
#         if os.path.exists(GREETING_AUDIO):
#             pygame.mixer.music.load(GREETING_AUDIO)
#             pygame.mixer.music.play()
#             while pygame.mixer.music.get_busy():
#                 time.sleep(0.05)
#         else:
#             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
#             speak_live(GREETING_TEXT, rate=165)
#         greeting_active.clear()

#     speak_thread = threading.Thread(target=_speak, daemon=True)
#     speak_thread.start()

#     display_manager.show_greeting(
#         GREETING_TEXT,
#         is_active=lambda: greeting_active.is_set(),
#     )

#     speak_thread.join()


# # ---------------------------------------------------------------------------
# # Speech-to-text
# # ---------------------------------------------------------------------------
# recognizer = sr.Recognizer()


# def _record_until_silence():
#     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
#     temp.close()

#     cmd = [
#         "arecord",
#         "-D", "plughw:CARD=sndrpigooglevoi,DEV=0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

#     while proc.poll() is None:
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         stderr_output = proc.stderr.read().decode(errors="replace").strip()
#         print(f"[mic] Recording failed (arecord exit {proc.returncode}): {stderr_output}")
#         return None

#     with wave.open(temp.name, "rb") as wf:
#         frames = wf.readframes(wf.getnframes())
#         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

#     os.remove(temp.name)
#     return audio.astype(np.int32)


# def _save_and_extract_clean_16bit_mono(recording):
#     with wave.open(RAW_MIC_FILE, "wb") as wf:
#         wf.setnchannels(MIC_CHANNELS)
#         wf.setsampwidth(4)
#         wf.setframerate(MIC_SAMPLE_RATE)
#         wf.writeframes(recording.tobytes())

#     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
#     best_channel = int(np.argmax(levels))
#     if levels[best_channel] < 50:
#         return False

#     channel_data = recording[:, best_channel].astype(np.float64)
#     peak = np.abs(channel_data).max()
#     if peak == 0:
#         return False
#     normalized = channel_data / peak * 32000
#     scaled = normalized.astype(np.int16)

#     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
#         wf_out.setnchannels(1)
#         wf_out.setsampwidth(2)
#         wf_out.setframerate(MIC_SAMPLE_RATE)
#         wf_out.writeframes(scaled.tobytes())
#     return True


# def listen_and_transcribe():
#     if system_paused.is_set():
#         print("[mic] Paused - skipping listen.")
#         time.sleep(0.3)
#         return None
#     recording = _record_until_silence()
#     if recording is None:
#         print("[mic] No speech detected within the wait window.")
#         return None
#     if not _save_and_extract_clean_16bit_mono(recording):
#         print("[mic] No usable signal detected - check wiring/connection.")
#         return None
#     with sr.AudioFile(CLEAN_MIC_FILE) as source:
#         audio = recognizer.record(source)
#     try:
#         return recognizer.recognize_google(audio)
#     except sr.UnknownValueError:
#         print("[mic] Heard something, but couldn't understand it.")
#         return None
#     except sr.RequestError as e:
#         print(f"[mic] Speech API error (check internet): {e}")
#         return None


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Conversation: greeting -> (listen -> think -> speak) repeated.
# # Fully stationary, no buttons, no camera - runs continuously.
# # ---------------------------------------------------------------------------
# def run_conversation():
#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     last_activity_time = time.time()
#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")
#         print("[mic] Listening...")
#         heard = listen_and_transcribe()

#         if heard:
#             last_activity_time = time.time()
#             display_manager.add_message("user", heard)
#             display_manager.set_status("")

#             set_state(STATE_THINKING)
#             display_manager.set_status("thinking")
#             reply = process_query(heard, conversation_history)
#             transcript_queue.put((heard, reply))

#             display_manager.add_message("bot", reply)
#             display_manager.set_status("speaking")
#             set_state(STATE_SPEAKING)
#             speak_text(reply)
#             display_manager.set_status("")
#             turns += 1

#             if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
#                 print("[mic] Goodbye phrase detected - ending conversation.")
#                 break
#             continue

#         if system_paused.is_set():
#             print("[mic] Paused mid-conversation - ending silently.")
#             break

#         # Nothing heard this cycle - decide whether to give up or reprompt.
#         idle_seconds = time.time() - last_activity_time
#         person_here = (
#             person_detector.is_person_present()
#             if getattr(person_detector, "camera_available", True)
#             else True  # no camera to check - fall back to the old behavior
#         )

#         if idle_seconds >= NO_ACTIVITY_TIMEOUT and not person_here:
#             print(f"[mic] No activity for {idle_seconds:.1f}s and no person in frame - "
#                   f"returning to idle quietly.")
#             break

#         print("[mic] Didn't catch that - re-prompting.")
#         set_state(STATE_CONFUSED)
#         speak_text(REPROMPT_TEXT)
#         if system_paused.is_set():
#             break
#         set_state(STATE_LISTENING)
#         display_manager.set_status("listening")

#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def main_loop():
#     print("Ready. Short-press GPIO 12 to trigger a conversation, or step into "
#           "camera view. Long-press GPIO 12 to sleep/wake. Ctrl+C to quit.")

#     person_was_present = False

#     while not _stop_event.is_set():
#         trigger_event.wait(timeout=PRESENCE_POLL_INTERVAL)

#         if _stop_event.is_set():
#             break

#         manual_trigger = trigger_event.is_set()

#         camera_trigger = False
#         if getattr(person_detector, "camera_available", True):
#             present = person_detector.is_person_present()
#             if present and not person_was_present:
#                 camera_trigger = True
#             person_was_present = present

#         if not (manual_trigger or camera_trigger):
#             continue

#         trigger_event.clear()

#         if system_paused.is_set():
#             print("[main] Trigger ignored - system is paused.")
#             continue

#         if camera_trigger:
#             print("[main] Person detected by camera - starting conversation.")

#         run_conversation()
#         if _stop_event.is_set():
#             break

#         trigger_event.clear()  # ignore any trigger presses that landed mid-conversation
#         person_was_present = (
#             person_detector.is_person_present()
#             if getattr(person_detector, "camera_available", True)
#             else False
#         )
#         print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before ready for next trigger.")
#         time.sleep(POST_CONVERSATION_PAUSE)


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()

#     try:
#         person_detector.start()
#     except Exception as e:
#         print(f"[main] person_detector failed to start (no camera?): {e}")
#         person_detector.camera_available = False

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     try:
#         main_loop()
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         _stop_event.set()
#         try:
#             person_detector.stop()
#         except Exception as e:
#             print(f"[main] person_detector.stop() error (ignored): {e}")
#         display_manager.stop()
#         eye_manager.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()
import os
import sys

# The installed tara.service starts this file. Hand off before importing
# hardware drivers so only the current kiosk opens the camera, LCD and audio.
if __name__ == "__main__" and sys.platform == "linux":
    from pathlib import Path

    groups = Path("/proc/self/cgroup").read_text().splitlines()
    if any(group.endswith("/tara.service") for group in groups):
        player = Path(__file__).resolve().with_name("display.py")
        print("[tara.service] Starting the LCD, Logitech detector and AUX assistant.", flush=True)
        os.execv(sys.executable, [sys.executable, "-u", str(player)])

import time
import threading
import queue
import wave
import tempfile
import subprocess

import numpy as np
import pygame
import speech_recognition as sr

from tts_utils import speak_live
from llm import ask_llm
from display import display_manager
from eyes import eye_manager
from gpiozero import Button
import person_detector

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
GREETING_TEXT = (
    "Hi....,I am Tara. Welcome to TCS.... "
    "We have a lot of exciting things happening here. "
    "I am here to make your visit seamless.... "
    "How can I help you"
)

MIC_SAMPLE_RATE = 48000
MIC_CHANNELS = 2
RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
MAX_CONVERSATION_TURNS = 100
MAX_LISTEN_RETRIES = 3
REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# Pause between the end of one conversation and the start of the next
# greeting, so it isn't relentless when nobody actually responds.
POST_CONVERSATION_PAUSE = 5.0

# If nothing has been heard for this long AND the camera no longer sees a
# person, the conversation gives up quietly and returns to idle.
NO_ACTIVITY_TIMEOUT = 5.0
PRESENCE_POLL_INTERVAL = 0.2  # how often main_loop checks the camera for a new visitor

TRIGGER_BUTTON_PIN = 12         # short press: trigger conversation. long press: sleep/wake.
LONG_PRESS_THRESHOLD = 1.5      # seconds

# ---------------------------------------------------------------------------
# Conversation state machine - the single source of truth for BOTH displays.
# Every call to set_state() automatically updates eye_manager too, so you
# never have to remember to update the OLED separately.
# ---------------------------------------------------------------------------
STATE_IDLE = "idle"
STATE_GREETING = "greeting"
STATE_LISTENING = "listening"
STATE_THINKING = "thinking"
STATE_SPEAKING = "speaking"
STATE_CONFUSED = "confused"

state_lock = threading.Lock()
current_state = STATE_IDLE
transcript_queue = queue.Queue()

_stop_event = threading.Event()

system_paused = threading.Event()   # long-press toggles this (sleep/idle mode)
trigger_event = threading.Event()   # set by short press - "person detected" trigger
_press_start_time = None


def set_state(new_state):
    global current_state
    with state_lock:
        if current_state != new_state:
            print(f"[state] {current_state} -> {new_state}")
            current_state = new_state
    eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


def get_state():
    with state_lock:
        return current_state


# ---------------------------------------------------------------------------
# Button handling - single button on GPIO 12.
# Short press: trigger a conversation ("person detected").
# Long press:  toggle sleep (idle/off) <-> awake.
# ---------------------------------------------------------------------------
trigger_button = Button(TRIGGER_BUTTON_PIN, bounce_time=0.2)


def _on_trigger_button_pressed():
    global _press_start_time
    print("[button] Pressed (pin 12)")
    _press_start_time = time.time()


def _on_trigger_button_released():
    global _press_start_time
    print("[button] Released (pin 12)")
    if _press_start_time is None:
        return
    duration = time.time() - _press_start_time
    _press_start_time = None
    print(f"[button] Press duration: {duration:.2f}s")

    if duration >= LONG_PRESS_THRESHOLD:
        _toggle_system_paused()
    else:
        if system_paused.is_set():
            print("[button] Ignored short press - system is paused (long-press to wake).")
            return
        print(f"[button] Trigger set. Current state: {get_state()}")
        trigger_event.set()


def _toggle_system_paused():
    if system_paused.is_set():
        # ---- WAKING UP ----
        print("[button] Long press - WAKING UP")
        system_paused.clear()
        display_manager.turn_on()
        eye_manager.set_expression("idle")
        set_state(STATE_IDLE)
        display_manager.show_idle()
    else:
        # ---- GOING TO SLEEP ----
        print("[button] Long press - SLEEPING (idle mode)")
        system_paused.set()
        trigger_event.clear()
        display_manager.turn_off()
        eye_manager.set_expression("happy")


trigger_button.when_pressed = _on_trigger_button_pressed
trigger_button.when_released = _on_trigger_button_released


# ---------------------------------------------------------------------------
# Audio: greeting playback + word-by-word screen sync
# ---------------------------------------------------------------------------
def play_greeting_and_wait():
    set_state(STATE_GREETING)

    greeting_active = threading.Event()
    greeting_active.set()

    def _speak():
        if os.path.exists(GREETING_AUDIO):
            pygame.mixer.music.load(GREETING_AUDIO)
            pygame.mixer.music.play()
            while pygame.mixer.music.get_busy():
                time.sleep(0.05)
        else:
            print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
            speak_live(GREETING_TEXT, rate=165)
        greeting_active.clear()

    speak_thread = threading.Thread(target=_speak, daemon=True)
    speak_thread.start()

    display_manager.show_greeting(
        GREETING_TEXT,
        is_active=lambda: greeting_active.is_set(),
    )

    speak_thread.join()


# ---------------------------------------------------------------------------
# Speech-to-text
# ---------------------------------------------------------------------------
recognizer = sr.Recognizer()


def _record_until_silence():
    temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
    temp.close()

    cmd = [
        "arecord",
        "-D", "plughw:CARD=sndrpigooglevoi,DEV=0",
        "-f", "S16_LE",
        "-r", "48000",
        "-c", "2",
        "-d", "8",
        temp.name,
    ]

    print("[mic] Recording using ALSA...")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)

    while proc.poll() is None:
        time.sleep(0.1)

    if proc.returncode != 0:
        stderr_output = proc.stderr.read().decode(errors="replace").strip()
        print(f"[mic] Recording failed (arecord exit {proc.returncode}): {stderr_output}")
        return None

    with wave.open(temp.name, "rb") as wf:
        frames = wf.readframes(wf.getnframes())
        audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

    os.remove(temp.name)
    return audio.astype(np.int32)


def _save_and_extract_clean_16bit_mono(recording):
    with wave.open(RAW_MIC_FILE, "wb") as wf:
        wf.setnchannels(MIC_CHANNELS)
        wf.setsampwidth(4)
        wf.setframerate(MIC_SAMPLE_RATE)
        wf.writeframes(recording.tobytes())

    levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
    best_channel = int(np.argmax(levels))
    print(f"[mic] Channel levels: {levels} (threshold 50, using channel {best_channel})")
    if levels[best_channel] < 50:
        return False

    channel_data = recording[:, best_channel].astype(np.float64)
    peak = np.abs(channel_data).max()
    if peak == 0:
        return False
    normalized = channel_data / peak * 32000
    scaled = normalized.astype(np.int16)

    with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
        wf_out.setnchannels(1)
        wf_out.setsampwidth(2)
        wf_out.setframerate(MIC_SAMPLE_RATE)
        wf_out.writeframes(scaled.tobytes())
    return True


def listen_and_transcribe():
    if system_paused.is_set():
        print("[mic] Paused - skipping listen.")
        time.sleep(0.3)
        return None
    recording = _record_until_silence()
    if recording is None:
        print("[mic] No speech detected within the wait window.")
        return None
    if not _save_and_extract_clean_16bit_mono(recording):
        print("[mic] No usable signal detected - check wiring/connection.")
        return None
    with sr.AudioFile(CLEAN_MIC_FILE) as source:
        audio = recognizer.record(source)
    try:
        return recognizer.recognize_google(audio)
    except sr.UnknownValueError:
        print("[mic] Heard something, but couldn't understand it.")
        return None
    except sr.RequestError as e:
        print(f"[mic] Speech API error (check internet): {e}")
        return None


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Conversation: greeting -> (listen -> think -> speak) repeated.
# Fully stationary, no buttons, no camera - runs continuously.
# ---------------------------------------------------------------------------
def run_conversation():
    display_manager.clear_messages()
    play_greeting_and_wait()

    display_manager.show_chat()
    conversation_history = []

    last_activity_time = time.time()
    turns = 0
    while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")
        print("[mic] Listening...")
        heard = listen_and_transcribe()

        if heard:
            last_activity_time = time.time()
            display_manager.add_message("user", heard)
            display_manager.set_status("")

            set_state(STATE_THINKING)
            display_manager.set_status("thinking")
            reply = process_query(heard, conversation_history)
            transcript_queue.put((heard, reply))

            display_manager.add_message("bot", reply)
            display_manager.set_status("speaking")
            set_state(STATE_SPEAKING)
            speak_text(reply)
            display_manager.set_status("")
            turns += 1

            if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
                print("[mic] Goodbye phrase detected - ending conversation.")
                break
            continue

        if system_paused.is_set():
            print("[mic] Paused mid-conversation - ending silently.")
            break

        # Nothing heard this cycle - decide whether to give up or reprompt.
        idle_seconds = time.time() - last_activity_time
        person_here = (
            person_detector.is_person_present()
            if getattr(person_detector, "camera_available", True)
            else True  # no camera to check - fall back to the old behavior
        )

        if idle_seconds >= NO_ACTIVITY_TIMEOUT and not person_here:
            print(f"[mic] No activity for {idle_seconds:.1f}s and no person in frame - "
                  f"returning to idle quietly.")
            break

        print("[mic] Didn't catch that - re-prompting.")
        set_state(STATE_CONFUSED)
        speak_text(REPROMPT_TEXT)
        if system_paused.is_set():
            break
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")

    set_state(STATE_IDLE)
    if not system_paused.is_set():
        display_manager.show_idle()


def main_loop():
    print("Ready. Short-press GPIO 12 to trigger a conversation, or step into "
          "camera view. Long-press GPIO 12 to sleep/wake. Ctrl+C to quit.")

    person_was_present = False

    while not _stop_event.is_set():
        trigger_event.wait(timeout=PRESENCE_POLL_INTERVAL)

        if _stop_event.is_set():
            break

        manual_trigger = trigger_event.is_set()

        camera_trigger = False
        if getattr(person_detector, "camera_available", True):
            present = person_detector.is_person_present()
            if present and not person_was_present:
                camera_trigger = True
            person_was_present = present

        if not (manual_trigger or camera_trigger):
            continue

        trigger_event.clear()

        if system_paused.is_set():
            print("[main] Trigger ignored - system is paused.")
            continue

        if camera_trigger:
            print("[main] Person detected by camera - starting conversation.")

        run_conversation()
        if _stop_event.is_set():
            break

        trigger_event.clear()  # ignore any trigger presses that landed mid-conversation
        person_was_present = (
            person_detector.is_person_present()
            if getattr(person_detector, "camera_available", True)
            else False
        )
        print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before ready for next trigger.")
        time.sleep(POST_CONVERSATION_PAUSE)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()

    try:
        person_detector.start()
    except Exception as e:
        print(f"[main] person_detector failed to start (no camera?): {e}")
        person_detector.camera_available = False

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    try:
        main_loop()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        _stop_event.set()
        try:
            person_detector.stop()
        except Exception as e:
            print(f"[main] person_detector.stop() error (ignored): {e}")
        display_manager.stop()
        eye_manager.stop()
        pygame.quit()
        # sys.exit(0)


if __name__ == "__main__":
    main()