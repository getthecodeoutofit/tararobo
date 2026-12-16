"""WebRTC voice activity detection for 20 ms, 16 kHz mono PCM frames."""
import ctypes as c

_lib = c.CDLL("libwebrtc-audio-processing-1.so.3")
_lib.WebRtcVad_Create.argtypes = []
_lib.WebRtcVad_Create.restype = c.c_void_p
_lib.WebRtcVad_Init.argtypes = [c.c_void_p]
_lib.WebRtcVad_set_mode.argtypes = [c.c_void_p, c.c_int]
_lib.WebRtcVad_Process.argtypes = [c.c_void_p, c.c_int, c.c_char_p, c.c_size_t]
_lib.WebRtcVad_Free.argtypes = [c.c_void_p]
_lib.WebRtcVad_Free.restype = None


class VoiceDetector:
    def __enter__(self):
        self.handle = _lib.WebRtcVad_Create()
        if not self.handle:
            raise MemoryError("Cannot create WebRTC voice detector")
        if _lib.WebRtcVad_Init(self.handle) or _lib.WebRtcVad_set_mode(self.handle, 2):
            _lib.WebRtcVad_Free(self.handle)
            raise RuntimeError("Cannot initialize WebRTC voice detector")
        return self

    def speech(self, block):
        if len(block) != 640:
            raise ValueError("Expected 320 mono samples")
        decision = _lib.WebRtcVad_Process(self.handle, 16000, block, 320)
        if decision < 0:
            raise RuntimeError("Invalid WebRTC audio frame")
        return bool(decision)

    def __exit__(self, *args):
        _lib.WebRtcVad_Free(self.handle)
