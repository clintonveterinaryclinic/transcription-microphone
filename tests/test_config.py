from pathlib import Path

import pytest

from transcription_microphone.config import Config, ConfigError


def test_settings_file() -> None:
    env = {"MICROPHONE_GRPC_PORT": "1"}
    assert Config.from_env(env).settings_file == Path("microphones.yaml")
    assert Config.from_env(env | {"MICROPHONE_SETTINGS_FILE": "/a/b.yaml"}).settings_file == Path("/a/b.yaml")


def test_address() -> None:
    assert Config.from_env({"MICROPHONE_GRPC_PORT": "50051"}).address == "[::]:50051"
    env = {"MICROPHONE_GRPC_PORT": "8082", "MICROPHONE_GRPC_IP": "127.0.0.1"}
    assert Config.from_env(env).address == "127.0.0.1:8082"
    # Set but empty is the same as not set
    assert Config.from_env(env | {"MICROPHONE_GRPC_IP": ""}).address == "[::]:8082"


@pytest.mark.parametrize("env", [{}, *({"MICROPHONE_GRPC_PORT": port} for port in ("", "0", "65536", "-1", "abc", "²"))])
def test_bad_port(env: dict[str, str]) -> None:
    with pytest.raises(ConfigError, match="MICROPHONE_GRPC_PORT"):
        Config.from_env(env)
