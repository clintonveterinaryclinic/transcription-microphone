"""Shares the audio of each microphone between everyone who listens to it"""

import asyncio
import logging
from array import array
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from uuid import UUID

from .alsa import Microphone
from .capture import CaptureError, Device, OnSamples
from .filters import SAMPLE_RATE, Filters
from .settings import SettingsFile

logger = logging.getLogger(__name__)

# Max number of samples to send at once, 40 ms
CHUNK_SIZE = SAMPLE_RATE * 40 // 1000

# How many chunks to keep for a listener that is too slow, about half a second
MAX_WAITING_CHUNKS = 12

# A microphone that is plugged in always sends audio, also when it's silent. After
# this long without any, it's unplugged or broken. In seconds.
SILENCE_TIMEOUT = 1.5

# In case opening or closing a sound card never finishes, in seconds. The
# transcription server gives up after 5.
HANG_TIMEOUT = 4.0


class Listener:
    """Gets the audio of a microphone. Only for the thread of asyncio."""

    def __init__(self) -> None:
        # Where each chunk starts, and its audio. Forgets the oldest if there are too many.
        self._chunks: deque[tuple[int, bytes]] = deque(maxlen=MAX_WAITING_CHUNKS)
        self._changed = asyncio.Event()
        self._start: int | None = None
        self._error: str | None = None

    def add(self, position: int, samples: bytes) -> None:
        self._chunks.append((position, samples))
        self._changed.set()

    def fail(self, message: str) -> None:
        self._error = message
        self._changed.set()

    async def read(self) -> tuple[int, bytes]:
        """Waits for the next chunk. Gets how many samples came before it, including
        lost ones, and its audio. Raises a CaptureError if there won't be any more."""
        try:
            async with asyncio.timeout(HANG_TIMEOUT):
                while not self._chunks:
                    if self._error is not None:
                        raise CaptureError(self._error)
                    self._changed.clear()
                    await self._changed.wait()
        except TimeoutError:
            raise CaptureError("The microphone doesn't respond. Unplug it and plug it in again.") from None
        position, samples = self._chunks.popleft()
        if self._start is None:
            self._start = position
        return position - self._start, samples


class _Recording:
    """A microphone that someone listens to"""

    def __init__(self, microphone: Microphone) -> None:
        self.microphone = microphone
        self.listeners: set[Listener] = set()
        # Set when there are no listeners anymore
        self.empty = asyncio.Event()
        # If audio is passed on. Not while the sound card is being closed, because
        # someone who starts listening then would miss what comes after that.
        self.active = False
        # Samples so far
        self.position = 0
        # When the last audio came
        self.last = 0.0
        # Only so it isn't garbage collected
        self.task: asyncio.Task[None] | None = None

    def add(self, samples: array) -> None:
        if not self.active:
            return
        self.last = asyncio.get_running_loop().time()
        for start in range(0, len(samples), CHUNK_SIZE):
            chunk = samples[start : start + CHUNK_SIZE]
            for listener in self.listeners:
                listener.add(self.position, chunk.tobytes())
            self.position += len(chunk)

    def fail(self, message: str) -> None:
        for listener in self.listeners:
            listener.fail(message)
        self.listeners.clear()
        self.empty.set()


class Listeners:
    """Opens each microphone once, and only while someone listens to it"""

    def __init__(self, settings: SettingsFile, open_device: Callable[[Microphone, OnSamples], Device]) -> None:
        """
        :param open_device: See capture.open_microphone
        """
        self._settings = settings
        self._open_device = open_device
        self._recordings: dict[UUID, _Recording] = {}

    @contextmanager
    def listen(self, microphone: Microphone) -> Iterator[Listener]:
        """Listens to a microphone until the end of the with block"""
        recording = self._recordings.get(microphone.uuid)
        if recording is None:
            recording = self._recordings[microphone.uuid] = _Recording(microphone)
            recording.task = asyncio.create_task(self._run(recording))
        # It can have another number if it was unplugged for a moment
        recording.microphone = microphone

        listener = Listener()
        recording.listeners.add(listener)
        try:
            yield listener
        finally:
            recording.listeners.discard(listener)
            if not recording.listeners:
                recording.empty.set()

    async def close(self) -> None:
        """Ends everything, and waits until the sound cards are closed"""
        tasks = []
        for recording in self._recordings.values():
            recording.fail("The microphone server is stopping")
            tasks.append(recording.task)
        if tasks:
            await asyncio.wait(tasks, timeout=HANG_TIMEOUT)

    async def _run(self, recording: _Recording) -> None:
        # Again if someone started listening while it was being closed
        while recording.listeners:
            try:
                await self._record(recording)
            except CaptureError as error:
                recording.fail(str(error))
            except Exception:
                logger.exception("Problem recording from microphone %s", recording.microphone.uuid)
                recording.fail("Unable to use the microphone. Try again later.")
        # Nothing was awaited since the check, so nobody was added in between
        del self._recordings[recording.microphone.uuid]

    async def _record(self, recording: _Recording) -> None:
        """Records until nobody listens anymore, or the microphone stops"""
        loop = asyncio.get_running_loop()
        microphone = recording.microphone
        filters = Filters()

        def on_samples(samples: array) -> None:
            # Still in the thread of the sound card, so this doesn't slow down requests
            filtered = filters.apply(samples, self._settings.get(microphone.uuid))
            loop.call_soon_threadsafe(recording.add, filtered)

        recording.empty.clear()
        recording.active = True
        try:
            device = await asyncio.to_thread(self._open_device, microphone, on_samples)
        except BaseException:
            recording.active = False
            raise
        logger.info("Opened microphone %s (%s)", microphone.uuid, microphone.name)
        try:
            recording.last = loop.time()
            while recording.listeners:
                try:
                    async with asyncio.timeout_at(recording.last + SILENCE_TIMEOUT):
                        await recording.empty.wait()
                        recording.empty.clear()
                except TimeoutError:
                    if loop.time() - recording.last >= SILENCE_TIMEOUT:
                        logger.warning("Microphone %s stopped sending audio", microphone.uuid)
                        # Before closing it, because that can take a while
                        recording.fail("The microphone stopped. Check that it's plugged in.")
        finally:
            recording.active = False
            await asyncio.to_thread(device.close)
            logger.info("Closed microphone %s", microphone.uuid)
