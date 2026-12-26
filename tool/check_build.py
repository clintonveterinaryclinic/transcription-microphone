"""Starts dist/transcription-microphone, and checks that it answers

Run it after tool/build.py. It doesn't need a microphone.
"""

import os
import platform
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

import grpc

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from cvc.transcription.backend.microphone.v1 import microphone_pb2, microphone_pb2_grpc

# It unpacks itself first, which can be slow
TIMEOUT = 60


def main() -> int:
    with socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
    with tempfile.TemporaryDirectory() as directory:
        # Without the PATH, so it can't use the Python that is installed here
        environment = {
            "MICROPHONE_GRPC_IP": "127.0.0.1",
            "MICROPHONE_GRPC_PORT": str(port),
            "MICROPHONE_SETTINGS_FILE": str(Path(directory) / "microphones.yaml"),
            "TMPDIR": directory,
        }
        server = subprocess.Popen([ROOT / "dist" / "transcription-microphone"], env=environment, cwd=directory)
        try:
            with grpc.insecure_channel(f"127.0.0.1:{port}") as channel:
                backend = microphone_pb2_grpc.MicrophoneBackendStub(channel)
                request = microphone_pb2.WatchAvailableMicrophonesRequest()
                stream = backend.WatchAvailableMicrophones(request, timeout=TIMEOUT, wait_for_ready=True)
                next(iter(stream))
                stream.cancel()
        except grpc.RpcError as error:
            print(f"It doesn't answer: {error.code()}", file=sys.stderr)
            return 1
        finally:
            server.terminate()
            try:
                stopped = server.wait(20)
            except subprocess.TimeoutExpired:
                server.kill()
                stopped = None
    if stopped != 0:
        print(f"It answers, but doesn't stop like it should: {stopped}", file=sys.stderr)
        return 1
    print(f"It works on {platform.machine()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
