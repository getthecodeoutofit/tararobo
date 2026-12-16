"""Tara's local Piper voice and half-duplex Logitech question loop."""
from concurrent.futures import ThreadPoolExecutor
from queue import Empty, SimpleQueue
import subprocess
import time
import os
import select
import threading
from pathlib import Path

from generate_greeting import GREETING_TEXT, OUTPUT_FILE
from voice_worker import voice

AUX = "plughw:CARD=Headphones,DEV=0"


def warm_up():
    import importlib
    try:
        voice.start()
    except OSError as exc:
        print(f"[voice] Unable to preload Piper: {exc}", flush=True)
    for name in ("speech_input", "llm"):
        try:
            module = importlib.import_module(name)
            if name == "speech_input" and Path(OUTPUT_FILE).is_file():
                module.GreetingEcho(OUTPUT_FILE)
        except Exception as exc:
            print(f"[voice] Could not preload {name}: {type(exc).__name__}", flush=True)


class Welcome:
    def __init__(self):
        self.player = None

    def begin(self):
        from speech_input import GreetingEcho
        try:
            echo = GreetingEcho(OUTPUT_FILE)
            self.player = subprocess.Popen(["aplay", "-q", "-D", AUX, OUTPUT_FILE])
            return echo
        except (OSError, ValueError) as exc:
            print(f"Greeting audio unavailable: {exc}", flush=True)

    def playing(self):
        return self.player is not None and self.player.poll() is None

    def stop(self):
        if self.playing():
            self.player.terminate()
            self.player.wait()
        self.player = None


class Visit:
    def __init__(self, visible=lambda: True, connected=None):
        self.connected = connected or (lambda: self.visible())
        self.visible = visible
        self.finished = False
        self.last_audio = (None, ())
        self.caption = None
        self.cancel = threading.Event()
        self.thread = threading.Thread(target=self.run, daemon=True)

    def show(self, status, text=""):
        self.caption = (status, text)

    def active(self):
        return not self.cancel.is_set() and self.visible()

    def in_session(self):
        return not self.cancel.is_set() and self.connected()

    def wait_for_match(self):
        while self.in_session():
            if self.visible():
                return True
            self.cancel.wait(0.1)
        return False

    def play(self, filename):
        if not self.wait_for_match():
            return
        with subprocess.Popen(["aplay", "-q", "-D", AUX, str(filename)]) as player:
            while player.poll() is None:
                if self.cancel.wait(0.1) or not self.connected():
                    player.terminate()
                    return
            if player.returncode:
                raise RuntimeError("AUX playback failed. Check the Headphones device.")

    def _pcm(self, text):
        cached, audio = self.last_audio
        if text == cached:
            return iter(audio)
        return voice.pcm_sentences(text, self.in_session)

    def _play_pcm(self, chunks, started, question=None):
        """Write one continuous answer to AUX. Recheck the visitor during writes."""
        first = next(chunks, None)
        if not first or not self.wait_for_match():
            return ()
        command = ["aplay", "-q", "-D", AUX, "-t", "raw", "-f", "S16_LE",
                   "-c", "1", "-r", str(voice.sample_rate)]
        rendered = []
        first_write = True
        with subprocess.Popen(command, stdin=subprocess.PIPE, bufsize=0) as player:
            try:
                fd = player.stdin.fileno()
                os.set_blocking(fd, False)
                chunk = first
                while chunk and self.in_session():
                    view = memoryview(chunk)
                    while view and self.wait_for_match():
                        if select.select([], [fd], [], .05)[1]:
                            try:
                                size = os.write(fd, view)
                            except BlockingIOError:
                                continue
                            if first_write:
                                first_write = False
                                if question is not None:
                                    self.show("Tara answering", question)
                                since = "capture" if question is not None else "synthesis start"
                                print(f"[voice] First PCM sent {time.monotonic()-started:.2f}s "
                                      f"after {since}", flush=True)
                            view = view[size:]
                    rendered.append(chunk)
                    chunk = next(chunks, None)
                player.stdin.close()
                while player.poll() is None and self.in_session():
                    self.cancel.wait(.05)
                if player.returncode and self.in_session():
                    raise RuntimeError("AUX playback failed")
            finally:
                if player.poll() is None:
                    player.terminate()
        return tuple(rendered) if self.in_session() else ()

    def speak(self, text):
        if text and self.wait_for_match():
            started = time.monotonic()
            audio = self._play_pcm(self._pcm(text), started)
            if audio:
                self.last_audio = (text, audio)

    def _queued(self, items):
        # Never wait for a slow remote stream or Piper after a session expires.
        while self.in_session():
            try:
                item = items.get(timeout=.05)
            except Empty:
                continue
            if item is None:
                return
            yield item

    def answer(self, question, history, captured):
        """Overlap token delivery, local synthesis and a single AUX player."""
        # Queues belong to one token-limited answer. A completed request or
        # failure closes both queues, even if the other stage is still working.
        phrases, audio = SimpleQueue(), SimpleQueue()
        start = time.monotonic()
        producer = player = None

        def render():
            try:
                for sentence in self._queued(phrases):
                    for pcm in self._pcm(sentence):
                        audio.put(pcm)
            finally:
                audio.put(None)

        def send(sentence):
            nonlocal producer, player
            if not sentence or not self.in_session():
                return
            phrases.put(sentence)
            if producer is None:
                print(f"[voice] First phrase in {time.monotonic()-start:.2f}s", flush=True)
                producer = workers.submit(render)
                player = workers.submit(self._play_pcm, self._queued(audio), captured, question)

        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="reply") as workers:
            try:
                from llm import ask_llm
                answer = ask_llm(question, history=history, on_sentence=send, active=self.in_session)
                del history[:-6]
            except Exception as exc:
                print(f"Answer service unavailable ({type(exc).__name__})", flush=True)
                # A partial stream may have spoken already. Don't replay it
                # or cache it as a complete answer.
                answer = "Sorry, I can't get that answer right now." if producer is None else ""
            finally:
                phrases.put(None)
            if producer is not None:
                rendered = player.result()
                producer.result()
                if answer and rendered and self.in_session():
                    self.last_audio = (answer, rendered)
            elif answer and self.wait_for_match():
                self.show("Tara answering", question)
                self.speak(answer)

    def run(self):
        self.welcome = Welcome() if Path(OUTPUT_FILE).is_file() else None
        history = []
        try:
            if self.welcome is None:
                try:
                    self.speak(GREETING_TEXT)
                except Exception as exc:
                    print(f"[voice] Greeting unavailable: {type(exc).__name__}", flush=True)
            while not self.finished and self.wait_for_match():
                try:
                    self.question(history)
                except Exception as exc:
                    print(f"Voice input or playback failed: {type(exc).__name__}", flush=True)
                    self.show("Audio unavailable", "Retrying...")
                    self.cancel.wait(2)
        finally:
            history.clear()
            self.last_audio = (None, ())
            self.caption = None

    def question(self, history):
        import speech_input as speech
        import speech_recognition as sr
        try:
            welcome = getattr(self, "welcome", None)
            try:
                audio = speech.capture(self.cancel, self.show, self.active, self.in_session, welcome)
            except (OSError, RuntimeError, AttributeError):
                if welcome and welcome.player is None and self.active():
                    self.play(OUTPUT_FILE)
                raise
            finally:
                if welcome:
                    welcome.stop()
                    self.welcome = None
            if audio is None or not self.wait_for_match():
                return
            start = time.monotonic()
            question = speech.transcribe(audio)
            print(f"[mic] Final transcript ready in {time.monotonic()-start:.2f}s after capture", flush=True)
        except sr.UnknownValueError:
            print("[mic] Speech unclear", flush=True)
            self.show("Please repeat that")
            self.cancel.wait(.35)
            return
        except (sr.RequestError, TimeoutError):
            print("[mic] Speech service unavailable", flush=True)
            self.show("Speech service offline", "Retrying...")
            self.cancel.wait(3)
            return
        if not question or not self.wait_for_match():
            return
        if question.casefold().strip(" .!?") in {"bye", "goodbye", "end conversation", "stop talking"}:
            history.clear()
            self.show("Goodbye!", "")
            try:
                self.speak("Goodbye!")
            finally:
                self.finished = True
                self.caption = None
            return
        self.show("You said", question)
        if self.in_session():
            self.answer(question, history, start)
