import math
from array import array

import pytest

from transcription_microphone.filters import SAMPLE_RATE, Filters
from transcription_microphone.settings import Settings

CHUNK = 640


def tone(hz: float, loudness: float, chunks: int, start: float = 0) -> list[array]:
    """Chunks of a sine

    :param start: Added to every sample
    """
    step = 2 * math.pi * hz / SAMPLE_RATE
    samples = array("h", [round(loudness * math.sin(step * i) + start) for i in range(chunks * CHUNK)])
    return [samples[i : i + CHUNK] for i in range(0, len(samples), CHUNK)]


def apply(chunks: list[array], *settings: Settings) -> array:
    """
    :param settings: For each chunk. The last one is used for the rest too.
    """
    filters = Filters()
    result = array("h")
    for index, chunk in enumerate(chunks):
        result += filters.apply(chunk, settings[min(index, len(settings) - 1)])
    return result


def loudness_db(samples: array, reference: float) -> float:
    """Loudness of a tone, compared to one with this loudness"""
    average = sum(sample * sample for sample in samples) / len(samples)
    return 20 * math.log10(math.sqrt(2 * average) / reference)


def sharpest(samples: array) -> int:
    """How sharp the sharpest corner is. A click is a lot sharper than a tone."""
    return max(abs(a - 2 * b + c) for a, b, c in zip(samples, samples[1:], samples[2:]))


def test_nothing_changes_by_default() -> None:
    chunks = tone(440, 32767, 5) + [array("h", [0, 1, -1, 32767, -32767])]
    assert apply(chunks, Settings()) == sum(chunks, array("h"))


@pytest.mark.parametrize(
    ("settings", "high", "cutoff"),
    [
        (Settings(high_pass_hz=20), True, 20),
        (Settings(high_pass_hz=100), True, 100),
        (Settings(high_pass_hz=500), True, 500),
        (Settings(low_pass_hz=3000), False, 3000),
        (Settings(low_pass_hz=7500), False, 7500),
    ],
)
def test_frequency_response(settings: Settings, high: bool, cutoff: int) -> None:
    """Compares it to a perfect second order Butterworth filter"""
    for hz in (25, 50, 100, 200, 500, 1000, 3000, 5000, 7000, 7500):
        # The bilinear transform moves the frequencies a bit, except the cutoff
        ratio = math.tan(math.pi * hz / SAMPLE_RATE) / math.tan(math.pi * cutoff / SAMPLE_RATE)
        expected = -10 * math.log10(1 + (1 / ratio if high else ratio) ** 4)
        if expected < -50:
            # Too quiet to measure
            continue
        # The first half is for settling
        result = apply(tone(hz, 16000, 50), settings)
        assert loudness_db(result[len(result) // 2 :], 16000) == pytest.approx(expected, abs=0.1), hz


@pytest.mark.parametrize("gain", [-20, -6, 6, 12.5])
def test_gain(gain: float) -> None:
    assert loudness_db(apply(tone(440, 5000, 10), Settings(gain)), 5000) == pytest.approx(gain, abs=0.05)


def test_limiter() -> None:
    result = apply(tone(440, 10000, 50), Settings(gain_db=40))
    assert -32767 <= min(result) and max(result) <= 32767
    # It's turned down, not cut off, because that would sound distorted
    settled = result[len(result) // 2 :]
    assert loudness_db(settled, 32767) == pytest.approx(0, abs=0.3)
    step = 2 * math.pi * 440 / SAMPLE_RATE
    real = sum(sample * math.sin(step * i) for i, sample in enumerate(settled, len(result) // 2))
    imaginary = sum(sample * math.cos(step * i) for i, sample in enumerate(settled, len(result) // 2))
    tone_power = 2 * (real**2 + imaginary**2) / len(settled) ** 2
    power = sum(sample * sample for sample in settled) / len(settled)
    assert 1 - tone_power / power < 0.001

    # A loud noise doesn't change what comes long after it
    quiet = apply(tone(440, 30000, 5) + tone(440, 1000, 50), Settings(gain_db=12))[-10 * CHUNK :]
    assert loudness_db(quiet, 1000) == pytest.approx(12, abs=0.05)


def test_limiter_ignores_rumble() -> None:
    """The high pass is before it, so a lot of rumble doesn't make speech quieter"""
    chunks = [
        array("h", [a + b for a, b in zip(rumble, speech)])
        for rumble, speech in zip(tone(20, 20000, 50), tone(1000, 2000, 50))
    ]
    result = apply(chunks, Settings(gain_db=12, high_pass_hz=500))
    assert loudness_db(result[len(result) // 2 :], 2000) == pytest.approx(12, abs=0.3)


@pytest.mark.parametrize(
    "after",
    [
        Settings(gain_db=12),
        Settings(gain_db=-20),
        Settings(high_pass_hz=500),
        Settings(low_pass_hz=3000),
        Settings(gain_db=12, high_pass_hz=300, low_pass_hz=4000),
    ],
)
def test_changes_dont_click(after: Settings) -> None:
    before = Settings(gain_db=3, high_pass_hz=50)
    # With an offset, because many microphones aren't at 0 when it's silent
    chunks = tone(300, 5000, 40, start=1000)
    changing = apply(chunks, *[before] * 10, *[after] * 10, before)
    steady = max(sharpest(apply(chunks, settings)) for settings in (before, after))
    assert sharpest(changing) <= steady * 1.1 + 2
    # And they are used right away
    now = apply(chunks, *[before] * 10, after)
    assert loudness_db(now[12 * CHUNK : 20 * CHUNK], 1000) == pytest.approx(
        loudness_db(apply(chunks, after)[12 * CHUNK : 20 * CHUNK], 1000), abs=0.1
    )


def test_no_thump_at_the_start() -> None:
    """A microphone that isn't at 0 when it's silent"""
    silence = [array("h", [3000] * CHUNK)] * 3
    assert set(apply(silence, Settings(high_pass_hz=20))) == {0}
    assert set(apply(silence, Settings(low_pass_hz=3000))) == {3000}
