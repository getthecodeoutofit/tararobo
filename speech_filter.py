"""Fixed 16 kHz speech filter, shared by Logitech input and greeting echo."""
import numpy as np


# scipy.signal.butter(4, (110, 6800), 'bandpass', fs=16000, output='sos').
# Keep the fixed coefficients here so opening the mic needs only NumPy.
_SECTIONS = np.array([
    [.5060842451876388, 1.0121684903752777, .5060842451876388, 1., 1.250474174888707, .4063599555646926],
    [1., 2., 1., 1., 1.5194105677781389, .7058648525432886],
    [1., -2., 1., 1., -1.9208996972529966, .9227255083682521],
    [1., -2., 1., 1., -1.965880907338747, .9677219710915164],
])
_SIZE = 1536
_HOP = 320
_RESPONSE = np.prod(np.fft.rfft(_SECTIONS[:, :3], _SIZE) /
                    np.fft.rfft(_SECTIONS[:, 3:], _SIZE), axis=0)


class SpeechFilter:
    """Overlap-save filtering with 76 ms of history before each 20 ms block."""

    def __init__(self):
        self.window = np.zeros(_SIZE)

    def reset(self):
        self.window.fill(0)

    def process(self, samples):
        self.window[:-_HOP] = self.window[_HOP:]
        self.window[-_HOP:] = samples
        filtered = np.fft.irfft(np.fft.rfft(self.window) * _RESPONSE)
        return filtered[-_HOP:]


def filter_reference(samples):
    """Apply the same response to the complete greeting, including the tail."""
    padded = np.pad(samples, (0, -len(samples) % _HOP))
    output = np.empty_like(padded, dtype=np.float32)
    state = SpeechFilter()
    for pos in range(0, len(padded), _HOP):
        output[pos:pos+_HOP] = state.process(padded[pos:pos+_HOP])
    return output[:len(samples)]
