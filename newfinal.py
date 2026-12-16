# # # import os
# # # import sys
# # # import time
# # # import threading
# # # import queue
# # # import wave
# # # import tempfile
# # # import subprocess

# # # import numpy as np
# # # import pygame
# # # import speech_recognition as sr

# # # from tts_utils import speak_live
# # # from llm import ask_llm
# # # from display import display_manager
# # # from eyes import eye_manager
# # # import motor_link
# # # import person_detector
# # # from gpiozero import Button

# # # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # # ---------------------------------------------------------------------------
# # # # Config
# # # # ---------------------------------------------------------------------------
# # # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # # GREETING_TEXT = (
# # #     "Hi....,I am Tara. Welcome to TCS.... "
# # #     "We have a lot of exciting things happening here. "
# # #     "I am here to make your visit seamless.... "
# # #     "How can I help you"
# # # )

# # # MIC_SAMPLE_RATE = 48000
# # # MIC_CHANNELS = 2
# # # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # # MAX_CONVERSATION_TURNS = 100
# # # MAX_LISTEN_RETRIES = 3
# # # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # # PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera

# # # # ---------------------------------------------------------------------------
# # # # Conversation state machine - the single source of truth for BOTH displays.
# # # # Every call to set_state() automatically updates eye_manager too, so you
# # # # never have to remember to update the OLED separately.
# # # # ---------------------------------------------------------------------------
# # # STATE_IDLE = "idle"
# # # STATE_GREETING = "greeting"
# # # STATE_LISTENING = "listening"
# # # STATE_THINKING = "thinking"
# # # STATE_SPEAKING = "speaking"
# # # STATE_CONFUSED = "confused"

# # # state_lock = threading.Lock()
# # # current_state = STATE_IDLE
# # # transcript_queue = queue.Queue()
# # # conversation_active_event = threading.Event()

# # # BUTTON_PIN = 21
# # # LONG_PRESS_THRESHOLD = 1.5  # seconds

# # # button = Button(BUTTON_PIN, bounce_time=0.05)

# # # VISITOR_BUTTON_PIN = 12
# # # visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# # # system_paused = threading.Event()   # long-press toggles this
# # # mic_muted = threading.Event()       # short-press toggles this
# # # _press_start_time = None


# # # def set_state(new_state):
# # #     global current_state
# # #     with state_lock:
# # #         if current_state != new_state:
# # #             print(f"[state] {current_state} -> {new_state}")
# # #             current_state = new_state
# # #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # # def get_state():
# # #     with state_lock:
# # #         return current_state


# # # # ---------------------------------------------------------------------------
# # # # Safety: ultrasonic fall/edge detection callback
# # # # ---------------------------------------------------------------------------
# # # def _on_fall_detected(reason):
# # #     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
# # #     # The Arduino has already stopped the motors itself; this just makes
# # #     # the rest of the app (display/mic/conversation) stand down too.
# # #     system_paused.set()
# # #     mic_muted.set()
# # #     display_manager.turn_off()
# # #     eye_manager.set_expression("confused")


# # # motor_link.on_fall_detected = _on_fall_detected


# # # # ---------------------------------------------------------------------------
# # # # Button handling
# # # # ---------------------------------------------------------------------------
# # # def _on_button_pressed():
# # #     global _press_start_time
# # #     _press_start_time = time.time()


# # # def _on_button_released():
# # #     global _press_start_time
# # #     if _press_start_time is None:
# # #         return
# # #     duration = time.time() - _press_start_time
# # #     _press_start_time = None

# # #     if duration >= LONG_PRESS_THRESHOLD:
# # #         _toggle_system_paused()
# # #     else:
# # #         if system_paused.is_set():
# # #             return
# # #         _toggle_mic_muted()


# # # def _toggle_system_paused():
# # #     if system_paused.is_set():
# # #         # ---- WAKING UP ----
# # #         # Just clear the pause and return to idle. Do NOT start a
# # #         # conversation directly here - presence_watch_loop (camera) or
# # #         # the visitor button will call trigger_interaction() once
# # #         # someone is actually detected in frame. This is what makes
# # #         # camera detection work again after a sleep/wake cycle instead
# # #         # of the greeting firing blind.
# # #         print("[button] Long press - WAKING UP")
# # #         system_paused.clear()
# # #         mic_muted.clear()
# # #         motor_link.clear_fault()
# # #         display_manager.turn_on()
# # #         eye_manager.set_expression("idle")
# # #         set_state(STATE_IDLE)
# # #         display_manager.show_idle()
# # #     else:
# # #         # ---- GOING TO SLEEP ----
# # #         print("[button] Long press - SLEEPING (idle mode)")
# # #         system_paused.set()
# # #         mic_muted.set()
# # #         display_manager.turn_off()          # TFT fully off
# # #         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# # # def _toggle_mic_muted():
# # #     if mic_muted.is_set():
# # #         mic_muted.clear()
# # #         print("[button] Mic ON")
# # #         if not system_paused.is_set():
# # #             display_manager.show_chat()
# # #     else:
# # #         mic_muted.set()
# # #         print("[button] Mic OFF")


# # # def _on_visitor_button_pressed():
# # #     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
# # #     trigger_interaction()


# # # button.when_pressed = _on_button_pressed
# # # button.when_released = _on_button_released
# # # visitor_button.when_pressed = _on_visitor_button_pressed

# # # # ---------------------------------------------------------------------------
# # # # Audio: greeting playback + word-by-word screen sync
# # # # ---------------------------------------------------------------------------
# # # def play_greeting_and_wait():
# # #     """Speaks the greeting while the TFT reveals it word-by-word and the
# # #     OLED shows happy eyes (set via set_state above), then both switch
# # #     to the chat/idle-listening look once finished."""
# # #     set_state(STATE_GREETING)

# # #     greeting_active = threading.Event()
# # #     greeting_active.set()

# # #     def _speak():
# # #         if os.path.exists(GREETING_AUDIO):
# # #             pygame.mixer.music.load(GREETING_AUDIO)
# # #             pygame.mixer.music.play()
# # #             while pygame.mixer.music.get_busy():
# # #                 time.sleep(0.05)
# # #         else:
# # #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# # #             speak_live(GREETING_TEXT, rate=165)
# # #         greeting_active.clear()

# # #     speak_thread = threading.Thread(target=_speak, daemon=True)
# # #     speak_thread.start()

# # #     # Reveal text on screen in sync with the speech; stops early if the
# # #     # speech thread finishes first (is_active checks greeting_active).
# # #     display_manager.show_greeting(
# # #         GREETING_TEXT,
# # #         is_active=lambda: greeting_active.is_set(),
# # #     )

# # #     speak_thread.join()


# # # # ---------------------------------------------------------------------------
# # # # Speech-to-text (unchanged from your ALSA-based recorder)
# # # # ---------------------------------------------------------------------------
# # # recognizer = sr.Recognizer()


# # # def _record_until_silence():
# # #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# # #     temp.close()

# # #     cmd = [
# # #         "arecord",
# # #         "-D", "plughw:3,0",
# # #         "-f", "S16_LE",
# # #         "-r", "48000",
# # #         "-c", "2",
# # #         "-d", "8",
# # #         temp.name,
# # #     ]

# # #     print("[mic] Recording using ALSA...")
# # #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# # #     while proc.poll() is None:
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             proc.terminate()
# # #             proc.wait()
# # #             time.sleep(0.4)
# # #             print("[mic] Recording cut short - mic muted/paused.")
# # #             return None
# # #         time.sleep(0.1)

# # #     if proc.returncode != 0:
# # #         print("[mic] Recording failed.")
# # #         return None

# # #     with wave.open(temp.name, "rb") as wf:
# # #         frames = wf.readframes(wf.getnframes())
# # #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# # #     os.remove(temp.name)
# # #     return audio.astype(np.int32)


# # # def _save_and_extract_clean_16bit_mono(recording):
# # #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# # #         wf.setnchannels(MIC_CHANNELS)
# # #         wf.setsampwidth(4)
# # #         wf.setframerate(MIC_SAMPLE_RATE)
# # #         wf.writeframes(recording.tobytes())

# # #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# # #     best_channel = int(np.argmax(levels))
# # #     if levels[best_channel] < 50:
# # #         return False

# # #     channel_data = recording[:, best_channel].astype(np.float64)
# # #     peak = np.abs(channel_data).max()
# # #     if peak == 0:
# # #         return False
# # #     normalized = channel_data / peak * 32000
# # #     scaled = normalized.astype(np.int16)

# # #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# # #         wf_out.setnchannels(1)
# # #         wf_out.setsampwidth(2)
# # #         wf_out.setframerate(MIC_SAMPLE_RATE)
# # #         wf_out.writeframes(scaled.tobytes())
# # #     return True


# # # def listen_and_transcribe():
# # #     if mic_muted.is_set():
# # #         print("[mic] Muted - skipping listen.")
# # #         time.sleep(0.3)
# # #         return None
# # #     recording = _record_until_silence()
# # #     if recording is None:
# # #         print("[mic] No speech detected within the wait window.")
# # #         return None
# # #     if not _save_and_extract_clean_16bit_mono(recording):
# # #         print("[mic] No usable signal detected - check wiring/connection.")
# # #         return None
# # #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# # #         audio = recognizer.record(source)
# # #     try:
# # #         return recognizer.recognize_google(audio)
# # #     except sr.UnknownValueError:
# # #         print("[mic] Heard something, but couldn't understand it.")
# # #         return None
# # #     except sr.RequestError as e:
# # #         print(f"[mic] Speech API error (check internet): {e}")
# # #         return None


# # # def listen_with_retries():
# # #     while True:
# # #         # Wait silently while muted — not a failure, not an attempt
# # #         while mic_muted.is_set():
# # #             if system_paused.is_set():
# # #                 return None
# # #             time.sleep(0.2)

# # #         heard = listen_and_transcribe()
# # #         if heard:
# # #             return heard

# # #         # Got muted mid-record (or paused) — go back to silent waiting, don't count as a failure
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue

# # #         # Genuine "didn't understand" — normal retry+reprompt flow
# # #         attempt = 0
# # #         while not heard and attempt < MAX_LISTEN_RETRIES:
# # #             if mic_muted.is_set() or system_paused.is_set():
# # #                 break
# # #             attempt += 1
# # #             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# # #             set_state(STATE_CONFUSED)
# # #             speak_text(REPROMPT_TEXT)
# # #             if system_paused.is_set():
# # #                 return None
# # #             set_state(STATE_LISTENING)

# # #             display_manager.set_status("listening")
# # #             heard = listen_and_transcribe()

# # #         if heard:
# # #             return heard
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue   # muted during retries — wait silently, don't give up

# # #         return None    # genuinely gave up, mute/pause never involved


# # # def speak_text(text):
# # #     speak_live(text, rate=165)


# # # def process_query(text, history):
# # #     print(f"[Visitor]: {text}")
# # #     reply = ask_llm(text, history=history)
# # #     print(f"[Tara]: {reply}")
# # #     return reply


# # # # ---------------------------------------------------------------------------
# # # # Interaction worker: approach -> greeting -> (listen -> think -> speak)
# # # # repeated -> retreat
# # # # ---------------------------------------------------------------------------
# # # def interaction_worker():
# # #     conversation_active_event.set()

# # #     # Only physically approach if a person is actually there right now and
# # #     # the robot isn't in a safety fault state.
# # #     if person_detector.is_person_present() and not motor_link.is_faulted():
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("approaching")
# # #         moved = motor_link.move_forward(wait=True, timeout=7.0)
# # #         if not moved:
# # #             # Fault fired mid-move (fall/edge detected) - bail out cleanly.
# # #             print("[interaction] Aborting - fault during approach.")
# # #             conversation_active_event.clear()
# # #             set_state(STATE_IDLE)
# # #             return

# # #     display_manager.clear_messages()
# # #     play_greeting_and_wait()

# # #     display_manager.show_chat()
# # #     conversation_history = []

# # #     turns = 0
# # #     while turns < MAX_CONVERSATION_TURNS:
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("listening")
# # #         print("[mic] Listening...")
# # #         heard = listen_with_retries()

# # #         if not heard:
# # #             if system_paused.is_set():
# # #                 print("[mic] Paused mid-conversation - ending silently.")
# # #                 break
# # #             print("[mic] Still nothing heard after retries - ending conversation.")
# # #             set_state(STATE_CONFUSED)
# # #             display_manager.set_status("")
# # #             speak_text(GIVE_UP_TEXT)
# # #             display_manager.add_message("bot", GIVE_UP_TEXT)
# # #             time.sleep(1.0)
# # #             break

# # #         display_manager.add_message("user", heard)
# # #         display_manager.set_status("")

# # #         set_state(STATE_THINKING)
# # #         display_manager.set_status("thinking")
# # #         reply = process_query(heard, conversation_history)
# # #         transcript_queue.put((heard, reply))

# # #         display_manager.add_message("bot", reply)
# # #         display_manager.set_status("speaking")
# # #         set_state(STATE_SPEAKING)
# # #         speak_text(reply)
# # #         display_manager.set_status("")
# # #         turns += 1

# # #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# # #             print("[mic] Goodbye phrase detected - ending conversation.")
# # #             break

# # #     conversation_active_event.clear()
# # #     set_state(STATE_IDLE)
# # #     if not system_paused.is_set():
# # #         display_manager.show_idle()
# # #         # Conversation is over - retreat back to the resting position,
# # #         # unless a fault happened along the way.
# # #         if not motor_link.is_faulted():
# # #             motor_link.move_backward(wait=True, timeout=7.0)


# # # def trigger_interaction():
# # #     if system_paused.is_set():
# # #         print("[button] System is paused - ignoring visitor trigger.")
# # #         return
# # #     if get_state() != STATE_IDLE:
# # #         return
# # #     threading.Thread(target=interaction_worker, daemon=True).start()


# # # # ---------------------------------------------------------------------------
# # # # Camera presence watch: auto-triggers a conversation whenever the camera
# # # # sees someone and the robot is idle and not paused. This is what makes
# # # # detection "just work" continuously, including right after a wake-up,
# # # # since this loop never stops running once main() starts it.
# # # # ---------------------------------------------------------------------------
# # # def presence_watch_loop():
# # #     while True:
# # #         if (not system_paused.is_set()
# # #                 and get_state() == STATE_IDLE
# # #                 and person_detector.is_person_present()):
# # #             trigger_interaction()
# # #         time.sleep(PRESENCE_POLL_INTERVAL)


# # # # ---------------------------------------------------------------------------
# # # # Idle wait: blocks the main thread. All real work happens on the
# # # # gpiozero button callbacks and the background threads (presence watch,
# # # # motor link reader). The ultrasonic sensor is used for fall/edge safety,
# # # # not as the visitor-detection trigger - that's the camera's job.
# # # # ---------------------------------------------------------------------------
# # # def idle_wait_loop():
# # #     print("Ready. Press the visitor button, or just stand in view of the camera. "
# # #           "Long-press the control button to sleep/wake.")
# # #     from signal import pause
# # #     pause()


# # # # ---------------------------------------------------------------------------
# # # # Main
# # # # ---------------------------------------------------------------------------
# # # def main():
# # #     pygame.mixer.init()
# # #     motor_link.start()
# # #     person_detector.start()

# # #     display_manager.start()
# # #     display_manager.show_idle()

# # #     eye_manager.start()
# # #     eye_manager.set_expression("idle")

# # #     threading.Thread(target=presence_watch_loop, daemon=True).start()

# # #     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
# # #     try:
# # #         idle_wait_loop()  # blocks main thread
# # #     except KeyboardInterrupt:
# # #         print("\nStopped.")
# # #     finally:
# # #         display_manager.stop()
# # #         eye_manager.stop()
# # #         person_detector.stop()
# # #         motor_link.stop()
# # #         pygame.quit()
# # #         sys.exit(0)


# # # if __name__ == "__main__":
# # #     main()



# # # import os
# # # import sys
# # # import time
# # # import threading
# # # import queue
# # # import wave
# # # import tempfile
# # # import subprocess

# # # import numpy as np
# # # import pygame
# # # import speech_recognition as sr

# # # from tts_utils import speak_live
# # # from llm import ask_llm
# # # from display import display_manager
# # # from eyes import eye_manager
# # # import motor_link
# # # import person_detector
# # # from gpiozero import Button

# # # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # # ---------------------------------------------------------------------------
# # # # Config
# # # # ---------------------------------------------------------------------------
# # # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # # GREETING_TEXT = (
# # #     "Hi....,I am Tara. Welcome to TCS.... "
# # #     "We have a lot of exciting things happening here. "
# # #     "I am here to make your visit seamless.... "
# # #     "How can I help you"
# # # )

# # # MIC_SAMPLE_RATE = 48000
# # # MIC_CHANNELS = 2
# # # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # # MAX_CONVERSATION_TURNS = 100
# # # MAX_LISTEN_RETRIES = 3
# # # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # # PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera

# # # # ---------------------------------------------------------------------------
# # # # Conversation state machine - the single source of truth for BOTH displays.
# # # # Every call to set_state() automatically updates eye_manager too, so you
# # # # never have to remember to update the OLED separately.
# # # # ---------------------------------------------------------------------------
# # # STATE_IDLE = "idle"
# # # STATE_GREETING = "greeting"
# # # STATE_LISTENING = "listening"
# # # STATE_THINKING = "thinking"
# # # STATE_SPEAKING = "speaking"
# # # STATE_CONFUSED = "confused"

# # # state_lock = threading.Lock()
# # # current_state = STATE_IDLE
# # # transcript_queue = queue.Queue()
# # # conversation_active_event = threading.Event()

# # # BUTTON_PIN = 21
# # # LONG_PRESS_THRESHOLD = 1.5  # seconds

# # # button = Button(BUTTON_PIN, bounce_time=0.05)

# # # VISITOR_BUTTON_PIN = 12
# # # visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# # # system_paused = threading.Event()   # long-press toggles this
# # # mic_muted = threading.Event()       # short-press toggles this
# # # _press_start_time = None


# # # def set_state(new_state):
# # #     global current_state
# # #     with state_lock:
# # #         if current_state != new_state:
# # #             print(f"[state] {current_state} -> {new_state}")
# # #             current_state = new_state
# # #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # # def get_state():
# # #     with state_lock:
# # #         return current_state


# # # # ---------------------------------------------------------------------------
# # # # Safety: ultrasonic fall/edge detection callback
# # # # ---------------------------------------------------------------------------
# # # def _on_fall_detected(reason):
# # #     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
# # #     # The Arduino has already stopped the motors itself; this just makes
# # #     # the rest of the app (display/mic/conversation) stand down too.
# # #     system_paused.set()
# # #     mic_muted.set()
# # #     display_manager.turn_off()
# # #     eye_manager.set_expression("confused")


# # # motor_link.on_fall_detected = _on_fall_detected


# # # # ---------------------------------------------------------------------------
# # # # Button handling
# # # # ---------------------------------------------------------------------------
# # # def _on_button_pressed():
# # #     global _press_start_time
# # #     _press_start_time = time.time()


# # # def _on_button_released():
# # #     global _press_start_time
# # #     if _press_start_time is None:
# # #         return
# # #     duration = time.time() - _press_start_time
# # #     _press_start_time = None

# # #     if duration >= LONG_PRESS_THRESHOLD:
# # #         _toggle_system_paused()
# # #     else:
# # #         if system_paused.is_set():
# # #             return
# # #         _toggle_mic_muted()


# # # def _toggle_system_paused():
# # #     if system_paused.is_set():
# # #         # ---- WAKING UP ----
# # #         # Just clear the pause and return to idle. Do NOT start a
# # #         # conversation directly here - presence_watch_loop (camera) or
# # #         # the visitor button will call trigger_interaction() once
# # #         # someone is actually detected in frame. This is what makes
# # #         # camera detection work again after a sleep/wake cycle instead
# # #         # of the greeting firing blind.
# # #         print("[button] Long press - WAKING UP")
# # #         system_paused.clear()
# # #         mic_muted.clear()
# # #         motor_link.clear_fault()
# # #         display_manager.turn_on()
# # #         eye_manager.set_expression("idle")
# # #         set_state(STATE_IDLE)
# # #         display_manager.show_idle()
# # #     else:
# # #         # ---- GOING TO SLEEP ----
# # #         print("[button] Long press - SLEEPING (idle mode)")
# # #         system_paused.set()
# # #         mic_muted.set()
# # #         display_manager.turn_off()          # TFT fully off
# # #         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# # # def _toggle_mic_muted():
# # #     if mic_muted.is_set():
# # #         mic_muted.clear()
# # #         print("[button] Mic ON")
# # #         if not system_paused.is_set():
# # #             display_manager.show_chat()
# # #     else:
# # #         mic_muted.set()
# # #         print("[button] Mic OFF")


# # # def _on_visitor_button_pressed():
# # #     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
# # #     trigger_interaction(with_wiggle=True)


# # # button.when_pressed = _on_button_pressed
# # # button.when_released = _on_button_released
# # # visitor_button.when_pressed = _on_visitor_button_pressed

# # # # ---------------------------------------------------------------------------
# # # # Audio: greeting playback + word-by-word screen sync
# # # # ---------------------------------------------------------------------------
# # # def play_greeting_and_wait(with_wiggle=False):
# # #     """Speaks the greeting while the TFT reveals it word-by-word and the
# # #     OLED shows happy eyes (set via set_state above), then both switch
# # #     to the chat/idle-listening look once finished.

# # #     If with_wiggle=True, starts the continuous motor wiggle right before
# # #     the greeting begins and stops it right after the greeting finishes,
# # #     so the wiggle and the greeting run simultaneously and end together."""
# # #     set_state(STATE_GREETING)

# # #     if with_wiggle:
# # #         motor_link.wiggle_start()

# # #     greeting_active = threading.Event()
# # #     greeting_active.set()

# # #     def _speak():
# # #         if os.path.exists(GREETING_AUDIO):
# # #             pygame.mixer.music.load(GREETING_AUDIO)
# # #             pygame.mixer.music.play()
# # #             while pygame.mixer.music.get_busy():
# # #                 time.sleep(0.05)
# # #         else:
# # #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# # #             speak_live(GREETING_TEXT, rate=165)
# # #         greeting_active.clear()

# # #     speak_thread = threading.Thread(target=_speak, daemon=True)
# # #     speak_thread.start()

# # #     # Reveal text on screen in sync with the speech; stops early if the
# # #     # speech thread finishes first (is_active checks greeting_active).
# # #     display_manager.show_greeting(
# # #         GREETING_TEXT,
# # #         is_active=lambda: greeting_active.is_set(),
# # #     )

# # #     speak_thread.join()

# # #     if with_wiggle:
# # #         motor_link.wiggle_stop()


# # # # ---------------------------------------------------------------------------
# # # # Speech-to-text (unchanged from your ALSA-based recorder)
# # # # ---------------------------------------------------------------------------
# # # recognizer = sr.Recognizer()


# # # def _record_until_silence():
# # #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# # #     temp.close()

# # #     cmd = [
# # #         "arecord",
# # #         "-D", "plughw:3,0",
# # #         "-f", "S16_LE",
# # #         "-r", "48000",
# # #         "-c", "2",
# # #         "-d", "8",
# # #         temp.name,
# # #     ]

# # #     print("[mic] Recording using ALSA...")
# # #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# # #     while proc.poll() is None:
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             proc.terminate()
# # #             proc.wait()
# # #             time.sleep(0.4)
# # #             print("[mic] Recording cut short - mic muted/paused.")
# # #             return None
# # #         time.sleep(0.1)

# # #     if proc.returncode != 0:
# # #         print("[mic] Recording failed.")
# # #         return None

# # #     with wave.open(temp.name, "rb") as wf:
# # #         frames = wf.readframes(wf.getnframes())
# # #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# # #     os.remove(temp.name)
# # #     return audio.astype(np.int32)


# # # def _save_and_extract_clean_16bit_mono(recording):
# # #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# # #         wf.setnchannels(MIC_CHANNELS)
# # #         wf.setsampwidth(4)
# # #         wf.setframerate(MIC_SAMPLE_RATE)
# # #         wf.writeframes(recording.tobytes())

# # #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# # #     best_channel = int(np.argmax(levels))
# # #     if levels[best_channel] < 50:
# # #         return False

# # #     channel_data = recording[:, best_channel].astype(np.float64)
# # #     peak = np.abs(channel_data).max()
# # #     if peak == 0:
# # #         return False
# # #     normalized = channel_data / peak * 32000
# # #     scaled = normalized.astype(np.int16)

# # #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# # #         wf_out.setnchannels(1)
# # #         wf_out.setsampwidth(2)
# # #         wf_out.setframerate(MIC_SAMPLE_RATE)
# # #         wf_out.writeframes(scaled.tobytes())
# # #     return True


# # # def listen_and_transcribe():
# # #     if mic_muted.is_set():
# # #         print("[mic] Muted - skipping listen.")
# # #         time.sleep(0.3)
# # #         return None
# # #     recording = _record_until_silence()
# # #     if recording is None:
# # #         print("[mic] No speech detected within the wait window.")
# # #         return None
# # #     if not _save_and_extract_clean_16bit_mono(recording):
# # #         print("[mic] No usable signal detected - check wiring/connection.")
# # #         return None
# # #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# # #         audio = recognizer.record(source)
# # #     try:
# # #         return recognizer.recognize_google(audio)
# # #     except sr.UnknownValueError:
# # #         print("[mic] Heard something, but couldn't understand it.")
# # #         return None
# # #     except sr.RequestError as e:
# # #         print(f"[mic] Speech API error (check internet): {e}")
# # #         return None


# # # def listen_with_retries():
# # #     while True:
# # #         # Wait silently while muted — not a failure, not an attempt
# # #         while mic_muted.is_set():
# # #             if system_paused.is_set():
# # #                 return None
# # #             time.sleep(0.2)

# # #         heard = listen_and_transcribe()
# # #         if heard:
# # #             return heard

# # #         # Got muted mid-record (or paused) — go back to silent waiting, don't count as a failure
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue

# # #         # Genuine "didn't understand" — normal retry+reprompt flow
# # #         attempt = 0
# # #         while not heard and attempt < MAX_LISTEN_RETRIES:
# # #             if mic_muted.is_set() or system_paused.is_set():
# # #                 break
# # #             attempt += 1
# # #             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# # #             set_state(STATE_CONFUSED)
# # #             speak_text(REPROMPT_TEXT)
# # #             if system_paused.is_set():
# # #                 return None
# # #             set_state(STATE_LISTENING)

# # #             display_manager.set_status("listening")
# # #             heard = listen_and_transcribe()

# # #         if heard:
# # #             return heard
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue   # muted during retries — wait silently, don't give up

# # #         return None    # genuinely gave up, mute/pause never involved


# # # def speak_text(text):
# # #     speak_live(text, rate=165)


# # # def process_query(text, history):
# # #     print(f"[Visitor]: {text}")
# # #     reply = ask_llm(text, history=history)
# # #     print(f"[Tara]: {reply}")
# # #     return reply


# # # # ---------------------------------------------------------------------------
# # # # Interaction worker: approach -> greeting -> (listen -> think -> speak)
# # # # repeated -> retreat
# # # # ---------------------------------------------------------------------------
# # # def interaction_worker(with_wiggle=False):
# # #     conversation_active_event.set()

# # #     # Only physically approach if a person is actually there right now and
# # #     # the robot isn't in a safety fault state.
# # #     if person_detector.is_person_present() and not motor_link.is_faulted():
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("approaching")
# # #         moved = motor_link.move_forward(wait=True, timeout=7.0)
# # #         if not moved:
# # #             # Fault fired mid-move (fall/edge detected) - bail out cleanly.
# # #             print("[interaction] Aborting - fault during approach.")
# # #             conversation_active_event.clear()
# # #             set_state(STATE_IDLE)
# # #             return

# # #     display_manager.clear_messages()
# # #     play_greeting_and_wait(with_wiggle=with_wiggle)

# # #     display_manager.show_chat()
# # #     conversation_history = []

# # #     turns = 0
# # #     while turns < MAX_CONVERSATION_TURNS:
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("listening")
# # #         print("[mic] Listening...")
# # #         heard = listen_with_retries()

# # #         if not heard:
# # #             if system_paused.is_set():
# # #                 print("[mic] Paused mid-conversation - ending silently.")
# # #                 break
# # #             print("[mic] Still nothing heard after retries - ending conversation.")
# # #             set_state(STATE_CONFUSED)
# # #             display_manager.set_status("")
# # #             speak_text(GIVE_UP_TEXT)
# # #             display_manager.add_message("bot", GIVE_UP_TEXT)
# # #             time.sleep(1.0)
# # #             break

# # #         display_manager.add_message("user", heard)
# # #         display_manager.set_status("")

# # #         set_state(STATE_THINKING)
# # #         display_manager.set_status("thinking")
# # #         reply = process_query(heard, conversation_history)
# # #         transcript_queue.put((heard, reply))

# # #         display_manager.add_message("bot", reply)
# # #         display_manager.set_status("speaking")
# # #         set_state(STATE_SPEAKING)
# # #         speak_text(reply)
# # #         display_manager.set_status("")
# # #         turns += 1

# # #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# # #             print("[mic] Goodbye phrase detected - ending conversation.")
# # #             break

# # #     conversation_active_event.clear()
# # #     set_state(STATE_IDLE)
# # #     if not system_paused.is_set():
# # #         display_manager.show_idle()
# # #         # Conversation is over - retreat back to the resting position,
# # #         # unless a fault happened along the way.
# # #         if not motor_link.is_faulted():
# # #             motor_link.move_backward(wait=True, timeout=7.0)


# # # def trigger_interaction(with_wiggle=False):
# # #     if system_paused.is_set():
# # #         print("[button] System is paused - ignoring visitor trigger.")
# # #         return
# # #     if get_state() != STATE_IDLE:
# # #         return
# # #     threading.Thread(target=interaction_worker, kwargs={"with_wiggle": with_wiggle}, daemon=True).start()


# # # # ---------------------------------------------------------------------------
# # # # Camera presence watch: auto-triggers a conversation whenever the camera
# # # # sees someone and the robot is idle and not paused. This is what makes
# # # # detection "just work" continuously, including right after a wake-up,
# # # # since this loop never stops running once main() starts it.
# # # #
# # # # NOTE: this intentionally calls trigger_interaction() directly (no
# # # # wiggle) - the wiggle test is only for the manual visitor button.
# # # # ---------------------------------------------------------------------------
# # # def presence_watch_loop():
# # #     while True:
# # #         if (not system_paused.is_set()
# # #                 and get_state() == STATE_IDLE
# # #                 and person_detector.is_person_present()):
# # #             trigger_interaction()
# # #         time.sleep(PRESENCE_POLL_INTERVAL)


# # # # ---------------------------------------------------------------------------
# # # # Idle wait: blocks the main thread. All real work happens on the
# # # # gpiozero button callbacks and the background threads (presence watch,
# # # # motor link reader). The ultrasonic sensor is used for fall/edge safety,
# # # # not as the visitor-detection trigger - that's the camera's job.
# # # # ---------------------------------------------------------------------------
# # # def idle_wait_loop():
# # #     print("Ready. Press the visitor button, or just stand in view of the camera. "
# # #           "Long-press the control button to sleep/wake.")
# # #     from signal import pause
# # #     pause()


# # # # ---------------------------------------------------------------------------
# # # # Main
# # # # ---------------------------------------------------------------------------
# # # def main():
# # #     pygame.mixer.init()
# # #     motor_link.start()
# # #     person_detector.start()

# # #     display_manager.start()
# # #     display_manager.show_idle()

# # #     eye_manager.start()
# # #     eye_manager.set_expression("idle")

# # #     threading.Thread(target=presence_watch_loop, daemon=True).start()

# # #     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
# # #     try:
# # #         idle_wait_loop()  # blocks main thread
# # #     except KeyboardInterrupt:
# # #         print("\nStopped.")
# # #     finally:
# # #         display_manager.stop()
# # #         eye_manager.stop()
# # #         person_detector.stop()
# # #         motor_link.stop()
# # #         pygame.quit()
# # #         sys.exit(0)


# # # if __name__ == "__main__":
# # #     main()

# # # import os
# # # import sys
# # # import time
# # # import threading
# # # import queue
# # # import wave
# # # import tempfile
# # # import subprocess

# # # import numpy as np
# # # import pygame
# # # import speech_recognition as sr

# # # from tts_utils import speak_live
# # # from llm import ask_llm
# # # from display import display_manager
# # # from eyes import eye_manager
# # # import motor_link
# # # import person_detector
# # # from gpiozero import Button

# # # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # # ---------------------------------------------------------------------------
# # # # Config
# # # # ---------------------------------------------------------------------------
# # # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # # GREETING_TEXT = (
# # #     "Hi....,I am Tara. Welcome to TCS.... "
# # #     "We have a lot of exciting things happening here. "
# # #     "I am here to make your visit seamless.... "
# # #     "How can I help you"
# # # )

# # # MIC_SAMPLE_RATE = 48000
# # # MIC_CHANNELS = 2
# # # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # # MAX_CONVERSATION_TURNS = 100
# # # MAX_LISTEN_RETRIES = 3
# # # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # # PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# # # APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while approaching
# # # APPROACH_MAX_DURATION = 15.0  # safety backstop (seconds) in case the sensor never fires

# # # # ---------------------------------------------------------------------------
# # # # Conversation state machine - the single source of truth for BOTH displays.
# # # # Every call to set_state() automatically updates eye_manager too, so you
# # # # never have to remember to update the OLED separately.
# # # # ---------------------------------------------------------------------------
# # # STATE_IDLE = "idle"
# # # STATE_GREETING = "greeting"
# # # STATE_LISTENING = "listening"
# # # STATE_THINKING = "thinking"
# # # STATE_SPEAKING = "speaking"
# # # STATE_CONFUSED = "confused"

# # # state_lock = threading.Lock()
# # # current_state = STATE_IDLE
# # # transcript_queue = queue.Queue()
# # # conversation_active_event = threading.Event()

# # # BUTTON_PIN = 21
# # # LONG_PRESS_THRESHOLD = 1.5  # seconds

# # # button = Button(BUTTON_PIN, bounce_time=0.05)

# # # VISITOR_BUTTON_PIN = 12
# # # visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# # # system_paused = threading.Event()   # long-press toggles this
# # # mic_muted = threading.Event()       # short-press toggles this
# # # _press_start_time = None


# # # def set_state(new_state):
# # #     global current_state
# # #     with state_lock:
# # #         if current_state != new_state:
# # #             print(f"[state] {current_state} -> {new_state}")
# # #             current_state = new_state
# # #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # # def get_state():
# # #     with state_lock:
# # #         return current_state


# # # # ---------------------------------------------------------------------------
# # # # Safety: ultrasonic fall/edge detection callback
# # # # ---------------------------------------------------------------------------
# # # def _on_fall_detected(reason):
# # #     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
# # #     # The Arduino has already stopped the motors itself; this just makes
# # #     # the rest of the app (display/mic/conversation) stand down too.
# # #     system_paused.set()
# # #     mic_muted.set()
# # #     display_manager.turn_off()
# # #     eye_manager.set_expression("confused")


# # # motor_link.on_fall_detected = _on_fall_detected


# # # # ---------------------------------------------------------------------------
# # # # Button handling
# # # # ---------------------------------------------------------------------------
# # # def _on_button_pressed():
# # #     global _press_start_time
# # #     _press_start_time = time.time()


# # # def _on_button_released():
# # #     global _press_start_time
# # #     if _press_start_time is None:
# # #         return
# # #     duration = time.time() - _press_start_time
# # #     _press_start_time = None

# # #     if duration >= LONG_PRESS_THRESHOLD:
# # #         _toggle_system_paused()
# # #     else:
# # #         if system_paused.is_set():
# # #             return
# # #         _toggle_mic_muted()


# # # def _toggle_system_paused():
# # #     if system_paused.is_set():
# # #         # ---- WAKING UP ----
# # #         # Just clear the pause and return to idle. Do NOT start a
# # #         # conversation directly here - presence_watch_loop (camera) or
# # #         # the visitor button will call trigger_interaction() once
# # #         # someone is actually detected in frame. This is what makes
# # #         # camera detection work again after a sleep/wake cycle instead
# # #         # of the greeting firing blind.
# # #         print("[button] Long press - WAKING UP")
# # #         system_paused.clear()
# # #         mic_muted.clear()
# # #         motor_link.clear_fault()
# # #         display_manager.turn_on()
# # #         eye_manager.set_expression("idle")
# # #         set_state(STATE_IDLE)
# # #         display_manager.show_idle()
# # #     else:
# # #         # ---- GOING TO SLEEP ----
# # #         print("[button] Long press - SLEEPING (idle mode)")
# # #         system_paused.set()
# # #         mic_muted.set()
# # #         display_manager.turn_off()          # TFT fully off
# # #         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# # # def _toggle_mic_muted():
# # #     if mic_muted.is_set():
# # #         mic_muted.clear()
# # #         print("[button] Mic ON")
# # #         if not system_paused.is_set():
# # #             display_manager.show_chat()
# # #     else:
# # #         mic_muted.set()
# # #         print("[button] Mic OFF")


# # # def _on_visitor_button_pressed():
# # #     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
# # #     trigger_interaction()


# # # button.when_pressed = _on_button_pressed
# # # button.when_released = _on_button_released
# # # visitor_button.when_pressed = _on_visitor_button_pressed

# # # # ---------------------------------------------------------------------------
# # # # Audio: greeting playback + word-by-word screen sync
# # # # ---------------------------------------------------------------------------
# # # def play_greeting_and_wait():
# # #     """Speaks the greeting while the TFT reveals it word-by-word and the
# # #     OLED shows happy eyes (set via set_state above), then both switch
# # #     to the chat/idle-listening look once finished."""
# # #     set_state(STATE_GREETING)

# # #     greeting_active = threading.Event()
# # #     greeting_active.set()

# # #     def _speak():
# # #         if os.path.exists(GREETING_AUDIO):
# # #             pygame.mixer.music.load(GREETING_AUDIO)
# # #             pygame.mixer.music.play()
# # #             while pygame.mixer.music.get_busy():
# # #                 time.sleep(0.05)
# # #         else:
# # #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# # #             speak_live(GREETING_TEXT, rate=165)
# # #         greeting_active.clear()

# # #     speak_thread = threading.Thread(target=_speak, daemon=True)
# # #     speak_thread.start()

# # #     # Reveal text on screen in sync with the speech; stops early if the
# # #     # speech thread finishes first (is_active checks greeting_active).
# # #     display_manager.show_greeting(
# # #         GREETING_TEXT,
# # #         is_active=lambda: greeting_active.is_set(),
# # #     )

# # #     speak_thread.join()


# # # # ---------------------------------------------------------------------------
# # # # Speech-to-text (unchanged from your ALSA-based recorder)
# # # # ---------------------------------------------------------------------------
# # # recognizer = sr.Recognizer()


# # # def _record_until_silence():
# # #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# # #     temp.close()

# # #     cmd = [
# # #         "arecord",
# # #         "-D", "plughw:3,0",
# # #         "-f", "S16_LE",
# # #         "-r", "48000",
# # #         "-c", "2",
# # #         "-d", "8",
# # #         temp.name,
# # #     ]

# # #     print("[mic] Recording using ALSA...")
# # #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# # #     while proc.poll() is None:
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             proc.terminate()
# # #             proc.wait()
# # #             time.sleep(0.4)
# # #             print("[mic] Recording cut short - mic muted/paused.")
# # #             return None
# # #         time.sleep(0.1)

# # #     if proc.returncode != 0:
# # #         print("[mic] Recording failed.")
# # #         return None

# # #     with wave.open(temp.name, "rb") as wf:
# # #         frames = wf.readframes(wf.getnframes())
# # #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# # #     os.remove(temp.name)
# # #     return audio.astype(np.int32)


# # # def _save_and_extract_clean_16bit_mono(recording):
# # #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# # #         wf.setnchannels(MIC_CHANNELS)
# # #         wf.setsampwidth(4)
# # #         wf.setframerate(MIC_SAMPLE_RATE)
# # #         wf.writeframes(recording.tobytes())

# # #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# # #     best_channel = int(np.argmax(levels))
# # #     if levels[best_channel] < 50:
# # #         return False

# # #     channel_data = recording[:, best_channel].astype(np.float64)
# # #     peak = np.abs(channel_data).max()
# # #     if peak == 0:
# # #         return False
# # #     normalized = channel_data / peak * 32000
# # #     scaled = normalized.astype(np.int16)

# # #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# # #         wf_out.setnchannels(1)
# # #         wf_out.setsampwidth(2)
# # #         wf_out.setframerate(MIC_SAMPLE_RATE)
# # #         wf_out.writeframes(scaled.tobytes())
# # #     return True


# # # def listen_and_transcribe():
# # #     if mic_muted.is_set():
# # #         print("[mic] Muted - skipping listen.")
# # #         time.sleep(0.3)
# # #         return None
# # #     recording = _record_until_silence()
# # #     if recording is None:
# # #         print("[mic] No speech detected within the wait window.")
# # #         return None
# # #     if not _save_and_extract_clean_16bit_mono(recording):
# # #         print("[mic] No usable signal detected - check wiring/connection.")
# # #         return None
# # #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# # #         audio = recognizer.record(source)
# # #     try:
# # #         return recognizer.recognize_google(audio)
# # #     except sr.UnknownValueError:
# # #         print("[mic] Heard something, but couldn't understand it.")
# # #         return None
# # #     except sr.RequestError as e:
# # #         print(f"[mic] Speech API error (check internet): {e}")
# # #         return None


# # # def listen_with_retries():
# # #     while True:
# # #         # Wait silently while muted — not a failure, not an attempt
# # #         while mic_muted.is_set():
# # #             if system_paused.is_set():
# # #                 return None
# # #             time.sleep(0.2)

# # #         heard = listen_and_transcribe()
# # #         if heard:
# # #             return heard

# # #         # Got muted mid-record (or paused) — go back to silent waiting, don't count as a failure
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue

# # #         # Genuine "didn't understand" — normal retry+reprompt flow
# # #         attempt = 0
# # #         while not heard and attempt < MAX_LISTEN_RETRIES:
# # #             if mic_muted.is_set() or system_paused.is_set():
# # #                 break
# # #             attempt += 1
# # #             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# # #             set_state(STATE_CONFUSED)
# # #             speak_text(REPROMPT_TEXT)
# # #             if system_paused.is_set():
# # #                 return None
# # #             set_state(STATE_LISTENING)

# # #             display_manager.set_status("listening")
# # #             heard = listen_and_transcribe()

# # #         if heard:
# # #             return heard
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue   # muted during retries — wait silently, don't give up

# # #         return None    # genuinely gave up, mute/pause never involved


# # # def speak_text(text):
# # #     speak_live(text, rate=165)


# # # def process_query(text, history):
# # #     print(f"[Visitor]: {text}")
# # #     reply = ask_llm(text, history=history)
# # #     print(f"[Tara]: {reply}")
# # #     return reply


# # # # ---------------------------------------------------------------------------
# # # # Approach: drive forward and keep going until the ultrasonic sensor raises
# # # # a fall/edge alert (motor_link sets its fault flag via _on_fall_detected),
# # # # or until a maximum safety timeout elapses as a last-resort backstop.
# # # # ---------------------------------------------------------------------------
# # # def move_forward_until_alert():
# # #     print("[motion] Moving forward until ultrasonic alert...")
# # #     motor_link.move_forward(wait=False)

# # #     start = time.time()
# # #     while not motor_link.is_faulted():
# # #         if time.time() - start > APPROACH_MAX_DURATION:
# # #             print("[motion] Max approach duration reached - stopping as a precaution.")
# # #             break
# # #         time.sleep(APPROACH_POLL_INTERVAL)

# # #     motor_link.send_stop()

# # #     if motor_link.is_faulted():
# # #         print("[motion] Ultrasonic alert triggered - stopped.")
# # #         return False  # signal caller that a fault occurred

# # #     return True


# # # # ---------------------------------------------------------------------------
# # # # Interaction worker: approach -> greeting -> (listen -> think -> speak)
# # # # repeated -> retreat
# # # # ---------------------------------------------------------------------------
# # # def interaction_worker():
# # #     conversation_active_event.set()

# # #     # Only physically approach if a person is actually there right now and
# # #     # the robot isn't in a safety fault state.
# # #     if person_detector.is_person_present() and not motor_link.is_faulted():
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("approaching")
# # #         moved = move_forward_until_alert()
# # #         if not moved:
# # #             # Fault fired mid-move (fall/edge detected) - bail out cleanly.
# # #             print("[interaction] Aborting - fault during approach.")
# # #             conversation_active_event.clear()
# # #             set_state(STATE_IDLE)
# # #             return

# # #     display_manager.clear_messages()
# # #     play_greeting_and_wait()

# # #     display_manager.show_chat()
# # #     conversation_history = []

# # #     turns = 0
# # #     while turns < MAX_CONVERSATION_TURNS:
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("listening")
# # #         print("[mic] Listening...")
# # #         heard = listen_with_retries()

# # #         if not heard:
# # #             if system_paused.is_set():
# # #                 print("[mic] Paused mid-conversation - ending silently.")
# # #                 break
# # #             print("[mic] Still nothing heard after retries - ending conversation.")
# # #             set_state(STATE_CONFUSED)
# # #             display_manager.set_status("")
# # #             speak_text(GIVE_UP_TEXT)
# # #             display_manager.add_message("bot", GIVE_UP_TEXT)
# # #             time.sleep(1.0)
# # #             break

# # #         display_manager.add_message("user", heard)
# # #         display_manager.set_status("")

# # #         set_state(STATE_THINKING)
# # #         display_manager.set_status("thinking")
# # #         reply = process_query(heard, conversation_history)
# # #         transcript_queue.put((heard, reply))

# # #         display_manager.add_message("bot", reply)
# # #         display_manager.set_status("speaking")
# # #         set_state(STATE_SPEAKING)
# # #         speak_text(reply)
# # #         display_manager.set_status("")
# # #         turns += 1

# # #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# # #             print("[mic] Goodbye phrase detected - ending conversation.")
# # #             break

# # #     conversation_active_event.clear()
# # #     set_state(STATE_IDLE)
# # #     if not system_paused.is_set():
# # #         display_manager.show_idle()
# # #         # Conversation is over - retreat back to the resting position,
# # #         # unless a fault happened along the way.
# # #         if not motor_link.is_faulted():
# # #             motor_link.move_backward(wait=True, timeout=7.0)


# # # def trigger_interaction():
# # #     if system_paused.is_set():
# # #         print("[button] System is paused - ignoring visitor trigger.")
# # #         return
# # #     if get_state() != STATE_IDLE:
# # #         return
# # #     threading.Thread(target=interaction_worker, daemon=True).start()


# # # # ---------------------------------------------------------------------------
# # # # Camera presence watch: auto-triggers a conversation whenever the camera
# # # # sees someone and the robot is idle and not paused. This is what makes
# # # # detection "just work" continuously, including right after a wake-up,
# # # # since this loop never stops running once main() starts it.
# # # # ---------------------------------------------------------------------------
# # # def presence_watch_loop():
# # #     while True:
# # #         if (not system_paused.is_set()
# # #                 and get_state() == STATE_IDLE
# # #                 and person_detector.is_person_present()):
# # #             trigger_interaction()
# # #         time.sleep(PRESENCE_POLL_INTERVAL)


# # # # ---------------------------------------------------------------------------
# # # # Idle wait: blocks the main thread. All real work happens on the
# # # # gpiozero button callbacks and the background threads (presence watch,
# # # # motor link reader). The ultrasonic sensor is used for fall/edge safety,
# # # # not as the visitor-detection trigger - that's the camera's job.
# # # # ---------------------------------------------------------------------------
# # # def idle_wait_loop():
# # #     print("Ready. Press the visitor button, or just stand in view of the camera. "
# # #           "Long-press the control button to sleep/wake.")
# # #     from signal import pause
# # #     pause()


# # # # ---------------------------------------------------------------------------
# # # # Main
# # # # ---------------------------------------------------------------------------
# # # def main():
# # #     pygame.mixer.init()
# # #     motor_link.start()
# # #     person_detector.start()

# # #     display_manager.start()
# # #     display_manager.show_idle()

# # #     eye_manager.start()
# # #     eye_manager.set_expression("idle")

# # #     threading.Thread(target=presence_watch_loop, daemon=True).start()

# # #     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
# # #     try:
# # #         idle_wait_loop()  # blocks main thread
# # #     except KeyboardInterrupt:
# # #         print("\nStopped.")
# # #     finally:
# # #         display_manager.stop()
# # #         eye_manager.stop()
# # #         person_detector.stop()
# # #         motor_link.stop()
# # #         pygame.quit()
# # #         sys.exit(0)


# # # if __name__ == "__main__":
# # #     main()




# # # import os
# # # import sys
# # # import time
# # # import threading
# # # import queue
# # # import wave
# # # import tempfile
# # # import subprocess

# # # import numpy as np
# # # import pygame
# # # import speech_recognition as sr

# # # from tts_utils import speak_live
# # # from llm import ask_llm
# # # from display import display_manager
# # # from eyes import eye_manager
# # # import motor_link
# # # import person_detector
# # # from gpiozero import Button

# # # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # # ---------------------------------------------------------------------------
# # # # Config
# # # # ---------------------------------------------------------------------------
# # # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # # GREETING_TEXT = (
# # #     "Hi....,I am Tara. Welcome to TCS.... "
# # #     "We have a lot of exciting things happening here. "
# # #     "I am here to make your visit seamless.... "
# # #     "How can I help you"
# # # )

# # # MIC_SAMPLE_RATE = 48000
# # # MIC_CHANNELS = 2
# # # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # # MAX_CONVERSATION_TURNS = 100
# # # MAX_LISTEN_RETRIES = 3
# # # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # # PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# # # APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving
# # # APPROACH_MAX_DURATION = 15.0  # safety backstop (seconds) in case the sensor never fires

# # # # ---------------------------------------------------------------------------
# # # # Conversation state machine - the single source of truth for BOTH displays.
# # # # Every call to set_state() automatically updates eye_manager too, so you
# # # # never have to remember to update the OLED separately.
# # # # ---------------------------------------------------------------------------
# # # STATE_IDLE = "idle"
# # # STATE_GREETING = "greeting"
# # # STATE_LISTENING = "listening"
# # # STATE_THINKING = "thinking"
# # # STATE_SPEAKING = "speaking"
# # # STATE_CONFUSED = "confused"

# # # state_lock = threading.Lock()
# # # current_state = STATE_IDLE
# # # transcript_queue = queue.Queue()
# # # conversation_active_event = threading.Event()

# # # BUTTON_PIN = 21
# # # LONG_PRESS_THRESHOLD = 1.5  # seconds

# # # button = Button(BUTTON_PIN, bounce_time=0.05)

# # # VISITOR_BUTTON_PIN = 12
# # # visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# # # system_paused = threading.Event()   # long-press toggles this
# # # mic_muted = threading.Event()       # short-press toggles this
# # # _press_start_time = None


# # # def set_state(new_state):
# # #     global current_state
# # #     with state_lock:
# # #         if current_state != new_state:
# # #             print(f"[state] {current_state} -> {new_state}")
# # #             current_state = new_state
# # #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # # def get_state():
# # #     with state_lock:
# # #         return current_state


# # # # ---------------------------------------------------------------------------
# # # # Safety: ultrasonic fall/edge detection callback
# # # # ---------------------------------------------------------------------------
# # # def _on_fall_detected(reason):
# # #     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
# # #     # The Arduino has already stopped the motors itself; this just makes
# # #     # the rest of the app (display/mic/conversation) stand down too.
# # #     system_paused.set()
# # #     mic_muted.set()
# # #     display_manager.turn_off()
# # #     eye_manager.set_expression("confused")


# # # motor_link.on_fall_detected = _on_fall_detected


# # # # ---------------------------------------------------------------------------
# # # # Button handling
# # # # ---------------------------------------------------------------------------
# # # def _on_button_pressed():
# # #     global _press_start_time
# # #     _press_start_time = time.time()


# # # def _on_button_released():
# # #     global _press_start_time
# # #     if _press_start_time is None:
# # #         return
# # #     duration = time.time() - _press_start_time
# # #     _press_start_time = None

# # #     if duration >= LONG_PRESS_THRESHOLD:
# # #         _toggle_system_paused()
# # #     else:
# # #         if system_paused.is_set():
# # #             return
# # #         _toggle_mic_muted()


# # # def _toggle_system_paused():
# # #     if system_paused.is_set():
# # #         # ---- WAKING UP ----
# # #         # Just clear the pause and return to idle. Do NOT start a
# # #         # conversation directly here - presence_watch_loop (camera) or
# # #         # the visitor button will call trigger_interaction() once
# # #         # someone is actually detected in frame. This is what makes
# # #         # camera detection work again after a sleep/wake cycle instead
# # #         # of the greeting firing blind.
# # #         print("[button] Long press - WAKING UP")
# # #         system_paused.clear()
# # #         mic_muted.clear()
# # #         motor_link.clear_fault()
# # #         display_manager.turn_on()
# # #         eye_manager.set_expression("idle")
# # #         set_state(STATE_IDLE)
# # #         display_manager.show_idle()
# # #     else:
# # #         # ---- GOING TO SLEEP ----
# # #         print("[button] Long press - SLEEPING (idle mode)")
# # #         system_paused.set()
# # #         mic_muted.set()
# # #         display_manager.turn_off()          # TFT fully off
# # #         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# # # def _toggle_mic_muted():
# # #     if mic_muted.is_set():
# # #         mic_muted.clear()
# # #         print("[button] Mic ON")
# # #         if not system_paused.is_set():
# # #             display_manager.show_chat()
# # #     else:
# # #         mic_muted.set()
# # #         print("[button] Mic OFF")


# # # def _on_visitor_button_pressed():
# # #     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
# # #     # Push button triggers physical movement (forward, ultrasonic-monitored).
# # #     trigger_interaction(move=True)


# # # button.when_pressed = _on_button_pressed
# # # button.when_released = _on_button_released
# # # visitor_button.when_pressed = _on_visitor_button_pressed

# # # # ---------------------------------------------------------------------------
# # # # Audio: greeting playback + word-by-word screen sync
# # # # ---------------------------------------------------------------------------
# # # def play_greeting_and_wait():
# # #     """Speaks the greeting while the TFT reveals it word-by-word and the
# # #     OLED shows happy eyes (set via set_state above), then both switch
# # #     to the chat/idle-listening look once finished."""
# # #     set_state(STATE_GREETING)

# # #     greeting_active = threading.Event()
# # #     greeting_active.set()

# # #     def _speak():
# # #         if os.path.exists(GREETING_AUDIO):
# # #             pygame.mixer.music.load(GREETING_AUDIO)
# # #             pygame.mixer.music.play()
# # #             while pygame.mixer.music.get_busy():
# # #                 time.sleep(0.05)
# # #         else:
# # #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# # #             speak_live(GREETING_TEXT, rate=165)
# # #         greeting_active.clear()

# # #     speak_thread = threading.Thread(target=_speak, daemon=True)
# # #     speak_thread.start()

# # #     # Reveal text on screen in sync with the speech; stops early if the
# # #     # speech thread finishes first (is_active checks greeting_active).
# # #     display_manager.show_greeting(
# # #         GREETING_TEXT,
# # #         is_active=lambda: greeting_active.is_set(),
# # #     )

# # #     speak_thread.join()


# # # # ---------------------------------------------------------------------------
# # # # Speech-to-text (unchanged from your ALSA-based recorder)
# # # # ---------------------------------------------------------------------------
# # # recognizer = sr.Recognizer()


# # # def _record_until_silence():
# # #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# # #     temp.close()

# # #     cmd = [
# # #         "arecord",
# # #         "-D", "plughw:3,0",
# # #         "-f", "S16_LE",
# # #         "-r", "48000",
# # #         "-c", "2",
# # #         "-d", "8",
# # #         temp.name,
# # #     ]

# # #     print("[mic] Recording using ALSA...")
# # #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# # #     while proc.poll() is None:
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             proc.terminate()
# # #             proc.wait()
# # #             time.sleep(0.4)
# # #             print("[mic] Recording cut short - mic muted/paused.")
# # #             return None
# # #         time.sleep(0.1)

# # #     if proc.returncode != 0:
# # #         print("[mic] Recording failed.")
# # #         return None

# # #     with wave.open(temp.name, "rb") as wf:
# # #         frames = wf.readframes(wf.getnframes())
# # #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# # #     os.remove(temp.name)
# # #     return audio.astype(np.int32)


# # # def _save_and_extract_clean_16bit_mono(recording):
# # #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# # #         wf.setnchannels(MIC_CHANNELS)
# # #         wf.setsampwidth(4)
# # #         wf.setframerate(MIC_SAMPLE_RATE)
# # #         wf.writeframes(recording.tobytes())

# # #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# # #     best_channel = int(np.argmax(levels))
# # #     if levels[best_channel] < 50:
# # #         return False

# # #     channel_data = recording[:, best_channel].astype(np.float64)
# # #     peak = np.abs(channel_data).max()
# # #     if peak == 0:
# # #         return False
# # #     normalized = channel_data / peak * 32000
# # #     scaled = normalized.astype(np.int16)

# # #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# # #         wf_out.setnchannels(1)
# # #         wf_out.setsampwidth(2)
# # #         wf_out.setframerate(MIC_SAMPLE_RATE)
# # #         wf_out.writeframes(scaled.tobytes())
# # #     return True


# # # def listen_and_transcribe():
# # #     if mic_muted.is_set():
# # #         print("[mic] Muted - skipping listen.")
# # #         time.sleep(0.3)
# # #         return None
# # #     recording = _record_until_silence()
# # #     if recording is None:
# # #         print("[mic] No speech detected within the wait window.")
# # #         return None
# # #     if not _save_and_extract_clean_16bit_mono(recording):
# # #         print("[mic] No usable signal detected - check wiring/connection.")
# # #         return None
# # #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# # #         audio = recognizer.record(source)
# # #     try:
# # #         return recognizer.recognize_google(audio)
# # #     except sr.UnknownValueError:
# # #         print("[mic] Heard something, but couldn't understand it.")
# # #         return None
# # #     except sr.RequestError as e:
# # #         print(f"[mic] Speech API error (check internet): {e}")
# # #         return None


# # # def listen_with_retries():
# # #     while True:
# # #         # Wait silently while muted — not a failure, not an attempt
# # #         while mic_muted.is_set():
# # #             if system_paused.is_set():
# # #                 return None
# # #             time.sleep(0.2)

# # #         heard = listen_and_transcribe()
# # #         if heard:
# # #             return heard

# # #         # Got muted mid-record (or paused) — go back to silent waiting, don't count as a failure
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue

# # #         # Genuine "didn't understand" — normal retry+reprompt flow
# # #         attempt = 0
# # #         while not heard and attempt < MAX_LISTEN_RETRIES:
# # #             if mic_muted.is_set() or system_paused.is_set():
# # #                 break
# # #             attempt += 1
# # #             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# # #             set_state(STATE_CONFUSED)
# # #             speak_text(REPROMPT_TEXT)
# # #             if system_paused.is_set():
# # #                 return None
# # #             set_state(STATE_LISTENING)

# # #             display_manager.set_status("listening")
# # #             heard = listen_and_transcribe()

# # #         if heard:
# # #             return heard
# # #         if mic_muted.is_set() or system_paused.is_set():
# # #             continue   # muted during retries — wait silently, don't give up

# # #         return None    # genuinely gave up, mute/pause never involved


# # # def speak_text(text):
# # #     speak_live(text, rate=165)


# # # def process_query(text, history):
# # #     print(f"[Visitor]: {text}")
# # #     reply = ask_llm(text, history=history)
# # #     print(f"[Tara]: {reply}")
# # #     return reply


# # # # ---------------------------------------------------------------------------
# # # # Motion with ultrasonic safety: drive forward and keep going until the
# # # # ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# # # # flag via _on_fall_detected), or until a maximum safety timeout elapses
# # # # as a last-resort backstop. Only used when triggered by the push button.
# # # # ---------------------------------------------------------------------------
# # # def move_forward_until_alert():
# # #     print("[motion] Moving forward until ultrasonic alert...")
# # #     motor_link.move_forward(wait=False)

# # #     start = time.time()
# # #     while not motor_link.is_faulted():
# # #         if time.time() - start > APPROACH_MAX_DURATION:
# # #             print("[motion] Max approach duration reached - stopping as a precaution.")
# # #             break
# # #         time.sleep(APPROACH_POLL_INTERVAL)

# # #     motor_link.send_stop()

# # #     if motor_link.is_faulted():
# # #         print("[motion] Ultrasonic alert triggered - stopped.")
# # #         return False  # signal caller that a fault occurred

# # #     return True


# # # # ---------------------------------------------------------------------------
# # # # Interaction worker: (optionally move forward) -> greeting ->
# # # # (listen -> think -> speak) repeated. No backward retreat - the robot
# # # # stays wherever it ended up.
# # # # ---------------------------------------------------------------------------
# # # def interaction_worker(move=False):
# # #     conversation_active_event.set()

# # #     # Only physically move if this interaction was triggered by the push
# # #     # button (move=True) and the robot isn't already in a safety fault
# # #     # state. Camera-triggered interactions never move - just greet and
# # #     # converse in place.
# # #     if move and not motor_link.is_faulted():
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("approaching")
# # #         moved = move_forward_until_alert()
# # #         if not moved:
# # #             # Fault fired mid-move (fall/edge detected) - bail out cleanly.
# # #             print("[interaction] Aborting - fault during approach.")
# # #             conversation_active_event.clear()
# # #             set_state(STATE_IDLE)
# # #             return

# # #     display_manager.clear_messages()
# # #     play_greeting_and_wait()

# # #     display_manager.show_chat()
# # #     conversation_history = []

# # #     turns = 0
# # #     while turns < MAX_CONVERSATION_TURNS:
# # #         set_state(STATE_LISTENING)
# # #         display_manager.set_status("listening")
# # #         print("[mic] Listening...")
# # #         heard = listen_with_retries()

# # #         if not heard:
# # #             if system_paused.is_set():
# # #                 print("[mic] Paused mid-conversation - ending silently.")
# # #                 break
# # #             print("[mic] Still nothing heard after retries - ending conversation.")
# # #             set_state(STATE_CONFUSED)
# # #             display_manager.set_status("")
# # #             speak_text(GIVE_UP_TEXT)
# # #             display_manager.add_message("bot", GIVE_UP_TEXT)
# # #             time.sleep(1.0)
# # #             break

# # #         display_manager.add_message("user", heard)
# # #         display_manager.set_status("")

# # #         set_state(STATE_THINKING)
# # #         display_manager.set_status("thinking")
# # #         reply = process_query(heard, conversation_history)
# # #         transcript_queue.put((heard, reply))

# # #         display_manager.add_message("bot", reply)
# # #         display_manager.set_status("speaking")
# # #         set_state(STATE_SPEAKING)
# # #         speak_text(reply)
# # #         display_manager.set_status("")
# # #         turns += 1

# # #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# # #             print("[mic] Goodbye phrase detected - ending conversation.")
# # #             break

# # #     conversation_active_event.clear()
# # #     set_state(STATE_IDLE)
# # #     if not system_paused.is_set():
# # #         display_manager.show_idle()
# # #         # No backward retreat - robot stays put after the conversation,
# # #         # regardless of whether it moved forward or not.


# # # def trigger_interaction(move=False):
# # #     if system_paused.is_set():
# # #         print("[button] System is paused - ignoring visitor trigger.")
# # #         return
# # #     if get_state() != STATE_IDLE:
# # #         return
# # #     threading.Thread(target=interaction_worker, kwargs={"move": move}, daemon=True).start()


# # # # ---------------------------------------------------------------------------
# # # # Camera presence watch: auto-triggers a conversation whenever the camera
# # # # sees someone and the robot is idle and not paused. This never moves the
# # # # robot - only the push button does that. This is what makes detection
# # # # "just work" continuously, including right after a wake-up, since this
# # # # loop never stops running once main() starts it.
# # # # ---------------------------------------------------------------------------
# # # def presence_watch_loop():
# # #     while True:
# # #         if (not system_paused.is_set()
# # #                 and get_state() == STATE_IDLE
# # #                 and person_detector.is_person_present()):
# # #             trigger_interaction()   # move=False (default) - camera never moves the robot
# # #         time.sleep(PRESENCE_POLL_INTERVAL)


# # # # ---------------------------------------------------------------------------
# # # # Idle wait: blocks the main thread. All real work happens on the
# # # # gpiozero button callbacks and the background threads (presence watch,
# # # # motor link reader). The ultrasonic sensor is used for fall/edge safety,
# # # # not as the visitor-detection trigger - that's the camera's job.
# # # # ---------------------------------------------------------------------------
# # # def idle_wait_loop():
# # #     print("Ready. Press the visitor button, or just stand in view of the camera. "
# # #           "Long-press the control button to sleep/wake.")
# # #     from signal import pause
# # #     pause()


# # # # ---------------------------------------------------------------------------
# # # # Main
# # # # ---------------------------------------------------------------------------
# # # def main():
# # #     pygame.mixer.init()
# # #     motor_link.start()
# # #     person_detector.start()

# # #     display_manager.start()
# # #     display_manager.show_idle()

# # #     eye_manager.start()
# # #     eye_manager.set_expression("idle")

# # #     threading.Thread(target=presence_watch_loop, daemon=True).start()

# # #     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
# # #     try:
# # #         idle_wait_loop()  # blocks main thread
# # #     except KeyboardInterrupt:
# # #         print("\nStopped.")
# # #     finally:
# # #         display_manager.stop()
# # #         eye_manager.stop()
# # #         person_detector.stop()
# # #         motor_link.stop()
# # #         pygame.quit()
# # #         sys.exit(0)


# # # if __name__ == "__main__":
# # #     main()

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
# import motor_link
# import person_detector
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

# PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving
# APPROACH_MAX_DURATION = 15.0  # safety backstop (seconds) in case the sensor never fires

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
# conversation_active_event = threading.Event()

# BUTTON_PIN = 21
# LONG_PRESS_THRESHOLD = 1.5  # seconds

# button = Button(BUTTON_PIN, bounce_time=0.05)

# VISITOR_BUTTON_PIN = 12
# visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# system_paused = threading.Event()   # long-press toggles this
# mic_muted = threading.Event()       # short-press toggles this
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
# # Safety: ultrasonic fall/edge detection callback
# # Note: reason will be "EDGE" (or whatever string the Nano sends) now that
# # the sensor is mounted facing down for table-edge detection, rather than
# # the old forward-facing "OBSTACLE" reason. This handler doesn't care which
# # - any FALL report from the Nano halts the robot the same way.
# # ---------------------------------------------------------------------------
# def _on_fall_detected(reason):
#     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
#     # The Arduino has already stopped the motors itself; this just makes
#     # the rest of the app (display/mic/conversation) stand down too.
#     system_paused.set()
#     mic_muted.set()
#     display_manager.turn_off()
#     eye_manager.set_expression("confused")


# motor_link.on_fall_detected = _on_fall_detected


# # ---------------------------------------------------------------------------
# # Button handling
# # ---------------------------------------------------------------------------
# def _on_button_pressed():
#     global _press_start_time
#     _press_start_time = time.time()


# def _on_button_released():
#     global _press_start_time
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             return
#         _toggle_mic_muted()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         mic_muted.clear()
#         motor_link.clear_fault()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         mic_muted.set()
#         display_manager.turn_off()          # TFT fully off
#         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# def _toggle_mic_muted():
#     if mic_muted.is_set():
#         mic_muted.clear()
#         print("[button] Mic ON")
#         if not system_paused.is_set():
#             display_manager.show_chat()
#     else:
#         mic_muted.set()
#         print("[button] Mic OFF")


# def _on_visitor_button_pressed():
#     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
#     # Push button triggers physical movement (forward, ultrasonic edge-monitored).
#     trigger_interaction(move=True)


# button.when_pressed = _on_button_pressed
# button.when_released = _on_button_released
# visitor_button.when_pressed = _on_visitor_button_pressed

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
#         "-D", "plughw:3,0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

#     while proc.poll() is None:
#         if mic_muted.is_set() or system_paused.is_set():
#             proc.terminate()
#             proc.wait()
#             time.sleep(0.4)
#             print("[mic] Recording cut short - mic muted/paused.")
#             return None
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         print("[mic] Recording failed.")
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
#     if mic_muted.is_set():
#         print("[mic] Muted - skipping listen.")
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
#     while True:
#         while mic_muted.is_set():
#             if system_paused.is_set():
#                 return None
#             time.sleep(0.2)

#         heard = listen_and_transcribe()
#         if heard:
#             return heard

#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         attempt = 0
#         while not heard and attempt < MAX_LISTEN_RETRIES:
#             if mic_muted.is_set() or system_paused.is_set():
#                 break
#             attempt += 1
#             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#             set_state(STATE_CONFUSED)
#             speak_text(REPROMPT_TEXT)
#             if system_paused.is_set():
#                 return None
#             set_state(STATE_LISTENING)

#             display_manager.set_status("listening")
#             heard = listen_and_transcribe()

#         if heard:
#             return heard
#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         return None


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Motion with ultrasonic safety: drive forward and keep going until the
# # ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# # flag via _on_fall_detected), or until a maximum safety timeout elapses
# # as a last-resort backstop. Only used when triggered by the push button.
# # ---------------------------------------------------------------------------
# def move_forward_until_alert():
#     print("[motion] Moving forward until ultrasonic alert...")
#     motor_link.move_forward(wait=False)

#     start = time.time()
#     while not motor_link.is_faulted():
#         if time.time() - start > APPROACH_MAX_DURATION:
#             print("[motion] Max approach duration reached - stopping as a precaution.")
#             break
#         time.sleep(APPROACH_POLL_INTERVAL)

#     motor_link.send_stop()

#     if motor_link.is_faulted():
#         print("[motion] Ultrasonic alert triggered - stopped.")
#         return False  # signal caller that a fault occurred

#     return True


# # ---------------------------------------------------------------------------
# # Interaction worker: (optionally move forward) -> greeting ->
# # (listen -> think -> speak) repeated. No backward retreat - the robot
# # stays wherever it ended up.
# # ---------------------------------------------------------------------------
# def interaction_worker(move=False):
#     conversation_active_event.set()

#     if move and not motor_link.is_faulted():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("approaching")
#         moved = move_forward_until_alert()
#         if not moved:
#             print("[interaction] Aborting - fault during approach.")
#             conversation_active_event.clear()
#             set_state(STATE_IDLE)
#             return

#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS:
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

#     conversation_active_event.clear()
#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def trigger_interaction(move=False):
#     if system_paused.is_set():
#         print("[button] System is paused - ignoring visitor trigger.")
#         return
#     if get_state() != STATE_IDLE:
#         return
#     threading.Thread(target=interaction_worker, kwargs={"move": move}, daemon=True).start()


# # ---------------------------------------------------------------------------
# # Camera presence watch: auto-triggers a conversation whenever the camera
# # sees someone and the robot is idle and not paused. This never moves the
# # robot - only the push button does that.
# # ---------------------------------------------------------------------------
# def presence_watch_loop():
#     if not getattr(person_detector, "camera_available", True):
#         print("[presence] Camera unavailable - presence watch disabled, "
#               "visitor button still works.")
#         return
#     while True:
#         if (not system_paused.is_set()
#                 and get_state() == STATE_IDLE
#                 and person_detector.is_person_present()):
#             trigger_interaction()   # move=False (default) - camera never moves the robot
#         time.sleep(PRESENCE_POLL_INTERVAL)


# # ---------------------------------------------------------------------------
# # Idle wait: blocks the main thread. All real work happens on the
# # gpiozero button callbacks and the background threads.
# # ---------------------------------------------------------------------------
# def idle_wait_loop():
#     print("Ready. Press the visitor button, or just stand in view of the camera. "
#           "Long-press the control button to sleep/wake.")
#     from signal import pause
#     pause()


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()
#     motor_link.start()
#     person_detector.start()

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     threading.Thread(target=presence_watch_loop, daemon=True).start()

#     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
#     try:
#         idle_wait_loop()  # blocks main thread
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         display_manager.stop()
#         eye_manager.stop()
#         person_detector.stop()
#         motor_link.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()

# # import os
# # import sys
# # import time
# # import threading
# # import queue
# # import wave
# # import tempfile
# # import subprocess

# # import numpy as np
# # import pygame
# # import speech_recognition as sr

# # from tts_utils import speak_live
# # from llm import ask_llm
# # from display import display_manager
# # from eyes import eye_manager
# # import person_detector
# # from gpiozero import Button

# # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # ---------------------------------------------------------------------------
# # # Config
# # # ---------------------------------------------------------------------------
# # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # GREETING_TEXT = (
# #     "Hi....,I am Tara. Welcome to TCS.... "
# #     "We have a lot of exciting things happening here. "
# #     "I am here to make your visit seamless.... "
# #     "How can I help you"
# # )

# # MIC_SAMPLE_RATE = 48000
# # MIC_CHANNELS = 2
# # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # MAX_CONVERSATION_TURNS = 100
# # MAX_LISTEN_RETRIES = 3
# # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# # POST_CONVERSATION_COOLDOWN = 8.0  # seconds to wait before presence can retrigger a new conversation

# # # ---------------------------------------------------------------------------
# # # Conversation state machine - the single source of truth for BOTH displays.
# # # Every call to set_state() automatically updates eye_manager too, so you
# # # never have to remember to update the OLED separately.
# # # ---------------------------------------------------------------------------
# # STATE_IDLE = "idle"
# # STATE_GREETING = "greeting"
# # STATE_LISTENING = "listening"
# # STATE_THINKING = "thinking"
# # STATE_SPEAKING = "speaking"
# # STATE_CONFUSED = "confused"

# # state_lock = threading.Lock()
# # current_state = STATE_IDLE
# # transcript_queue = queue.Queue()
# # conversation_active_event = threading.Event()

# # BUTTON_PIN = 21
# # LONG_PRESS_THRESHOLD = 1.5  # seconds

# # button = Button(BUTTON_PIN, bounce_time=0.2)

# # VISITOR_BUTTON_PIN = 12
# # visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.2)

# # system_paused = threading.Event()   # long-press toggles this
# # mic_muted = threading.Event()       # short-press toggles this
# # _press_start_time = None
# # _last_conversation_end_time = 0.0


# # def set_state(new_state):
# #     global current_state
# #     with state_lock:
# #         if current_state != new_state:
# #             print(f"[state] {current_state} -> {new_state}")
# #             current_state = new_state
# #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # def get_state():
# #     with state_lock:
# #         return current_state


# # # ---------------------------------------------------------------------------
# # # Button handling
# # # ---------------------------------------------------------------------------
# # def _on_button_pressed():
# #     global _press_start_time
# #     print("[button] Pressed (pin 21)")
# #     _press_start_time = time.time()


# # def _on_button_released():
# #     global _press_start_time
# #     print("[button] Released (pin 21)")
# #     if _press_start_time is None:
# #         print("[button] WARNING: release with no recorded press start - ignoring.")
# #         return
# #     duration = time.time() - _press_start_time
# #     _press_start_time = None
# #     print(f"[button] Press duration: {duration:.2f}s")

# #     if duration >= LONG_PRESS_THRESHOLD:
# #         _toggle_system_paused()
# #     else:
# #         if system_paused.is_set():
# #             print("[button] Ignored short press - system is paused.")
# #             return
# #         _toggle_mic_muted()


# # def _toggle_system_paused():
# #     if system_paused.is_set():
# #         # ---- WAKING UP ----
# #         print("[button] Long press - WAKING UP")
# #         system_paused.clear()
# #         mic_muted.clear()
# #         display_manager.turn_on()
# #         eye_manager.set_expression("idle")
# #         set_state(STATE_IDLE)
# #         display_manager.show_idle()
# #     else:
# #         # ---- GOING TO SLEEP ----
# #         print("[button] Long press - SLEEPING (idle mode)")
# #         system_paused.set()
# #         mic_muted.set()
# #         display_manager.turn_off()          # TFT fully off
# #         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# # def _toggle_mic_muted():
# #     if mic_muted.is_set():
# #         mic_muted.clear()
# #         print("[button] Mic ON")
# #         if not system_paused.is_set():
# #             display_manager.show_chat()
# #     else:
# #         mic_muted.set()
# #         print("[button] Mic OFF")


# # def _on_visitor_button_pressed():
# #     print(f"[button2] Visitor button pressed (pin 12). Current state: {get_state()}")
# #     trigger_interaction()


# # button.when_pressed = _on_button_pressed
# # button.when_released = _on_button_released
# # visitor_button.when_pressed = _on_visitor_button_pressed

# # # ---------------------------------------------------------------------------
# # # Audio: greeting playback + word-by-word screen sync
# # # ---------------------------------------------------------------------------
# # def play_greeting_and_wait():
# #     set_state(STATE_GREETING)

# #     greeting_active = threading.Event()
# #     greeting_active.set()

# #     def _speak():
# #         if os.path.exists(GREETING_AUDIO):
# #             pygame.mixer.music.load(GREETING_AUDIO)
# #             pygame.mixer.music.play()
# #             while pygame.mixer.music.get_busy():
# #                 time.sleep(0.05)
# #         else:
# #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# #             speak_live(GREETING_TEXT, rate=165)
# #         greeting_active.clear()

# #     speak_thread = threading.Thread(target=_speak, daemon=True)
# #     speak_thread.start()

# #     display_manager.show_greeting(
# #         GREETING_TEXT,
# #         is_active=lambda: greeting_active.is_set(),
# #     )

# #     speak_thread.join()


# # # ---------------------------------------------------------------------------
# # # Speech-to-text
# # # ---------------------------------------------------------------------------
# # recognizer = sr.Recognizer()


# # def _record_until_silence():
# #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# #     temp.close()

# #     cmd = [
# #         "arecord",
# #         "-D", "plughw:3,0",
# #         "-f", "S16_LE",
# #         "-r", "48000",
# #         "-c", "2",
# #         "-d", "8",
# #         temp.name,
# #     ]

# #     print("[mic] Recording using ALSA...")
# #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# #     while proc.poll() is None:
# #         if mic_muted.is_set() or system_paused.is_set():
# #             proc.terminate()
# #             proc.wait()
# #             time.sleep(0.4)
# #             print("[mic] Recording cut short - mic muted/paused.")
# #             return None
# #         time.sleep(0.1)

# #     if proc.returncode != 0:
# #         print("[mic] Recording failed.")
# #         return None

# #     with wave.open(temp.name, "rb") as wf:
# #         frames = wf.readframes(wf.getnframes())
# #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# #     os.remove(temp.name)
# #     return audio.astype(np.int32)


# # def _save_and_extract_clean_16bit_mono(recording):
# #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# #         wf.setnchannels(MIC_CHANNELS)
# #         wf.setsampwidth(4)
# #         wf.setframerate(MIC_SAMPLE_RATE)
# #         wf.writeframes(recording.tobytes())

# #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# #     best_channel = int(np.argmax(levels))
# #     if levels[best_channel] < 50:
# #         return False

# #     channel_data = recording[:, best_channel].astype(np.float64)
# #     peak = np.abs(channel_data).max()
# #     if peak == 0:
# #         return False
# #     normalized = channel_data / peak * 32000
# #     scaled = normalized.astype(np.int16)

# #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# #         wf_out.setnchannels(1)
# #         wf_out.setsampwidth(2)
# #         wf_out.setframerate(MIC_SAMPLE_RATE)
# #         wf_out.writeframes(scaled.tobytes())
# #     return True


# # def listen_and_transcribe():
# #     if mic_muted.is_set():
# #         print("[mic] Muted - skipping listen.")
# #         time.sleep(0.3)
# #         return None
# #     recording = _record_until_silence()
# #     if recording is None:
# #         print("[mic] No speech detected within the wait window.")
# #         return None
# #     if not _save_and_extract_clean_16bit_mono(recording):
# #         print("[mic] No usable signal detected - check wiring/connection.")
# #         return None
# #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# #         audio = recognizer.record(source)
# #     try:
# #         return recognizer.recognize_google(audio)
# #     except sr.UnknownValueError:
# #         print("[mic] Heard something, but couldn't understand it.")
# #         return None
# #     except sr.RequestError as e:
# #         print(f"[mic] Speech API error (check internet): {e}")
# #         return None


# # def listen_with_retries():
# #     while True:
# #         while mic_muted.is_set():
# #             if system_paused.is_set():
# #                 return None
# #             time.sleep(0.2)

# #         heard = listen_and_transcribe()
# #         if heard:
# #             return heard

# #         if mic_muted.is_set() or system_paused.is_set():
# #             continue

# #         attempt = 0
# #         while not heard and attempt < MAX_LISTEN_RETRIES:
# #             if mic_muted.is_set() or system_paused.is_set():
# #                 break
# #             attempt += 1
# #             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# #             set_state(STATE_CONFUSED)
# #             speak_text(REPROMPT_TEXT)
# #             if system_paused.is_set():
# #                 return None
# #             set_state(STATE_LISTENING)

# #             display_manager.set_status("listening")
# #             heard = listen_and_transcribe()

# #         if heard:
# #             return heard
# #         if mic_muted.is_set() or system_paused.is_set():
# #             continue

# #         return None


# # def speak_text(text):
# #     speak_live(text, rate=165)


# # def process_query(text, history):
# #     print(f"[Visitor]: {text}")
# #     reply = ask_llm(text, history=history)
# #     print(f"[Tara]: {reply}")
# #     return reply


# # # ---------------------------------------------------------------------------
# # # Interaction worker: greeting -> (listen -> think -> speak) repeated.
# # # The robot is stationary - no motor/ultrasonic/nano involvement at all.
# # # ---------------------------------------------------------------------------
# # def interaction_worker():
# #     conversation_active_event.set()

# #     display_manager.clear_messages()
# #     play_greeting_and_wait()

# #     display_manager.show_chat()
# #     conversation_history = []

# #     turns = 0
# #     while turns < MAX_CONVERSATION_TURNS:
# #         set_state(STATE_LISTENING)
# #         display_manager.set_status("listening")
# #         print("[mic] Listening...")
# #         heard = listen_with_retries()

# #         if not heard:
# #             if system_paused.is_set():
# #                 print("[mic] Paused mid-conversation - ending silently.")
# #                 break
# #             print("[mic] Still nothing heard after retries - ending conversation.")
# #             set_state(STATE_CONFUSED)
# #             display_manager.set_status("")
# #             speak_text(GIVE_UP_TEXT)
# #             display_manager.add_message("bot", GIVE_UP_TEXT)
# #             time.sleep(1.0)
# #             break

# #         display_manager.add_message("user", heard)
# #         display_manager.set_status("")

# #         set_state(STATE_THINKING)
# #         display_manager.set_status("thinking")
# #         reply = process_query(heard, conversation_history)
# #         transcript_queue.put((heard, reply))

# #         display_manager.add_message("bot", reply)
# #         display_manager.set_status("speaking")
# #         set_state(STATE_SPEAKING)
# #         speak_text(reply)
# #         display_manager.set_status("")
# #         turns += 1

# #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# #             print("[mic] Goodbye phrase detected - ending conversation.")
# #             break

# #     global _last_conversation_end_time
# #     conversation_active_event.clear()
# #     set_state(STATE_IDLE)
# #     _last_conversation_end_time = time.time()
# #     if not system_paused.is_set():
# #         display_manager.show_idle()


# # _trigger_lock = threading.Lock()


# # def trigger_interaction():
# #     if system_paused.is_set():
# #         print("[button] System is paused - ignoring visitor trigger.")
# #         return
# #     with _trigger_lock:
# #         if get_state() != STATE_IDLE or conversation_active_event.is_set():
# #             print("[button] Ignored trigger - conversation already active.")
# #             return
# #         # Claim the state immediately, inside the lock, so a second rapid
# #         # press (e.g. from button bounce) can't sneak a thread in before
# #         # interaction_worker() gets a chance to move off STATE_IDLE itself.
# #         set_state(STATE_GREETING)
# #     threading.Thread(
# #         target=interaction_worker,
# #         daemon=True,
# #     ).start()


# # # ---------------------------------------------------------------------------
# # # Camera presence watch: auto-triggers a conversation whenever the camera
# # # sees someone and the robot is idle and not paused. Purely a trigger -
# # # the robot itself never moves.
# # # ---------------------------------------------------------------------------
# # def presence_watch_loop():
# #     if not getattr(person_detector, "camera_available", True):
# #         print("[presence] Camera unavailable - presence watch disabled, "
# #               "visitor button still works.")
# #         return
# #     while True:
# #         cooldown_elapsed = (time.time() - _last_conversation_end_time) >= POST_CONVERSATION_COOLDOWN
# #         if (not system_paused.is_set()
# #                 and get_state() == STATE_IDLE
# #                 and cooldown_elapsed
# #                 and person_detector.is_person_present()):
# #             trigger_interaction()
# #         time.sleep(PRESENCE_POLL_INTERVAL)


# # # ---------------------------------------------------------------------------
# # # Idle wait: blocks the main thread. All real work happens on the
# # # gpiozero button callbacks and the background threads.
# # # ---------------------------------------------------------------------------
# # def idle_wait_loop():
# #     print("Ready. Press the visitor button, or just stand in view of the camera. "
# #           "Long-press the control button to sleep/wake.")
# #     from signal import pause
# #     pause()


# # # ---------------------------------------------------------------------------
# # # Main
# # # ---------------------------------------------------------------------------
# # def main():
# #     pygame.mixer.init()

# #     try:
# #         person_detector.start()
# #     except Exception as e:
# #         print(f"[main] person_detector failed to start (no camera?): {e}")
# #         person_detector.camera_available = False

# #     display_manager.start()
# #     display_manager.show_idle()

# #     eye_manager.start()
# #     eye_manager.set_expression("idle")

# #     threading.Thread(target=presence_watch_loop, daemon=True).start()

# #     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
# #     try:
# #         idle_wait_loop()  # blocks main thread
# #     except KeyboardInterrupt:
# #         print("\nStopped.")
# #     finally:
# #         display_manager.stop()
# #         eye_manager.stop()
# #         try:
# #             person_detector.stop()
# #         except Exception as e:
# #             print(f"[main] person_detector.stop() error (ignored): {e}")
# #         pygame.quit()
# # #         sys.exit(0)


# # # if __name__ == "__main__":
# # #     main()
# # import os
# # import sys
# # import time
# # import threading
# # import queue
# # import wave
# # import tempfile
# # import subprocess

# # import numpy as np
# # import pygame
# # import speech_recognition as sr

# # from tts_utils import speak_live
# # from llm import ask_llm
# # from display import display_manager
# # from eyes import eye_manager

# # BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# # # ---------------------------------------------------------------------------
# # # Config
# # # ---------------------------------------------------------------------------
# # GREETING_AUDIO = os.path.join(BASE_DIR, "greeting.wav")
# # GREETING_TEXT = (
# #     "Hi....,I am Tara. Welcome to TCS.... "
# #     "We have a lot of exciting things happening here. "
# #     "I am here to make your visit seamless.... "
# #     "How can I help you"
# # )

# # MIC_SAMPLE_RATE = 48000
# # MIC_CHANNELS = 2
# # RAW_MIC_FILE = os.path.join(BASE_DIR, "mic_raw.wav")
# # CLEAN_MIC_FILE = os.path.join(BASE_DIR, "mic_clean16.wav")

# # EXIT_PHRASES = ("bye", "goodbye", "see you", "that's all", "thank you bye")
# # MAX_CONVERSATION_TURNS = 100
# # MAX_LISTEN_RETRIES = 3
# # REPROMPT_TEXT = "Sorry, I didn't catch that. Could you say that again?"
# # GIVE_UP_TEXT = "I'm having trouble hearing you right now. Feel free to try again later."

# # # Pause between the end of one conversation and the start of the next
# # # greeting, so it isn't relentless when nobody actually responds.
# # POST_CONVERSATION_PAUSE = 5.0

# # # ---------------------------------------------------------------------------
# # # Conversation state machine - the single source of truth for BOTH displays.
# # # Every call to set_state() automatically updates eye_manager too, so you
# # # never have to remember to update the OLED separately.
# # # ---------------------------------------------------------------------------
# # STATE_IDLE = "idle"
# # STATE_GREETING = "greeting"
# # STATE_LISTENING = "listening"
# # STATE_THINKING = "thinking"
# # STATE_SPEAKING = "speaking"
# # STATE_CONFUSED = "confused"

# # state_lock = threading.Lock()
# # current_state = STATE_IDLE
# # transcript_queue = queue.Queue()

# # _stop_event = threading.Event()


# # def set_state(new_state):
# #     global current_state
# #     with state_lock:
# #         if current_state != new_state:
# #             print(f"[state] {current_state} -> {new_state}")
# #             current_state = new_state
# #     eye_manager.set_state(new_state)   # OLED eyes always mirror the state machine


# # def get_state():
# #     with state_lock:
# #         return current_state


# # # ---------------------------------------------------------------------------
# # # Audio: greeting playback + word-by-word screen sync
# # # ---------------------------------------------------------------------------
# # def play_greeting_and_wait():
# #     set_state(STATE_GREETING)

# #     greeting_active = threading.Event()
# #     greeting_active.set()

# #     def _speak():
# #         if os.path.exists(GREETING_AUDIO):
# #             pygame.mixer.music.load(GREETING_AUDIO)
# #             pygame.mixer.music.play()
# #             while pygame.mixer.music.get_busy():
# #                 time.sleep(0.05)
# #         else:
# #             print(f"[audio] greeting.wav not found at {GREETING_AUDIO} - using live TTS.")
# #             speak_live(GREETING_TEXT, rate=165)
# #         greeting_active.clear()

# #     speak_thread = threading.Thread(target=_speak, daemon=True)
# #     speak_thread.start()

# #     display_manager.show_greeting(
# #         GREETING_TEXT,
# #         is_active=lambda: greeting_active.is_set(),
# #     )

# #     speak_thread.join()


# # # ---------------------------------------------------------------------------
# # # Speech-to-text
# # # ---------------------------------------------------------------------------
# # recognizer = sr.Recognizer()


# # def _record_until_silence():
# #     temp = tempfile.NamedTemporaryFile(suffix=".wav", delete=False)
# #     temp.close()

# #     cmd = [
# #         "arecord",
# #         "-D", "plughw:3,0",
# #         "-f", "S16_LE",
# #         "-r", "48000",
# #         "-c", "2",
# #         "-d", "8",
# #         temp.name,
# #     ]

# #     print("[mic] Recording using ALSA...")
# #     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

# #     while proc.poll() is None:
# #         time.sleep(0.1)

# #     if proc.returncode != 0:
# #         print("[mic] Recording failed.")
# #         return None

# #     with wave.open(temp.name, "rb") as wf:
# #         frames = wf.readframes(wf.getnframes())
# #         audio = np.frombuffer(frames, dtype=np.int16).reshape(-1, 2)

# #     os.remove(temp.name)
# #     return audio.astype(np.int32)


# # def _save_and_extract_clean_16bit_mono(recording):
# #     with wave.open(RAW_MIC_FILE, "wb") as wf:
# #         wf.setnchannels(MIC_CHANNELS)
# #         wf.setsampwidth(4)
# #         wf.setframerate(MIC_SAMPLE_RATE)
# #         wf.writeframes(recording.tobytes())

# #     levels = [np.abs(recording[:, ch]).mean() for ch in range(MIC_CHANNELS)]
# #     best_channel = int(np.argmax(levels))
# #     if levels[best_channel] < 50:
# #         return False

# #     channel_data = recording[:, best_channel].astype(np.float64)
# #     peak = np.abs(channel_data).max()
# #     if peak == 0:
# #         return False
# #     normalized = channel_data / peak * 32000
# #     scaled = normalized.astype(np.int16)

# #     with wave.open(CLEAN_MIC_FILE, "wb") as wf_out:
# #         wf_out.setnchannels(1)
# #         wf_out.setsampwidth(2)
# #         wf_out.setframerate(MIC_SAMPLE_RATE)
# #         wf_out.writeframes(scaled.tobytes())
# #     return True


# # def listen_and_transcribe():
# #     recording = _record_until_silence()
# #     if recording is None:
# #         print("[mic] No speech detected within the wait window.")
# #         return None
# #     if not _save_and_extract_clean_16bit_mono(recording):
# #         print("[mic] No usable signal detected - check wiring/connection.")
# #         return None
# #     with sr.AudioFile(CLEAN_MIC_FILE) as source:
# #         audio = recognizer.record(source)
# #     try:
# #         return recognizer.recognize_google(audio)
# #     except sr.UnknownValueError:
# #         print("[mic] Heard something, but couldn't understand it.")
# #         return None
# #     except sr.RequestError as e:
# #         print(f"[mic] Speech API error (check internet): {e}")
# #         return None


# # def listen_with_retries():
# #     heard = listen_and_transcribe()
# #     if heard:
# #         return heard

# #     attempt = 0
# #     while not heard and attempt < MAX_LISTEN_RETRIES:
# #         attempt += 1
# #         print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
# #         set_state(STATE_CONFUSED)
# #         speak_text(REPROMPT_TEXT)
# #         set_state(STATE_LISTENING)
# #         display_manager.set_status("listening")
# #         heard = listen_and_transcribe()

# #     return heard


# # def speak_text(text):
# #     speak_live(text, rate=165)


# # def process_query(text, history):
# #     print(f"[Visitor]: {text}")
# #     reply = ask_llm(text, history=history)
# #     print(f"[Tara]: {reply}")
# #     return reply


# # # ---------------------------------------------------------------------------
# # # Conversation: greeting -> (listen -> think -> speak) repeated.
# # # Fully stationary, no buttons, no camera - runs continuously.
# # # ---------------------------------------------------------------------------
# # def run_conversation():
# #     display_manager.clear_messages()
# #     play_greeting_and_wait()

# #     display_manager.show_chat()
# #     conversation_history = []

# #     turns = 0
# #     while turns < MAX_CONVERSATION_TURNS and not _stop_event.is_set():
# #         set_state(STATE_LISTENING)
# #         display_manager.set_status("listening")
# #         print("[mic] Listening...")
# #         heard = listen_with_retries()

# #         if not heard:
# #             print("[mic] Still nothing heard after retries - ending conversation.")
# #             set_state(STATE_CONFUSED)
# #             display_manager.set_status("")
# #             speak_text(GIVE_UP_TEXT)
# #             display_manager.add_message("bot", GIVE_UP_TEXT)
# #             time.sleep(1.0)
# #             break

# #         display_manager.add_message("user", heard)
# #         display_manager.set_status("")

# #         set_state(STATE_THINKING)
# #         display_manager.set_status("thinking")
# #         reply = process_query(heard, conversation_history)
# #         transcript_queue.put((heard, reply))

# #         display_manager.add_message("bot", reply)
# #         display_manager.set_status("speaking")
# #         set_state(STATE_SPEAKING)
# #         speak_text(reply)
# #         display_manager.set_status("")
# #         turns += 1

# #         if any(phrase in heard.lower() for phrase in EXIT_PHRASES):
# #             print("[mic] Goodbye phrase detected - ending conversation.")
# #             break

# #     set_state(STATE_IDLE)
# #     display_manager.show_idle()


# # def main_loop():
# #     print("Ready. Continuously listening - no buttons, no camera. Ctrl+C to quit.")
# #     while not _stop_event.is_set():
# #         run_conversation()
# #         if _stop_event.is_set():
# #             break
# #         print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before next greeting.")
# #         time.sleep(POST_CONVERSATION_PAUSE)


# # # ---------------------------------------------------------------------------
# # # Main
# # # ---------------------------------------------------------------------------
# # def main():
# #     pygame.mixer.init()

# #     display_manager.start()
# #     display_manager.show_idle()

# #     eye_manager.start()
# #     eye_manager.set_expression("idle")

# #     try:
# #         main_loop()
# #     except KeyboardInterrupt:
# #         print("\nStopped.")
# #     finally:
# #         _stop_event.set()
# #         display_manager.stop()
# #         eye_manager.stop()
# #         pygame.quit()
# #         sys.exit(0)


# # if __name__ == "__main__":
# #     main()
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

#     attempt = 0
#     while not heard and attempt < MAX_LISTEN_RETRIES:
#         attempt += 1
#         print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#         set_state(STATE_CONFUSED)
#         speak_text(REPROMPT_TEXT)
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
#     display_manager.show_idle()


# def main_loop():
#     print("Ready. Continuously listening - no buttons, no camera. Ctrl+C to quit.")
#     while not _stop_event.is_set():
#         run_conversation()
#         if _stop_event.is_set():
#             break
#         print(f"[main] Pausing {POST_CONVERSATION_PAUSE}s before next greeting.")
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
# # import sync_server

# import numpy as np
# import pygame
# import speech_recognition as sr

# from tts_utils import speak_live
# from llm import ask_llm
# from display import display_manager
# from eyes import eye_manager
# import motor_link
# import person_detector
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

# PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
# APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving

# # Button-triggered approach: drive until fault, with this as a last-resort
# # safety backstop (not the "normal" stop condition).
# APPROACH_MAX_DURATION = 3.0

# # Camera-triggered approach: drive forward for this many seconds, or stop
# # immediately if the ultrasonic sensor reports an edge/fall - whichever
# # happens first. Change this single value to tune the approach duration.
# FORWARD_DURATION_S = 3.0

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
# conversation_active_event = threading.Event()

# BUTTON_PIN = 21
# LONG_PRESS_THRESHOLD = 1.5  # seconds

# button = Button(BUTTON_PIN, bounce_time=0.05)

# VISITOR_BUTTON_PIN = 12
# visitor_button = Button(VISITOR_BUTTON_PIN, bounce_time=0.05)

# system_paused = threading.Event()   # long-press toggles this
# mic_muted = threading.Event()       # short-press toggles this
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
# # Safety: ultrasonic fall/edge detection callback
# # Note: reason will be "EDGE" (or whatever string the Nano sends) now that
# # the sensor is mounted facing down for table-edge detection, rather than
# # the old forward-facing "OBSTACLE" reason. This handler doesn't care which
# # - any FALL report from the Nano halts the robot the same way.
# # ---------------------------------------------------------------------------
# def _on_fall_detected(reason):
#     print(f"[safety] Fall/edge detected: {reason} - halting robot.")
#     # The Arduino has already stopped the motors itself; this just makes
#     # the rest of the app (display/mic/conversation) stand down too.
#     system_paused.set()
#     mic_muted.set()
#     display_manager.turn_off()
#     eye_manager.set_expression("confused")


# motor_link.on_fall_detected = _on_fall_detected


# # ---------------------------------------------------------------------------
# # Button handling
# # ---------------------------------------------------------------------------
# def _on_button_pressed():
#     global _press_start_time
#     _press_start_time = time.time()


# def _on_button_released():
#     global _press_start_time
#     if _press_start_time is None:
#         return
#     duration = time.time() - _press_start_time
#     _press_start_time = None

#     if duration >= LONG_PRESS_THRESHOLD:
#         _toggle_system_paused()
#     else:
#         if system_paused.is_set():
#             return
#         _toggle_mic_muted()


# def _toggle_system_paused():
#     if system_paused.is_set():
#         # ---- WAKING UP ----
#         print("[button] Long press - WAKING UP")
#         system_paused.clear()
#         mic_muted.clear()
#         motor_link.clear_fault()
#         display_manager.turn_on()
#         eye_manager.set_expression("idle")
#         set_state(STATE_IDLE)
#         display_manager.show_idle()
#     else:
#         # ---- GOING TO SLEEP ----
#         print("[button] Long press - SLEEPING (idle mode)")
#         system_paused.set()
#         mic_muted.set()
#         display_manager.turn_off()          # TFT fully off
#         eye_manager.set_expression("happy") # OLED stays on, "speaking" look


# def _toggle_mic_muted():
#     if mic_muted.is_set():
#         mic_muted.clear()
#         print("[button] Mic ON")
#         if not system_paused.is_set():
#             display_manager.show_chat()
#     else:
#         mic_muted.set()
#         print("[button] Mic OFF")


# def _on_visitor_button_pressed():
#     print(f"[button2] Visitor button pressed. Current state: {get_state()}")
#     # Push button triggers physical movement (forward, ultrasonic edge-monitored),
#     # using the longer safety-backstop duration since it's a manual "go until
#     # something stops you" action rather than a timed approach.
#     trigger_interaction(move=True, approach_duration=APPROACH_MAX_DURATION)


# button.when_pressed = _on_button_pressed
# button.when_released = _on_button_released
# visitor_button.when_pressed = _on_visitor_button_pressed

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
#         "-D", "plughw:3,0",
#         "-f", "S16_LE",
#         "-r", "48000",
#         "-c", "2",
#         "-d", "8",
#         temp.name,
#     ]

#     print("[mic] Recording using ALSA...")
#     proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

#     while proc.poll() is None:
#         if mic_muted.is_set() or system_paused.is_set():
#             proc.terminate()
#             proc.wait()
#             time.sleep(0.4)
#             print("[mic] Recording cut short - mic muted/paused.")
#             return None
#         time.sleep(0.1)

#     if proc.returncode != 0:
#         print("[mic] Recording failed.")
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
#     if mic_muted.is_set():
#         print("[mic] Muted - skipping listen.")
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
#     while True:
#         while mic_muted.is_set():
#             if system_paused.is_set():
#                 return None
#             time.sleep(0.2)

#         heard = listen_and_transcribe()
#         if heard:
#             return heard

#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         attempt = 0
#         while not heard and attempt < MAX_LISTEN_RETRIES:
#             if mic_muted.is_set() or system_paused.is_set():
#                 break
#             attempt += 1
#             print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
#             set_state(STATE_CONFUSED)
#             speak_text(REPROMPT_TEXT)
#             if system_paused.is_set():
#                 return None
#             set_state(STATE_LISTENING)

#             display_manager.set_status("listening")
#             heard = listen_and_transcribe()

#         if heard:
#             return heard
#         if mic_muted.is_set() or system_paused.is_set():
#             continue

#         return None


# def speak_text(text):
#     speak_live(text, rate=165)


# def process_query(text, history):
#     print(f"[Visitor]: {text}")
#     reply = ask_llm(text, history=history)
#     print(f"[Tara]: {reply}")
#     return reply


# # ---------------------------------------------------------------------------
# # Motion with ultrasonic safety: drive forward and keep going until the
# # ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# # flag via _on_fall_detected), or until max_duration elapses - whichever
# # happens first.
# #
# # For the push button, max_duration is the generous APPROACH_MAX_DURATION
# # backstop (drive until something stops you). For camera-triggered visits,
# # max_duration is the shorter FORWARD_DURATION_S (a real timed approach).
# # ---------------------------------------------------------------------------
# def move_forward_until_alert(max_duration=APPROACH_MAX_DURATION):
#     print(f"[motion] Moving forward until ultrasonic alert (max {max_duration}s)...")
#     motor_link.move_forward(wait=False)

#     start = time.time()
#     while not motor_link.is_faulted():
#         if time.time() - start > max_duration:
#             print("[motion] Max duration reached - stopping.")
#             break
#         time.sleep(APPROACH_POLL_INTERVAL)

#     motor_link.send_stop()

#     if motor_link.is_faulted():
#         print("[motion] Ultrasonic alert triggered - stopped.")
#         return False  # signal caller that a fault occurred

#     return True


# # ---------------------------------------------------------------------------
# # Interaction worker: (optionally move forward) -> greeting ->
# # (listen -> think -> speak) repeated. No backward retreat - the robot
# # stays wherever it ended up.
# # ---------------------------------------------------------------------------
# def interaction_worker(move=False, approach_duration=APPROACH_MAX_DURATION):
#     conversation_active_event.set()

#     if move and not motor_link.is_faulted():
#         set_state(STATE_LISTENING)
#         display_manager.set_status("approaching")
#         moved = move_forward_until_alert(max_duration=approach_duration)
#         if not moved:
#             print("[interaction] Aborting - fault during approach.")
#             conversation_active_event.clear()
#             set_state(STATE_IDLE)
#             return

#     display_manager.clear_messages()
#     play_greeting_and_wait()

#     display_manager.show_chat()
#     conversation_history = []

#     turns = 0
#     while turns < MAX_CONVERSATION_TURNS:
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

#     conversation_active_event.clear()
#     set_state(STATE_IDLE)
#     if not system_paused.is_set():
#         display_manager.show_idle()


# def trigger_interaction(move=False, approach_duration=APPROACH_MAX_DURATION):
#     if system_paused.is_set():
#         print("[button] System is paused - ignoring visitor trigger.")
#         return
#     if get_state() != STATE_IDLE:
#         return
#     threading.Thread(
#         target=interaction_worker,
#         kwargs={"move": move, "approach_duration": approach_duration},
#         daemon=True,
#     ).start()


# # ---------------------------------------------------------------------------
# # Camera presence watch: auto-triggers a conversation whenever the camera
# # sees someone and the robot is idle and not paused. Now that the robot
# # should physically approach a detected visitor, this moves the robot too:
# # forward for FORWARD_DURATION_S seconds, or until the ultrasonic sensor
# # reports an edge (depth >= threshold on the Nano) - whichever comes first.
# #
# # Because trigger_interaction() only fires while state == STATE_IDLE, and
# # interaction_worker() always returns state to STATE_IDLE when it finishes,
# # this naturally repeats: once a visit ends, the next detected person (the
# # same one returning, or someone new) triggers the whole approach+greeting
# # cycle again with no extra bookkeeping needed.
# # ---------------------------------------------------------------------------
# def presence_watch_loop():
#     if not getattr(person_detector, "camera_available", True):
#         print("[presence] Camera unavailable - presence watch disabled, "
#               "visitor button still works.")
#         return
#     while True:
#         if (not system_paused.is_set()
#                 and get_state() == STATE_IDLE
#                 and person_detector.is_person_present()):
#             trigger_interaction(move=True, approach_duration=FORWARD_DURATION_S)
#         time.sleep(PRESENCE_POLL_INTERVAL)


# # ---------------------------------------------------------------------------
# # Idle wait: blocks the main thread. All real work happens on the
# # gpiozero button callbacks and the background threads.
# # ---------------------------------------------------------------------------
# def idle_wait_loop():
#     print("Ready. Press the visitor button, or just stand in view of the camera. "
#           "Long-press the control button to sleep/wake.")
#     from signal import pause
#     pause()


# # ---------------------------------------------------------------------------
# # Main
# # ---------------------------------------------------------------------------
# def main():
#     pygame.mixer.init()
#     motor_link.start()
#     person_detector.start()

#     display_manager.start()
#     display_manager.show_idle()

#     eye_manager.start()
#     eye_manager.set_expression("idle")

#     threading.Thread(target=presence_watch_loop, daemon=True).start()

#     print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
#     try:
#         idle_wait_loop()  # blocks main thread
#     except KeyboardInterrupt:
#         print("\nStopped.")
#     finally:
#         display_manager.stop()
#         eye_manager.stop()
#         person_detector.stop()
#         motor_link.stop()
#         pygame.quit()
#         sys.exit(0)


# if __name__ == "__main__":
#     main()
import os
import sys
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
import motor_link
import person_detector
from gpiozero import Button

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

PRESENCE_POLL_INTERVAL = 0.5  # how often presence_watch_loop checks the camera
APPROACH_POLL_INTERVAL = 0.1  # how often we check for an ultrasonic alert while moving

# Button-triggered approach: drive until fault, with this as a last-resort
# safety backstop (not the "normal" stop condition).
APPROACH_MAX_DURATION = 3.0

# Camera-triggered approach: drive forward for this many seconds, or stop
# immediately if the ultrasonic sensor reports an edge/fall - whichever
# happens first. Change this single value to tune the approach duration.
FORWARD_DURATION_S = 3.0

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
conversation_active_event = threading.Event()

BUTTON_PIN = 12
LONG_PRESS_THRESHOLD = 1.5  # seconds

button = Button(BUTTON_PIN, bounce_time=0.05)

system_paused = threading.Event()   # long-press toggles this
mic_muted = threading.Event()       # short-press-while-active toggles this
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
# Safety: ultrasonic fall/edge detection callback
#
# The Nano sends "FALL EDGE_DETECTED <distance>" for TWO different
# situations that need different responses:
#   1. distance < 0  -> no echo at all -> genuine off-the-table edge.
#      This is a real safety event: full stop of the whole app (display,
#      mic, conversation) until a human clears it via long-press.
#   2. distance >= 0 -> the ultrasonic threshold was simply reached, which
#      now happens routinely as part of a normal timed approach (since
#      FORWARD_DURATION_S/APPROACH_MAX_DURATION were shortened). This is
#      NOT an emergency - the Nano has already stopped the motors, and
#      interaction_worker() already treats a failed approach as "abort
#      this visit", which is enough. Killing the display/mic here would
#      just make ordinary approaches look broken.
# ---------------------------------------------------------------------------
def _on_fall_detected(reason, distance=None):
    is_true_edge = distance is not None and distance < 0
    print(f"[safety] Fall/edge event: {reason} distance={distance} "
          f"true_edge={is_true_edge}")

    if is_true_edge:
        # The Arduino has already stopped the motors itself; this makes
        # the rest of the app stand down too, until a human intervenes.
        system_paused.set()
        mic_muted.set()
        display_manager.turn_off()
        eye_manager.set_expression("confused")
    else:
        # Routine threshold stop - motor is already stopped by the Nano.
        # Clear the fault immediately so the next approach isn't blocked
        # waiting on a manual long-press for something that isn't a fault.
        print("[safety] Threshold stop (not a true edge) - no system pause.")
        motor_link.clear_fault()


motor_link.on_fall_detected = _on_fall_detected


# ---------------------------------------------------------------------------
# Button handling
# ---------------------------------------------------------------------------
def _on_button_pressed():
    global _press_start_time
    _press_start_time = time.time()


def _on_button_released():
    global _press_start_time
    if _press_start_time is None:
        return
    duration = time.time() - _press_start_time
    _press_start_time = None

    if duration >= LONG_PRESS_THRESHOLD:
        _toggle_system_paused()
    else:
        if system_paused.is_set():
            return
        print(f"[button] Short press - visitor detected. Current state: {get_state()}")
        trigger_interaction(move=True, approach_duration=APPROACH_MAX_DURATION)


def _toggle_system_paused():
    if system_paused.is_set():
        # ---- WAKING UP ----
        print("[button] Long press - WAKING UP")
        system_paused.clear()
        mic_muted.clear()
        motor_link.clear_fault()
        display_manager.turn_on()
        eye_manager.set_expression("idle")
        set_state(STATE_IDLE)
        display_manager.show_idle()
    else:
        # ---- GOING TO SLEEP ----
        print("[button] Long press - SLEEPING (idle mode)")
        system_paused.set()
        mic_muted.set()
        display_manager.turn_off()          # TFT fully off
        eye_manager.set_expression("happy") # OLED stays on, "speaking" look


def _toggle_mic_muted():
    """Kept for potential future use (e.g. a different control), but not
    currently bound to any button - the pin-12 short press now triggers a
    visitor interaction instead of muting the mic."""
    if mic_muted.is_set():
        mic_muted.clear()
        print("[button] Mic ON")
        if not system_paused.is_set():
            display_manager.show_chat()
    else:
        mic_muted.set()
        print("[button] Mic OFF")


button.when_pressed = _on_button_pressed
button.when_released = _on_button_released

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
        "-D", "plughw:3,0",
        "-f", "S16_LE",
        "-r", "48000",
        "-c", "2",
        "-d", "8",
        temp.name,
    ]

    print("[mic] Recording using ALSA...")
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    while proc.poll() is None:
        if mic_muted.is_set() or system_paused.is_set():
            proc.terminate()
            proc.wait()
            time.sleep(0.4)
            print("[mic] Recording cut short - mic muted/paused.")
            return None
        time.sleep(0.1)

    if proc.returncode != 0:
        print("[mic] Recording failed.")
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
    if mic_muted.is_set():
        print("[mic] Muted - skipping listen.")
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


def listen_with_retries():
    while True:
        while mic_muted.is_set():
            if system_paused.is_set():
                return None
            time.sleep(0.2)

        heard = listen_and_transcribe()
        if heard:
            return heard

        if mic_muted.is_set() or system_paused.is_set():
            continue

        attempt = 0
        while not heard and attempt < MAX_LISTEN_RETRIES:
            if mic_muted.is_set() or system_paused.is_set():
                break
            attempt += 1
            print(f"[mic] Didn't catch that - re-prompting (attempt {attempt}/{MAX_LISTEN_RETRIES}).")
            set_state(STATE_CONFUSED)
            speak_text(REPROMPT_TEXT)
            if system_paused.is_set():
                return None
            set_state(STATE_LISTENING)

            display_manager.set_status("listening")
            heard = listen_and_transcribe()

        if heard:
            return heard
        if mic_muted.is_set() or system_paused.is_set():
            continue

        return None


def speak_text(text):
    speak_live(text, rate=165)


def process_query(text, history):
    print(f"[Visitor]: {text}")
    reply = ask_llm(text, history=history)
    print(f"[Tara]: {reply}")
    return reply


# ---------------------------------------------------------------------------
# Motion with ultrasonic safety: drive forward and keep going until the
# ultrasonic sensor raises a fall/edge alert (motor_link sets its fault
# flag via _on_fall_detected), or until max_duration elapses - whichever
# happens first.
#
# For the push button, max_duration is the generous APPROACH_MAX_DURATION
# backstop (drive until something stops you). For camera-triggered visits,
# max_duration is the shorter FORWARD_DURATION_S (a real timed approach).
# ---------------------------------------------------------------------------
def move_forward_until_alert(max_duration=APPROACH_MAX_DURATION):
    print(f"[motion] Moving forward until ultrasonic alert (max {max_duration}s)...")
    motor_link.move_forward(wait=False)

    start = time.time()
    while not motor_link.is_faulted():
        if time.time() - start > max_duration:
            print("[motion] Max duration reached - stopping.")
            break
        time.sleep(APPROACH_POLL_INTERVAL)

    motor_link.send_stop()

    if motor_link.is_faulted():
        print("[motion] Ultrasonic alert triggered - stopped.")
        return False  # signal caller that a fault occurred

    return True


# ---------------------------------------------------------------------------
# Interaction worker: (optionally move forward) -> greeting ->
# (listen -> think -> speak) repeated. No backward retreat - the robot
# stays wherever it ended up.
# ---------------------------------------------------------------------------
def interaction_worker(move=False, approach_duration=APPROACH_MAX_DURATION):
    conversation_active_event.set()

    if move and not motor_link.is_faulted():
        set_state(STATE_LISTENING)
        display_manager.set_status("approaching")
        moved = move_forward_until_alert(max_duration=approach_duration)
        if not moved:
            print("[interaction] Aborting - fault during approach.")
            conversation_active_event.clear()
            set_state(STATE_IDLE)
            return

    display_manager.clear_messages()
    play_greeting_and_wait()

    display_manager.show_chat()
    conversation_history = []

    turns = 0
    while turns < MAX_CONVERSATION_TURNS:
        set_state(STATE_LISTENING)
        display_manager.set_status("listening")
        print("[mic] Listening...")
        heard = listen_with_retries()

        if not heard:
            if system_paused.is_set():
                print("[mic] Paused mid-conversation - ending silently.")
                break
            print("[mic] Still nothing heard after retries - ending conversation.")
            set_state(STATE_CONFUSED)
            display_manager.set_status("")
            speak_text(GIVE_UP_TEXT)
            display_manager.add_message("bot", GIVE_UP_TEXT)
            time.sleep(1.0)
            break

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

    conversation_active_event.clear()
    set_state(STATE_IDLE)
    if not system_paused.is_set():
        display_manager.show_idle()


def trigger_interaction(move=False, approach_duration=APPROACH_MAX_DURATION):
    if system_paused.is_set():
        print("[button] System is paused - ignoring visitor trigger.")
        return
    if get_state() != STATE_IDLE:
        return
    threading.Thread(
        target=interaction_worker,
        kwargs={"move": move, "approach_duration": approach_duration},
        daemon=True,
    ).start()


# ---------------------------------------------------------------------------
# Camera presence watch: auto-triggers a conversation whenever the camera
# sees someone and the robot is idle and not paused. Now that the robot
# should physically approach a detected visitor, this moves the robot too:
# forward for FORWARD_DURATION_S seconds, or until the ultrasonic sensor
# reports an edge (depth >= threshold on the Nano) - whichever comes first.
#
# Because trigger_interaction() only fires while state == STATE_IDLE, and
# interaction_worker() always returns state to STATE_IDLE when it finishes,
# this naturally repeats: once a visit ends, the next detected person (the
# same one returning, or someone new) triggers the whole approach+greeting
# cycle again with no extra bookkeeping needed.
# ---------------------------------------------------------------------------
def presence_watch_loop():
    if not getattr(person_detector, "camera_available", True):
        print("[presence] Camera unavailable - presence watch disabled, "
              "visitor button still works.")
        return
    while True:
        if (not system_paused.is_set()
                and get_state() == STATE_IDLE
                and person_detector.is_person_present()):
            trigger_interaction(move=True, approach_duration=FORWARD_DURATION_S)
        time.sleep(PRESENCE_POLL_INTERVAL)


# ---------------------------------------------------------------------------
# Idle wait: blocks the main thread. All real work happens on the
# gpiozero button callbacks and the background threads.
# ---------------------------------------------------------------------------
def idle_wait_loop():
    print("Ready. Short-press the button for a visitor, or just stand in "
          "view of the camera. Long-press the button to sleep/wake.")
    from signal import pause
    pause()


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    pygame.mixer.init()
    motor_link.start()
    person_detector.start()

    display_manager.start()
    display_manager.show_idle()

    eye_manager.start()
    eye_manager.set_expression("idle")

    threading.Thread(target=presence_watch_loop, daemon=True).start()

    print("Ready. Waiting for a visitor - camera or button. Ctrl+C to quit.")
    try:
        idle_wait_loop()  # blocks main thread
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        display_manager.stop()
        eye_manager.stop()
        person_detector.stop()
        motor_link.stop()
        pygame.quit()
        sys.exit(0)


if __name__ == "__main__":
    main()