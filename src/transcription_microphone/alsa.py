"""Finds the microphones that are plugged into this computer"""

import errno
import fcntl
import os
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

# Where Linux puts the sound devices
SOUND_DIR = Path("/dev/snd")

# Name of a microphone that we can't get the real one of
UNKNOWN_NAME = "Unknown microphone"

# Namespace of the UUIDs that are made from a port. Changing it changes the UUID
# of every microphone, so rooms wouldn't find theirs anymore.
_PORT_NAMESPACE = uuid.UUID("5d0c5b0e-7a0e-4c39-9a39-0b6f6f3c9a11")

# What a control device is called, with the number of its sound card
_CONTROL_DEVICE = re.compile(r"controlC([0-9]+)")

# struct snd_ctl_card_info in sound/asound.h. It only has ints and chars, so it's
# the same on 32-bit and 64-bit computers.
_CARD_INFO_SIZE = 376
_CARD_INFO_NAME = slice(40, 72)

# SNDRV_CTL_IOCTL_CARD_INFO in sound/asound.h: _IOR('U', 0x01, struct snd_ctl_card_info)
_CARD_INFO_REQUEST = 2 << 30 | _CARD_INFO_SIZE << 16 | ord("U") << 8 | 0x01


@dataclass(frozen=True)
class Microphone:
    """A sound card that can record"""

    # Made from the port, so it's always the same for the same port
    uuid: uuid.UUID

    # Port it's plugged into, for example pci-0000:00:14.0-usb-0:2:1.0
    port: str

    # Human readable, for example Blue Yeti
    name: str

    # What Linux calls it right now. Can be different every time it's plugged in.
    card: int
    device: int


def read_card_name(control: Path) -> str:
    """Asks a sound card for its name

    /proc/asound has it too, but Docker hides that from containers.

    :param control: For example /dev/snd/controlC0
    """
    info = bytearray(_CARD_INFO_SIZE)
    device = os.open(control, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        fcntl.ioctl(device, _CARD_INFO_REQUEST, info)
    finally:
        os.close(device)
    name, _, _ = bytes(info[_CARD_INFO_NAME]).partition(b"\0")
    return name.decode(errors="ignore").strip()


def find_microphones(sound_dir: Path, read_name: Callable[[Path], str] = read_card_name) -> list[Microphone]:
    """Finds every microphone that is plugged in, sorted by port

    Sound cards that can't record are left out.

    :param sound_dir: See SOUND_DIR
    :param read_name: Gets the name of a sound card from its control device
    """
    # Links from the port of every sound card to its control device, made by udev
    by_path = sound_dir / "by-path"
    try:
        ports = sorted(os.listdir(by_path))
        devices = os.listdir(sound_dir)
    except FileNotFoundError:
        # It only exists if there is a sound card
        return []

    microphones = []
    found = set()
    for port in ports:
        # Anything in here can be unplugged at any time, so skip what is gone
        try:
            target = os.readlink(by_path / port)
        except OSError:
            continue
        control = _CONTROL_DEVICE.fullmatch(os.path.basename(target))
        # Newer versions of udev make two links for a USB port, with usb and usbv2
        # in the name. They are sorted, so this always keeps the usb one.
        if control is None or control[1] in found:
            continue

        # The names of devices that can record end with a c, for capture. For example pcmC1D0c.
        numbers = [re.fullmatch(rf"pcmC{control[1]}D([0-9]+)c", device) for device in devices]
        recording = [int(number[1]) for number in numbers if number]
        if not recording:
            continue

        try:
            name = read_name(sound_dir / control[0])
        except OSError as error:
            if error.errno in (errno.ENOENT, errno.ENODEV):
                continue
            name = ""
        found.add(control[1])
        microphones.append(
            Microphone(
                uuid=uuid.uuid5(_PORT_NAMESPACE, port),
                port=port,
                name=name or UNKNOWN_NAME,
                card=int(control[1]),
                # Most sound cards only have one. If there are more, the first is the main one.
                device=min(recording),
            )
        )
    return microphones
