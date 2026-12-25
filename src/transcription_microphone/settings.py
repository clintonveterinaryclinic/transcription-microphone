"""The settings of each microphone, in a YAML file that people can edit too"""

import logging
import os
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, replace
from io import StringIO
from pathlib import Path
from uuid import UUID

from ruamel.yaml import YAML
from ruamel.yaml.comments import CommentedMap
from ruamel.yaml.error import YAMLError

from .alsa import Microphone

logger = logging.getLogger(__name__)

# What a new file starts with
_HEADER = """\
# The settings of every microphone on this computer. Changes are used right away,
# also while audio is being streamed. If there is a mistake in this file, the last
# settings without one stay in use, and the log says what is wrong.
#
# gain_db: How much louder to make it, from -20 to 40. Negative makes it quieter.
# high_pass_hz: Removes everything lower than this, from 20 to 500. 0 is off.
# low_pass_hz: Removes everything higher than this, from 3000 to 7500. 0 is off.
#
# Each microphone is under its UUID, which belongs to the port it's plugged into.
# New ones are added by themselves.
"""

# Everything is under this, so there is room for other settings later
_MICROPHONES = "microphones"

# How long the file has to stay the same before it's read, in seconds. Editors
# empty it before they write it, and an empty file would turn everything off.
_SETTLE_TIME = 0.1


@dataclass(frozen=True)
class Settings:
    """What to do with the audio of a microphone. By default, nothing."""

    gain_db: float = 0
    high_pass_hz: int = 0
    low_pass_hz: int = 0


class MistakeError(Exception):
    """The settings file has something in it that isn't allowed"""


def find_mistakes(values: Mapping[str, object]) -> dict[str, str]:
    """Checks settings, and gets what is wrong with each of them. Empty if they are fine.

    :param values: By their name in Settings. They can be anything, because people type them.
    """
    mistakes = {}
    for name, value in values.items():
        is_number = isinstance(value, int | float) and not isinstance(value, bool)
        is_whole = is_number and isinstance(value, int)
        match name:
            case "gain_db":
                if not (is_number and -20 <= value <= 40):
                    mistakes[name] = "Gain has to be from -20 to 40 dB"
            case "high_pass_hz":
                if not (is_whole and (value == 0 or 20 <= value <= 500)):
                    mistakes[name] = "High pass has to be a whole number from 20 to 500 Hz, or 0 to turn it off"
            case "low_pass_hz":
                if not (is_whole and (value == 0 or 3000 <= value <= 7500)):
                    mistakes[name] = "Low pass has to be a whole number from 3000 to 7500 Hz, or 0 to turn it off"
            case _:
                mistakes[name] = "There is no setting with this name"
    return mistakes


def _parse(document: object) -> dict[UUID, Settings]:
    """Gets the settings from what is in the file, or raises a MistakeError"""
    if document is None:
        return {}
    if not isinstance(document, dict) or set(document) - {_MICROPHONES}:
        raise MistakeError(f"Everything has to be under {_MICROPHONES}")
    sections = document.get(_MICROPHONES)
    if sections is None:
        return {}
    if not isinstance(sections, dict):
        raise MistakeError(f"{_MICROPHONES} has to have a section for each microphone")

    settings = {}
    for key, values in sections.items():
        try:
            uuid = UUID(str(key))
        except ValueError:
            raise MistakeError(f"{key} isn't the UUID of a microphone") from None
        if uuid in settings:
            raise MistakeError(f"{key} is in it twice")
        if values is None:
            values = {}
        if not isinstance(values, dict):
            raise MistakeError(f"The section of {key} has to have settings in it")
        if mistakes := find_mistakes(values):
            raise MistakeError("; ".join(f"{name} of {key}: {mistake}" for name, mistake in mistakes.items()))
        settings[uuid] = Settings(**values)
    return settings


class SettingsFile:
    """Keeps the settings the same as the file. Can be used from more than one thread.

    Only get is fast. The others use the disk, so call them in a thread.
    """

    def __init__(self, path: Path) -> None:
        # The real file, because replacing a link would leave the file it's to behind
        self._path = Path(os.path.realpath(path))
        self._yaml = YAML()
        self._yaml.preserve_quotes = True
        self._yaml.width = 1000

        # Only for reading and writing the file. get doesn't need it, because
        # _settings is replaced as a whole.
        self._lock = threading.Lock()
        self._settings: dict[UUID, Settings] = {}
        self._mistake: str | None = None
        self._loaded: tuple[int, ...] | None = None
        self._unable_to_write: str | None = None
        with self._lock:
            self._load()

    def get(self, uuid: UUID) -> Settings:
        """Gets the settings that a microphone has right now"""
        return self._settings.get(uuid, Settings())

    def reload(self) -> None:
        """Loads the file again if it changed. Doesn't raise anything, mistakes are logged."""
        with self._lock:
            self._reload()

    def update(self, microphone: Microphone, changes: Mapping[str, float]) -> Settings:
        """Changes some settings of a microphone, and saves them

        Raises a MistakeError if the file already has a mistake in it, because saving
        could lose what someone is typing. Raises an OSError if it can't be saved.

        :param changes: By their name in Settings. Check them with find_mistakes first.
        """
        with self._lock:
            self._reload()
            if self._mistake is not None:
                raise MistakeError(self._mistake)
            before = self._settings.get(microphone.uuid)
            after = replace(before or Settings(), **changes)
            if after != before:
                self._save([microphone], {microphone.uuid: changes})
                logger.info("Settings of microphone %s: %s", microphone.uuid, after)
            return after

    def add_missing(self, microphones: Iterable[Microphone]) -> None:
        """Adds a section for every microphone that doesn't have one, so people only
        have to fill it in. Doesn't raise anything, it works without them too."""
        with self._lock:
            missing = [microphone for microphone in microphones if microphone.uuid not in self._settings]
            if not missing:
                return
            self._reload()
            missing = [microphone for microphone in missing if microphone.uuid not in self._settings]
            if not missing or self._mistake is not None:
                return
            try:
                self._save(missing, {})
            except OSError as error:
                # This is tried again every time, so only log it once
                if str(error) != self._unable_to_write:
                    logger.error("Unable to add new microphones to the settings file: %s", error)
                self._unable_to_write = str(error)
            else:
                self._unable_to_write = None

    def _signature(self) -> tuple[int, ...] | None:
        """Changes when the file does. None if it can't be found."""
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return (stat.st_mtime_ns, stat.st_size, stat.st_ino)

    def _reload(self) -> None:
        current = self._signature()
        if current == self._loaded:
            return
        # Not forever, in case something keeps writing to it
        for _ in range(20):
            last = current
            time.sleep(_SETTLE_TIME)
            current = self._signature()
            if current == last:
                break
        self._load()

    def _read(self) -> CommentedMap | None:
        """Reads the file, with its comments. None if there is nothing in it."""
        try:
            return self._yaml.load(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return None

    def _load(self) -> None:
        # First, so a change while it's being read is noticed the next time
        self._loaded = self._signature()
        try:
            settings = _parse(self._read())
        except (MistakeError, YAMLError, OSError, ValueError) as error:
            self._mistake = str(error)
            logger.error("Unable to use the settings file %s, so nothing changed: %s", self._path, error)
            return

        self._mistake = None
        for uuid in self._settings.keys() | settings.keys():
            before, after = self._settings.get(uuid, Settings()), settings.get(uuid, Settings())
            if before != after:
                logger.info("Settings of microphone %s: %s", uuid, after)
        self._settings = settings

    def _save(self, microphones: Iterable[Microphone], changes: Mapping[UUID, Mapping[str, float]]) -> None:
        """Writes changes to the file, and keeps everything else in it

        :param microphones: The ones that need a section
        """
        document = self._read()
        if document is None:
            # There can still be comments in it
            text = self._path.read_text(encoding="utf-8").strip() if self._path.exists() else ""
            document = self._yaml.load(f"{text or _HEADER.strip()}\n{_MICROPHONES}:\n")
        if document.get(_MICROPHONES) is None:
            document[_MICROPHONES] = CommentedMap()
        sections = document[_MICROPHONES]
        sections.fa.set_block_style()

        # People can write a UUID in more than one way
        keys = {UUID(str(key)): key for key in sections}
        for microphone in microphones:
            key = keys.get(microphone.uuid, str(microphone.uuid))
            if sections.get(key) is None:
                is_new = key not in sections
                sections[key] = CommentedMap(asdict(Settings()))
                if is_new:
                    comment = f"{microphone.name}, plugged into {microphone.port}"
                    sections.yaml_set_comment_before_after_key(key, before=comment, indent=2)
            sections[key].update(changes.get(microphone.uuid, {}))

        text = StringIO()
        self._yaml.dump(document, text)
        settings = _parse(self._yaml.load(text.getvalue()))
        self._replace(text.getvalue())
        self._loaded = self._signature()
        self._settings = settings

    def _replace(self, text: str) -> None:
        """Replaces the file at once, so it's never half written, even without power"""
        mode = self._path.stat().st_mode & 0o777 if self._path.exists() else 0o644
        descriptor, temporary = tempfile.mkstemp(dir=self._path.parent, prefix=f".{self._path.name}.")
        try:
            with open(descriptor, "w", encoding="utf-8") as file:
                file.write(text)
                file.flush()
                os.fchmod(file.fileno(), mode)
                os.fsync(file.fileno())
            os.replace(temporary, self._path)
        except BaseException:
            os.unlink(temporary)
            raise
