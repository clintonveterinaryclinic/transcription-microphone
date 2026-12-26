"""StreamAudio with a fake sound card, and a real client and server"""

import asyncio
import threading
import time
from array import array
from collections.abc import Callable
from pathlib import Path
from uuid import UUID

import grpc
import pytest

from cvc.transcription.backend.microphone.v1 import microphone_pb2
from test_service import YETI, connect, first_status
from transcription_microphone import service
from transcription_microphone.alsa import Microphone
from transcription_microphone.capture import CaptureError, OnSamples
from transcription_microphone.listeners import CHUNK_SIZE, MAX_WAITING_CHUNKS, SILENCE_TIMEOUT, Listeners
from transcription_microphone.service import MicrophoneBackend
from transcription_microphone.settings import SettingsFile

REQUEST = microphone_pb2.StreamAudioRequest(microphone_uuid=str(YETI.uuid))


class FakeCard:
    """Counts up while it's open, from its own thread like a real one"""

    def __init__(self, period: float = 0.01) -> None:
        self.period = period
        self.opened: list[Microphone] = []
        self.closed = 0
        self.unplugged = threading.Event()

    @property
    def is_open(self) -> bool:
        return len(self.opened) > self.closed

    def open(self, microphone: Microphone, on_samples: OnSamples) -> "FakeCard":
        assert not self.is_open
        self.opened.append(microphone)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, args=[on_samples])
        self._thread.start()
        return self

    def _run(self, on_samples: OnSamples) -> None:
        count = 0
        while not self._stop.wait(self.period):
            if not self.unplugged.is_set():
                on_samples(array("h", [(count + i) % 30000 for i in range(CHUNK_SIZE)]))
                count += CHUNK_SIZE

    def close(self) -> None:
        self._stop.set()
        self._thread.join()
        self.closed += 1


async def until(condition: Callable[[], bool]) -> None:
    async with asyncio.timeout(5):
        while not condition():
            await asyncio.sleep(0.01)


async def read(stream: grpc.aio.UnaryStreamCall) -> tuple[int, array]:
    chunk = (await stream.read()).chunk
    samples = array("h", chunk.samples)
    assert 0 < len(samples) <= 1600
    return chunk.first_sample, samples


def backend_with(card: FakeCard, directory: Path, *microphones: Microphone) -> MicrophoneBackend:
    settings = SettingsFile(directory / "microphones.yaml")
    return MicrophoneBackend(directory, settings, lambda _: list(microphones), card.open)


def test_two_listeners(tmp_path: Path) -> None:
    async def run() -> None:
        card = FakeCard()
        async with asyncio.timeout(30), connect(backend_with(card, tmp_path, YETI)) as client:
            first = client.StreamAudio(REQUEST)
            expected = 0
            for _ in range(20):
                position, samples = await read(first)
                assert position == expected == samples[0]
                expected += len(samples)

            # Shares the sound card, and starts at 0 too
            second = client.StreamAudio(REQUEST)
            position, samples = await read(second)
            assert position == 0
            assert samples[0] > 0
            assert (await read(second))[0] == len(samples)

            # The other one doesn't notice that it leaves
            first.cancel()
            for _ in range(20):
                await read(second)
            assert card.opened == [YETI]
            assert card.is_open

            second.cancel()
            await until(lambda: not card.is_open)

            # Opens it again, with nothing left from the last time
            position, samples = await read(third := client.StreamAudio(REQUEST))
            assert (position, samples[0]) == (0, 0)
            third.cancel()
            await until(lambda: not card.is_open)
            assert len(card.opened) == 2

    asyncio.run(run())


def test_leaving_while_it_opens_and_closes(tmp_path: Path) -> None:
    class SlowCard(FakeCard):
        def open(self, microphone: Microphone, on_samples: OnSamples) -> FakeCard:
            time.sleep(0.05)
            return super().open(microphone, on_samples)

        def close(self) -> None:
            time.sleep(0.05)
            super().close()

    async def run() -> None:
        card = SlowCard()
        async with asyncio.timeout(30), connect(backend_with(card, tmp_path, YETI)) as client:
            for delay in range(0, 120, 10):
                stream = client.StreamAudio(REQUEST)
                await asyncio.sleep(delay / 1000)
                stream.cancel()
            # FakeCard checks that it's never opened twice at once
            assert (await read(stream := client.StreamAudio(REQUEST)))[0] == 0
            stream.cancel()
            await until(lambda: not card.is_open)

    asyncio.run(run())


def test_unplugged(tmp_path: Path) -> None:
    async def run() -> None:
        card = FakeCard()
        async with asyncio.timeout(30), connect(backend_with(card, tmp_path, YETI)) as client:
            streams = [client.StreamAudio(REQUEST) for _ in range(2)]
            for stream in streams:
                await read(stream)
            card.unplugged.set()
            start = time.monotonic()
            for stream in streams:
                with pytest.raises(grpc.aio.AioRpcError) as error:
                    while True:
                        await read(stream)
                assert error.value.code() == grpc.StatusCode.UNAVAILABLE
            assert SILENCE_TIMEOUT - 0.5 < time.monotonic() - start < 2
            await until(lambda: not card.is_open)

            # Plugged in again
            card.unplugged.clear()
            assert (await read(client.StreamAudio(REQUEST)))[0] == 0

    asyncio.run(run())


def test_slow_listener(tmp_path: Path) -> None:
    """Loses the oldest audio, instead of getting further behind"""

    async def run() -> None:
        card = FakeCard(period=0.001)
        listeners = Listeners(SettingsFile(tmp_path / "microphones.yaml"), card.open)
        async with asyncio.timeout(30):
            with listeners.listen(YETI) as slow, listeners.listen(YETI) as fast:
                position, samples = await slow.read()
                assert position == 0
                expected = 0
                for _ in range(5 * MAX_WAITING_CHUNKS):
                    position, samples = await fast.read()
                    assert position == expected
                    expected += len(samples) // 2

                position, samples = await slow.read()
                assert position > CHUNK_SIZE
                # It really is the audio from there
                assert array("h", samples)[0] == position % 30000
                # Not more than it's allowed to be behind
                assert expected - position <= (MAX_WAITING_CHUNKS + 1) * CHUNK_SIZE
            await until(lambda: not card.is_open)

    asyncio.run(run())


def test_client_that_never_reads(tmp_path: Path) -> None:
    async def run() -> None:
        card = FakeCard(period=0.0005)
        async with asyncio.timeout(30), connect(backend_with(card, tmp_path, YETI)) as client:
            stuck, fast = client.StreamAudio(REQUEST), client.StreamAudio(REQUEST)
            await read(stuck)
            expected = 0
            for _ in range(1000):
                position, samples = await read(fast)
                assert position == expected
                expected += len(samples)
            fast.cancel()
            # Still noticed when it leaves
            stuck.cancel()
            await until(lambda: not card.is_open)

    asyncio.run(run())


def test_settings_change_live(tmp_path: Path) -> None:
    async def run() -> None:
        card = FakeCard()
        backend = backend_with(card, tmp_path, YETI)
        async with asyncio.timeout(30), connect(backend) as client:
            stream = client.StreamAudio(REQUEST)
            position, samples = await read(stream)
            assert samples[-1] == position + len(samples) - 1
            await client.UpdateMicrophoneSettings(
                microphone_pb2.UpdateMicrophoneSettingsRequest(microphone_uuid=str(YETI.uuid), gain_db=-20)
            )
            async with asyncio.timeout(1):
                while abs(samples[-1] - (position + len(samples) - 1) / 10) > 1:
                    position, samples = await read(stream)

    asyncio.run(run())


def test_refused(tmp_path: Path) -> None:
    async def run() -> None:
        async with asyncio.timeout(30), connect(backend_with(FakeCard(), tmp_path, YETI)) as client:
            for uuid, status in {
                "": grpc.StatusCode.INVALID_ARGUMENT,
                "abc": grpc.StatusCode.INVALID_ARGUMENT,
                str(UUID(int=1)): grpc.StatusCode.NOT_FOUND,
            }.items():
                request = microphone_pb2.StreamAudioRequest(microphone_uuid=uuid)
                assert await first_status(client.StreamAudio(request)) == status

    asyncio.run(run())


def test_too_many_streams(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Has its own limit, so it can't block WatchAvailableMicrophones, or the other way around"""
    monkeypatch.setattr(service, "MAX_AUDIO_STREAMS", 3)
    monkeypatch.setattr(service, "MAX_OPEN_STREAMS", 1)
    watch = microphone_pb2.WatchAvailableMicrophonesRequest()

    async def run() -> None:
        card = FakeCard()
        async with asyncio.timeout(30), connect(backend_with(card, tmp_path, YETI)) as client:
            streams = [client.StreamAudio(REQUEST) for _ in range(3)]
            for stream in streams:
                assert await first_status(stream) == grpc.StatusCode.OK
            assert await first_status(client.StreamAudio(REQUEST)) == grpc.StatusCode.RESOURCE_EXHAUSTED

            watching = client.WatchAvailableMicrophones(watch)
            assert await first_status(watching) == grpc.StatusCode.OK
            assert await first_status(client.WatchAvailableMicrophones(watch)) == grpc.StatusCode.RESOURCE_EXHAUSTED

            streams[0].cancel()
            while await first_status(client.StreamAudio(REQUEST)) != grpc.StatusCode.OK:
                await asyncio.sleep(0.01)

    asyncio.run(run())


def test_unable_to_open(tmp_path: Path) -> None:
    def refuse(microphone: Microphone, on_samples: OnSamples) -> FakeCard:
        raise CaptureError("busy")

    def crash(microphone: Microphone, on_samples: OnSamples) -> FakeCard:
        raise RuntimeError("secret")

    async def run(open_device: Callable[[Microphone, OnSamples], FakeCard]) -> str:
        settings = SettingsFile(tmp_path / "microphones.yaml")
        backend = MicrophoneBackend(tmp_path, settings, lambda _: [YETI], open_device)
        async with asyncio.timeout(30), connect(backend) as client:
            for _ in range(2):
                stream = client.StreamAudio(REQUEST)
                assert await first_status(stream) == grpc.StatusCode.UNAVAILABLE
            return await stream.details()

    assert asyncio.run(run(refuse)) == "busy"
    assert "secret" not in asyncio.run(run(crash))


def test_never_the_wrong_microphone(tmp_path: Path) -> None:
    """Another one got its number while it was being opened"""

    async def run() -> None:
        card = FakeCard()
        plugged_in = [[YETI]]
        backend = MicrophoneBackend(
            tmp_path,
            SettingsFile(tmp_path / "microphones.yaml"),
            lambda _: plugged_in.pop() if plugged_in else [Microphone(UUID(int=1), "usb-0:3", "Other", 1, 0)],
            card.open,
        )
        async with asyncio.timeout(30), connect(backend) as client:
            assert await first_status(client.StreamAudio(REQUEST)) == grpc.StatusCode.UNAVAILABLE
            assert not card.is_open

    asyncio.run(run())
