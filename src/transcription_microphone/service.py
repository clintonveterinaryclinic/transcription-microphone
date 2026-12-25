"""The requests"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path

import grpc

from cvc.transcription.backend.microphone.v1 import microphone_pb2, microphone_pb2_grpc
from cvc.transcription.microphone.v1 import types_pb2

from . import alsa

logger = logging.getLogger(__name__)

# How often to check if a microphone was plugged in or unplugged, in seconds
POLLING_PERIOD = 1.0

# Max number of streams that can be open at once, from all clients together. Only
# the transcription server needs one, the rest is for reconnecting and debugging.
MAX_OPEN_STREAMS = 10


class MicrophoneBackend(microphone_pb2_grpc.MicrophoneBackendServicer):
    def __init__(
        self,
        sound_dir: Path,
        find: Callable[[Path], list[alsa.Microphone]] = alsa.find_microphones,
    ) -> None:
        """
        :param sound_dir: See alsa.SOUND_DIR
        :param find: Finds the microphones in sound_dir
        """
        self._sound_dir = sound_dir
        self._find = find
        self._open = 0

        # The last time we looked for microphones, shared by every stream
        self._lock = asyncio.Lock()
        self._checked: float | None = None
        self._result: list[alsa.Microphone] | OSError = []

    async def _get_microphones(self) -> list[alsa.Microphone]:
        """Gets the microphones that are plugged in

        Streams that ask at about the same time get the same result, so more streams
        don't mean more work.
        """
        async with self._lock:
            # Less than the period, so a stream never gets its own last result again
            if self._checked is None or time.monotonic() - self._checked > POLLING_PERIOD / 2:
                # In a thread, because a sound card can take a while to answer
                try:
                    self._result = await asyncio.to_thread(self._find, self._sound_dir)
                except OSError as error:
                    self._result = error
                self._checked = time.monotonic()
            if isinstance(self._result, OSError):
                raise self._result
            return self._result

    async def WatchAvailableMicrophones(
        self,
        request: microphone_pb2.WatchAvailableMicrophonesRequest,
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[microphone_pb2.WatchAvailableMicrophonesResponse]:
        """Streams every microphone that is plugged in, and sends all of them again
        when that changes. It's cancelled when the client leaves."""
        logger.debug("Received WatchAvailableMicrophones request")
        if self._open >= MAX_OPEN_STREAMS:
            logger.warning("Refused WatchAvailableMicrophones, there are already %d streams open", MAX_OPEN_STREAMS)
            await context.abort(grpc.StatusCode.RESOURCE_EXHAUSTED, "Too many open streams. Try again later.")

        self._open += 1
        try:
            last = None
            while True:
                try:
                    microphones = await self._get_microphones()
                except OSError as error:
                    logger.error("Unable to find the microphones: %s", error)
                    await context.abort(
                        grpc.StatusCode.UNAVAILABLE, "Unable to find the microphones. Try again later."
                    )

                response = microphone_pb2.WatchAvailableMicrophonesResponse(
                    microphones=[
                        types_pb2.Microphone(uuid=str(microphone.uuid), port=microphone.port, name=microphone.name)
                        for microphone in microphones
                    ]
                )
                # Always send the first one, even if there are none
                if last is None or response != last:
                    yield response
                    last = response
                await asyncio.sleep(POLLING_PERIOD)
        finally:
            self._open -= 1
