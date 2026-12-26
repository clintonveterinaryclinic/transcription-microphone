"""Records from a sound card"""

import ctypes
import logging
from array import array
from collections.abc import Callable, Generator
from typing import Protocol

import miniaudio

from .alsa import Microphone
from .filters import SAMPLE_RATE

logger = logging.getLogger(__name__)

# How much audio we get at once, in milliseconds
_PERIOD = 40

# How many of those the sound card can keep when we are too busy to take them. It
# doesn't add a delay.
_PERIODS = 10


class CaptureError(Exception):
    """The microphone can't be used. The message can be shown to users."""


class Device(Protocol):
    """A sound card that is recording"""

    def close(self) -> None: ...


# Gets 16-bit mono audio of SAMPLE_RATE, in a thread of the sound card
OnSamples = Callable[[array], None]


def is_available() -> bool:
    """If the library that is needed to record is installed. It isn't in the binary,
    because it has to fit the settings of the operating system."""
    try:
        ctypes.CDLL("libasound.so.2")
    except OSError:
        return False
    return True


def _pass_on(on_samples: OnSamples) -> Generator[None, array, None]:
    """What miniaudio wants instead of a function"""
    while True:
        samples = yield
        try:
            on_samples(samples)
        except Exception:
            # miniaudio would hide this. No audio is sent after this, so the streams end.
            logger.exception("Problem with the audio of a microphone")
            return


def open_microphone(microphone: Microphone, on_samples: OnSamples) -> Device:
    """Starts recording, until the device is closed. Both can take a while, so call
    them in a thread. Raises a CaptureError if it can't be used.

    If the microphone is unplugged, on_samples just isn't called anymore. miniaudio
    doesn't report it.
    """
    # Always the sound card itself. miniaudio would rather use ALSA's dsnoop, but it
    # can crash when a microphone is unplugged from that.
    name = f"hw:{microphone.card},{microphone.device}".encode() + b"\0"
    device_id = miniaudio.ffi.new("ma_device_id *")
    miniaudio.ffi.buffer(device_id)[: len(name)] = name

    callback = _pass_on(on_samples)
    next(callback)
    device = None
    try:
        # Converts it to what we want if the sound card can't do that
        device = miniaudio.CaptureDevice(
            input_format=miniaudio.SampleFormat.SIGNED16,
            nchannels=1,
            sample_rate=SAMPLE_RATE,
            buffersize_msec=_PERIOD,
            device_id=device_id,
            callback_periods=_PERIODS,
            backends=[miniaudio.Backend.ALSA],
        )
        device.start(callback)
    except miniaudio.MiniaudioError as error:
        if device is not None:
            device.close()
        logger.error("Unable to open %s of microphone %s: %s", name[:-1].decode(), microphone.uuid, error)
        raise CaptureError("Unable to use the microphone. Another program could be using it.") from error
    return device
