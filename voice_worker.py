"""One persistent Piper process. ONNX initialization can hold the Python GIL."""
import atexit
from multiprocessing.connection import Connection, Pipe
from pathlib import Path
import subprocess
import sys
import threading


class Piper:
    def __init__(self):
        self._lock = threading.Lock()
        self._process = None
        self._pipe = None
        self.sample_rate = None

    def _start(self):
        if self._process is not None:
            if self._process.poll() is None:
                return
            self._close()
        # Start only this module. The display entry point owns the GPIO pins.
        parent, child = Pipe()
        with child:
            try:
                self._process = subprocess.Popen(
                    [sys.executable, "-u", str(Path(__file__).resolve()), str(child.fileno())],
                    pass_fds=(child.fileno(),), stdin=subprocess.DEVNULL)
            except OSError:
                parent.close()
                raise
        self._pipe = parent

    def start(self):
        with self._lock:
            self._start()

    def _read(self):
        if not self._pipe.poll(60):
            raise TimeoutError("Piper did not respond")
        return self._pipe.recv_bytes()

    def pcm_sentences(self, text, active):
        with self._lock:
            if not active():
                return
            self._start()
            try:
                if self.sample_rate is None:
                    self.sample_rate = int(self._read())
                if not active():
                    return
                self._pipe.send_bytes(text.encode("utf-8"))
                # Always drain the request before reusing this pipe. A reply
                # from a departed visitor cannot reach a later session.
                while pcm := self._read():
                    if active():
                        yield pcm
            except (EOFError, OSError, GeneratorExit):
                self._close()
                raise

    def _close(self):
        if self._process is not None:
            self._pipe.close()
            if self._process.poll() is None:
                self._process.terminate()
                try:
                    self._process.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    self._process.kill()
                    self._process.wait()
            self._process = self._pipe = self.sample_rate = None

    def close(self):
        with self._lock:
            self._close()


def serve(pipe):
    from tts_utils import pcm_sentences, _SAMPLE_RATE

    def synthesize(text):
        # Drop references to the answer and PCM before waiting for a new visit.
        for pcm in pcm_sentences(text, lambda: True):
            if pcm:
                pipe.send_bytes(pcm)

    pipe.send_bytes(str(_SAMPLE_RATE).encode("ascii"))
    while True:
        synthesize(pipe.recv_bytes().decode("utf-8"))
        pipe.send_bytes(b"")


if __name__ == "__main__":
    with Connection(int(sys.argv[1])) as endpoint:
        try:
            serve(endpoint)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            pass
else:
    voice = Piper()
    atexit.register(voice.close)
