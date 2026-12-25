"""These use a real client and server, connected through localhost"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import grpc

from cvc.transcription.backend.microphone.v1 import microphone_pb2, microphone_pb2_grpc
from transcription_microphone import service
from transcription_microphone.alsa import Microphone
from transcription_microphone.service import MAX_OPEN_STREAMS, POLLING_PERIOD, MicrophoneBackend

REQUEST = microphone_pb2.WatchAvailableMicrophonesRequest()


@asynccontextmanager
async def connect(implementation: MicrophoneBackend) -> AsyncIterator[microphone_pb2_grpc.MicrophoneBackendStub]:
    server = grpc.aio.server()
    microphone_pb2_grpc.add_MicrophoneBackendServicer_to_server(implementation, server)
    port = server.add_insecure_port("127.0.0.1:0")
    await server.start()
    try:
        async with grpc.aio.insecure_channel(f"127.0.0.1:{port}") as channel:
            yield microphone_pb2_grpc.MicrophoneBackendStub(channel)
    finally:
        await server.stop(grace=None)


async def first_status(stream: grpc.aio.UnaryStreamCall) -> grpc.StatusCode:
    """Every stream sends something right away, or is refused"""
    try:
        await stream.read()
    except grpc.aio.AioRpcError as error:
        return error.code()
    return grpc.StatusCode.OK


def test_watch_available_microphones(tmp_path: Path) -> None:
    async def run() -> None:
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path)) as client:
            stream = client.WatchAvailableMicrophones(REQUEST)

            async def ports() -> list[str]:
                return [microphone.port for microphone in (await stream.read()).microphones]

            assert await ports() == []

            # The port is linked last, like udev does
            (tmp_path / "by-path").mkdir()
            (tmp_path / "controlC1").touch()
            (tmp_path / "pcmC1D0c").touch()
            link = tmp_path / "by-path" / "usb-0:2"
            link.symlink_to("../controlC1")
            assert await ports() == ["usb-0:2"]

            link.unlink()
            assert await ports() == []

    asyncio.run(run())


def test_many_streams(tmp_path: Path) -> None:
    """Streams share the work of finding microphones, and there can't be too many"""
    scans = 0

    def find(sound_dir: Path) -> list[Microphone]:
        nonlocal scans
        scans += 1
        return []

    async def run() -> None:
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path, find)) as client:
            start = time.monotonic()
            streams = [client.WatchAvailableMicrophones(REQUEST) for _ in range(MAX_OPEN_STREAMS)]
            for stream in streams:
                assert await first_status(stream) == grpc.StatusCode.OK
            assert (
                await first_status(client.WatchAvailableMicrophones(REQUEST)) == grpc.StatusCode.RESOURCE_EXHAUSTED
            )

            # At most one for every half period, no matter how many streams there are
            await asyncio.sleep(2 * POLLING_PERIOD)
            assert 2 <= scans <= (time.monotonic() - start) / (POLLING_PERIOD / 2) + 1

            # Closing one makes room for another
            streams[0].cancel()
            while await first_status(replacement := client.WatchAvailableMicrophones(REQUEST)) != grpc.StatusCode.OK:
                await asyncio.sleep(0.01)
            replacement.cancel()

    asyncio.run(run())


def test_unable_to_find(tmp_path: Path) -> None:
    """Clients are told to try again, without the reason, and the stream is closed"""

    def find(sound_dir: Path) -> list[Microphone]:
        raise PermissionError("secret")

    async def run() -> None:
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path, find)) as client:
            # More than fit at once, so this also checks that they aren't counted anymore
            for _ in range(service.MAX_OPEN_STREAMS + 1):
                stream = client.WatchAvailableMicrophones(REQUEST)
                assert await first_status(stream) == grpc.StatusCode.UNAVAILABLE
                assert "secret" not in await stream.details()

    asyncio.run(run())
