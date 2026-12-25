"""Loads the environment variables"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Self


class ConfigError(Exception):
    """An environment variable is missing or isn't allowed"""


@dataclass(frozen=True)
class Config:
    # Port to listen on
    port: int

    # IP to listen on. All of them if it's None.
    ip: str | None = None

    # Where the settings of the microphones are saved
    settings_file: Path = Path("microphones.yaml")

    @property
    def address(self) -> str:
        """What to listen on, the way grpc wants it"""
        # [::] is every IPv6 and IPv4 address
        return f"{self.ip or '[::]'}:{self.port}"

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> Self:
        port = env.get("MICROPHONE_GRPC_PORT", "")
        if not (port.isascii() and port.isdigit() and 1 <= int(port) <= 65535):
            raise ConfigError(f"MICROPHONE_GRPC_PORT has to be a number from 1 to 65535, not {port!r}")
        return cls(
            port=int(port),
            ip=env.get("MICROPHONE_GRPC_IP") or None,
            settings_file=Path(env.get("MICROPHONE_SETTINGS_FILE") or cls.settings_file),
        )
