import errno
from pathlib import Path

import pytest

from transcription_microphone import alsa


def plug_in(sound_dir: Path, number: int, pcm: list[str], *ports: str) -> None:
    """Makes the files of a sound card

    :param pcm: Its devices, for example D0c for one that records and D0p for one that plays
    :param ports: The links to it
    """
    by_path = sound_dir / "by-path"
    by_path.mkdir(exist_ok=True)
    for file in [f"controlC{number}", *(f"pcmC{number}{device}" for device in pcm)]:
        (sound_dir / file).touch()
    for port in ports:
        (by_path / port).symlink_to(f"../controlC{number}")


def read_name(control: Path) -> str:
    """Knows the names of the fake sound cards"""
    errors = {"controlC5": errno.EACCES, "controlC6": errno.ENODEV, "controlC7": errno.ENOENT}
    if control.name in errors:
        raise OSError(errors[control.name], "fake")
    return "" if control.name == "controlC4" else "Blue Yeti"


def test_no_sound_cards(tmp_path: Path) -> None:
    assert alsa.find_microphones(tmp_path) == []
    assert alsa.find_microphones(tmp_path / "missing") == []


def test_find_microphones(tmp_path: Path) -> None:
    plug_in(tmp_path, 10, ["D0p", "D1c"], "usb-0:9")
    plug_in(tmp_path, 1, ["D0c"], "pci-usb-0:2", "pci-usbv2-0:2")
    plug_in(tmp_path, 2, ["D0p"], "speaker")
    plug_in(tmp_path, 4, ["D0c"], "port-4")
    plug_in(tmp_path, 5, ["D0c"], "port-5")
    plug_in(tmp_path, 6, ["D0c"], "port-6-unplugged")
    plug_in(tmp_path, 7, ["D0c"], "port-7-unplugged")
    plug_in(tmp_path, 8, ["D0c"])  # without a port

    microphones = alsa.find_microphones(tmp_path, read_name)
    assert [(microphone.port, microphone.name) for microphone in microphones] == [
        ("pci-usb-0:2", "Blue Yeti"),
        ("port-4", alsa.UNKNOWN_NAME),
        ("port-5", alsa.UNKNOWN_NAME),
        ("usb-0:9", "Blue Yeti"),
    ]


def test_card_and_device(tmp_path: Path) -> None:
    """Otherwise we would record from the wrong microphone"""
    plug_in(tmp_path, 1, ["D0c"], "a")
    plug_in(tmp_path, 12, ["D0p", "D10c", "D2c", "D3c"], "b")
    microphones = alsa.find_microphones(tmp_path, read_name)
    assert [(microphone.card, microphone.device) for microphone in microphones] == [(1, 0), (12, 2)]


def test_uuid_only_depends_on_the_port(tmp_path: Path) -> None:
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    plug_in(first, 1, ["D0c"], "pci-usb-0:2")
    plug_in(first, 3, ["D0c"], "usb-0:9")
    plug_in(second, 4, ["D0c"], "pci-usb-0:2")

    microphones = alsa.find_microphones(first, read_name)
    assert microphones[0].uuid != microphones[1].uuid
    assert alsa.find_microphones(second, read_name)[0].uuid == microphones[0].uuid
    # Rooms save this, so it can't ever change
    assert str(microphones[0].uuid) == "d6be6934-c494-5c5c-8569-d40ae661b3bc"


def test_card_info(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Checks the request against the kernel's, which can't be imported"""

    def ioctl(device: int, request: int, info: bytearray) -> int:
        assert request == 0x81785501
        assert len(info) == 376
        info[40:52] = b" Bl\xffue Yeti\0x"
        return 0

    monkeypatch.setattr(alsa.fcntl, "ioctl", ioctl)
    control = tmp_path / "controlC0"
    control.touch()
    assert alsa.read_card_name(control) == "Blue Yeti"
