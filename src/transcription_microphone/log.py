"""Logging, in the same format as the transcription server. Only has colors in a terminal."""

import logging
import sys

_RESET = "\033[0m"
_GRAY = "\033[90m"
_COLORS = {
    logging.DEBUG: "\033[36m",
    logging.INFO: "\033[32m",
    logging.WARNING: "\033[33m",
    logging.ERROR: "\033[31m",
}
_NAMES = {logging.WARNING: "WARN"}


class _Formatter(logging.Formatter):
    def __init__(self, colors: bool) -> None:
        super().__init__()
        self._colors = colors

    def format(self, record: logging.LogRecord) -> str:
        color, gray, reset = (_COLORS.get(record.levelno, ""), _GRAY, _RESET) if self._colors else ("", "", "")
        name = _NAMES.get(record.levelno, record.levelname)
        time = self.formatTime(record, "%H:%M:%S")
        message = record.getMessage()
        if record.exc_info:
            message += "\n" + self.formatException(record.exc_info)
        return f"{color}[{name}]{reset}\t{gray}[{time}] {record.filename}:{record.lineno}{reset} {message}"


def setup() -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(_Formatter(colors=sys.stdout.isatty()))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    # Only our own debug messages, not the ones of libraries
    logging.getLogger(__package__).setLevel(logging.DEBUG)
