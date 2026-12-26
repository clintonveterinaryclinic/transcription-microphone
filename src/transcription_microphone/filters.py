"""Applies the settings of a microphone to its audio

In plain Python, because it's fast enough for 16000 samples per second, and
numpy would make the binary a lot bigger.
"""

import math
from array import array
from collections.abc import Sequence

from .settings import Settings

SAMPLE_RATE = 16000

# The loudest that fits in a sample
_LIMIT = 32767

# How much of the loudest sample the limiter still remembers after each sample.
# It takes about 0.2 seconds to get back to normal after a loud noise.
_LIMITER_RELEASE = math.exp(-1 / (0.2 * SAMPLE_RATE))


class _PassFilter:
    """A second order Butterworth high pass or low pass

    See https://www.w3.org/TR/audio-eq-cookbook/
    """

    def __init__(self, high: bool) -> None:
        """
        :param high: If it's a high pass, otherwise it's a low pass
        """
        self._high = high
        self._hz = 0
        self._coefficients = (1.0, 0.0, 0.0, 0.0, 0.0)
        self._state = (0.0, 0.0)
        self._last: Sequence[float] = ()

    def apply(self, samples: Sequence[float], hz: int) -> Sequence[float]:
        """
        :param hz: 0 is off
        """
        if hz == self._hz:
            result = self._run(samples)
        elif not self._last:
            self._change(hz, samples[0])
            result = self._run(samples)
        else:
            # Fade from the old filter to the new one, because a sudden change is a
            # click. The new one gets the last audio first, so it's already settled.
            old = self._run(samples)
            self._change(hz, self._last[0])
            self._run(self._last)
            step = 1 / len(samples)
            result = [
                before + (after - before) * step * index
                for index, (before, after) in enumerate(zip(old, self._run(samples)), start=1)
            ]
        self._last = samples
        return result

    def _change(self, hz: int, first: float) -> None:
        """
        :param first: Starts as if it has always been this, because many microphones
            aren't at 0 when it's silent, and going there from 0 is a thump
        """
        self._hz = hz
        if hz == 0:
            return
        angle = 2 * math.pi * hz / SAMPLE_RATE
        cosine = math.cos(angle)
        # The Q of a Butterworth filter is 1 / sqrt(2)
        alpha = math.sin(angle) / math.sqrt(2)
        a0 = 1 + alpha
        middle = -(1 + cosine) if self._high else 1 - cosine
        b0 = b2 = abs(middle) / 2 / a0
        b1 = middle / a0
        a1 = -2 * cosine / a0
        a2 = (1 - alpha) / a0
        self._coefficients = (b0, b1, b2, a1, a2)

        output = 0 if self._high else first
        z2 = b2 * first - a2 * output
        self._state = (b1 * first - a1 * output + z2, z2)

    def _run(self, samples: Sequence[float]) -> Sequence[float]:
        if self._hz == 0:
            return samples
        b0, b1, b2, a1, a2 = self._coefficients
        z1, z2 = self._state
        result = []
        for sample in samples:
            output = b0 * sample + z1
            z1 = b1 * sample - a1 * output + z2
            z2 = b2 * sample - a2 * output
            result.append(output)
        self._state = (z1, z2)
        return result


class _Gain:
    """Makes it louder or quieter, and turns it down for a moment when it would be
    louder than what fits in a sample"""

    def __init__(self) -> None:
        self._gain: float | None = None
        # The loudest sample, slowly forgotten
        self._peak = 0.0

    def apply(self, samples: Sequence[float], gain_db: float) -> array:
        end = 10 ** (gain_db / 20)
        # Changes slowly during this chunk, because a sudden change is a click
        gain = end if self._gain is None else self._gain
        self._gain = end
        step = (end - gain) / len(samples)

        loudest = max(max(samples), -min(samples)) * max(gain, end)
        if loudest <= _LIMIT and self._peak <= _LIMIT:
            # The limiter has nothing to do
            self._peak = 0.0
            if step == 0:
                return array("h", [round(sample * gain) for sample in samples])
            return array("h", [round(sample * (gain + step * i)) for i, sample in enumerate(samples, start=1)])

        peak = self._peak
        result = array("h")
        for sample in samples:
            gain += step
            sample *= gain
            peak = max(peak * _LIMITER_RELEASE, sample, -sample)
            if peak > _LIMIT:
                sample *= _LIMIT / peak
            result.append(round(sample))
        self._peak = peak
        return result


class Filters:
    """Remembers the end of the last chunk, so use one for each recording"""

    def __init__(self) -> None:
        self._high_pass = _PassFilter(high=True)
        self._low_pass = _PassFilter(high=False)
        self._gain = _Gain()

    def apply(self, samples: array, settings: Settings) -> array:
        """
        :param samples: 16-bit, with at least one in it
        :param settings: Can be different every time
        """
        # The gain is last, so rumble that is removed anyway doesn't use the limiter
        filtered = self._high_pass.apply(samples, settings.high_pass_hz)
        filtered = self._low_pass.apply(filtered, settings.low_pass_hz)
        return self._gain.apply(filtered, settings.gain_db)
