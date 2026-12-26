"""These use a real client and server, connected through localhost"""

import asyncio
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from uuid import UUID

import grpc

from cvc.transcription.backend.microphone.v1 import microphone_pb2, microphone_pb2_grpc
from cvc.transcription.util import problem_pb2
from transcription_microphone import service
from transcription_microphone.alsa import Microphone
from transcription_microphone.service import MAX_OPEN_STREAMS, POLLING_PERIOD, MicrophoneBackend
from transcription_microphone.settings import SettingsFile

REQUEST = microphone_pb2.WatchAvailableMicrophonesRequest()
YETI = Microphone(UUID("d6be6934-c494-5c5c-8569-d40ae661b3bc"), "pci-usb-0:2", "Blue Yeti", card=1, device=0)


def settings_in(directory: Path) -> SettingsFile:
    return SettingsFile(directory / "microphones.yaml")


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
        await implementation.close()


async def first_status(stream: grpc.aio.UnaryStreamCall) -> grpc.StatusCode:
    """Every stream sends something right away, or is refused"""
    try:
        await stream.read()
    except grpc.aio.AioRpcError as error:
        return error.code()
    return grpc.StatusCode.OK


def test_watch_available_microphones(tmp_path: Path) -> None:
    async def run() -> None:
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path, settings_in(tmp_path))) as client:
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
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path, settings_in(tmp_path), find)) as client:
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
        async with asyncio.timeout(30), connect(MicrophoneBackend(tmp_path, settings_in(tmp_path), find)) as client:
            # More than fit at once, so this also checks that they aren't counted anymore
            for _ in range(service.MAX_OPEN_STREAMS + 1):
                stream = client.WatchAvailableMicrophones(REQUEST)
                assert await first_status(stream) == grpc.StatusCode.UNAVAILABLE
                assert "secret" not in await stream.details()

    asyncio.run(run())


def test_settings(tmp_path: Path) -> None:
    """Changes from a request and from the file are both sent to streams"""

    async def run() -> None:
        path = tmp_path / "microphones.yaml"
        backend = MicrophoneBackend(tmp_path, SettingsFile(path), lambda _: [YETI])
        async with asyncio.timeout(30), connect(backend) as client:
            watching = asyncio.create_task(backend.watch_settings())
            stream = client.WatchAvailableMicrophones(REQUEST)

            async def settings() -> tuple[float, int, int]:
                [microphone] = (await stream.read()).microphones
                assert microphone.HasField("settings")
                return (microphone.settings.gain_db, microphone.settings.high_pass_hz, microphone.settings.low_pass_hz)

            assert await settings() == (0, 0, 0)

            response = await client.UpdateMicrophoneSettings(
                microphone_pb2.UpdateMicrophoneSettingsRequest(
                    microphone_uuid=str(YETI.uuid), gain_db=6.1, high_pass_hz=80
                )
            )
            assert response.microphone.name == "Blue Yeti"
            assert response.microphone.settings.gain_db == 6.1
            assert await settings() == (6.1, 80, 0)
            assert "gain_db: 6.1\n" in path.read_text()

            # A mistake doesn't change anything, and fixing it is enough
            path.write_text(path.read_text().replace("gain_db: 6.1", "gain_db: 600"))
            await asyncio.sleep(1)
            response = await client.UpdateMicrophoneSettings(
                microphone_pb2.UpdateMicrophoneSettingsRequest(microphone_uuid=str(YETI.uuid), gain_db=1)
            )
            assert [problem.problem_type for problem in response.problems.problems] == [problem_pb2.UNAVAILABLE]
            path.write_text(path.read_text().replace("gain_db: 600", "gain_db: 7"))
            assert await settings() == (7, 80, 0)

            # 0 turns it off, and isn't the same as leaving it out
            await client.UpdateMicrophoneSettings(
                microphone_pb2.UpdateMicrophoneSettingsRequest(microphone_uuid=str(YETI.uuid), high_pass_hz=0)
            )
            assert await settings() == (7, 0, 0)
            assert not watching.done()
            watching.cancel()

    asyncio.run(run())


def test_refused_settings(tmp_path: Path) -> None:
    async def run() -> None:
        async with asyncio.timeout(30), connect(
            MicrophoneBackend(tmp_path, settings_in(tmp_path), lambda _: [YETI])
        ) as client:

            async def problems(uuid: str, **changes: float) -> list[tuple[int, int]]:
                request = microphone_pb2.UpdateMicrophoneSettingsRequest(microphone_uuid=uuid, **changes)
                response = await client.UpdateMicrophoneSettings(request)
                return [(problem.problem_type, problem.field) for problem in response.problems.problems]

            invalid = problem_pb2.INVALID_INPUT
            assert await problems("", gain_db=100) == [(invalid, problem_pb2.MICROPHONE_UUID)]
            assert await problems(str(YETI.uuid), gain_db=41, high_pass_hz=1, low_pass_hz=1) == [
                (invalid, problem_pb2.GAIN_DB),
                (invalid, problem_pb2.HIGH_PASS_HZ),
                (invalid, problem_pb2.LOW_PASS_HZ),
            ]
            assert await problems(str(UUID(int=1)), gain_db=1) == [
                (problem_pb2.NOT_FOUND, problem_pb2.MICROPHONE_UUID)
            ]
            assert not (tmp_path / "microphones.yaml").exists()

    asyncio.run(run())
