"""These use ALSA's null device, which is always silent. Never a real microphone."""

import threading
import time
from array import array
from pathlib import Path
from uuid import UUID

import miniaudio
import pytest

from transcription_microphone import capture
from transcription_microphone.alsa import Microphone
from transcription_microphone.capture import CaptureError, open_microphone

MICROPHONE = Microphone(UUID(int=1), "usb-0:2", "Blue Yeti", card=12, device=3)

needs_alsa = pytest.mark.skipif(not capture.is_available(), reason="libasound.so.2 isn't installed")


def use_sound_cards(monkeypatch: pytest.MonkeyPatch, directory: Path, text: str) -> None:
    """Replaces every sound card that ALSA knows"""
    path = directory / "asound.conf"
    path.write_text(text)
    monkeypatch.setenv("ALSA_CONFIG_PATH", str(path))


@needs_alsa
def test_record(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_sound_cards(monkeypatch, tmp_path, "pcm.hw {\n@args [CARD DEV]\n@args.CARD { type integer }\n"
                    "@args.DEV { type integer }\ntype null\n}\n")
    received: list[array] = []
    enough = threading.Event()

    def on_samples(samples: array) -> None:
        received.append(samples)
        if len(received) == 5:
            enough.set()
        # The null device doesn't wait for anything
        time.sleep(0.01)

    for _ in range(2):
        received.clear()
        enough.clear()
        device = open_microphone(MICROPHONE, on_samples)
        assert enough.wait(5)
        device.close()
        assert {(samples.typecode, len(samples)) for samples in received} == {("h", 640)}
        after = len(received)
        time.sleep(0.1)
        assert len(received) == after


@needs_alsa
def test_unable_to_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    use_sound_cards(monkeypatch, tmp_path, "")
    with pytest.raises(CaptureError):
        open_microphone(MICROPHONE, lambda samples: None)


def test_opens_the_right_sound_card(monkeypatch: pytest.MonkeyPatch) -> None:
    names = []

    def capture_device(device_id: object, **options: object) -> None:
        names.append(miniaudio.ffi.string(miniaudio.ffi.cast("char *", device_id)))
        raise miniaudio.MiniaudioError("fake")

    monkeypatch.setattr(miniaudio, "CaptureDevice", capture_device)
    with pytest.raises(CaptureError):
        open_microphone(MICROPHONE, lambda samples: None)
    assert names == [b"hw:12,3"]
