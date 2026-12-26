"""The requests"""

import asyncio
import logging
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from uuid import UUID

import grpc

from cvc.transcription.backend.microphone.v1 import microphone_pb2, microphone_pb2_grpc
from cvc.transcription.microphone.v1 import types_pb2
from cvc.transcription.util import problem_pb2

from . import alsa
from .capture import CaptureError, Device, OnSamples, open_microphone
from .listeners import Listeners
from .settings import MistakeError, SettingsFile, find_mistakes

logger = logging.getLogger(__name__)

# How often to check if a microphone was plugged in or unplugged, in seconds
POLLING_PERIOD = 1.0

# How often to check if someone changed the settings file, in seconds
SETTINGS_POLLING_PERIOD = 0.25

# Max number of streams that can be open at once, from all clients together. Only
# the transcription server needs one, the rest is for reconnecting and debugging.
MAX_OPEN_STREAMS = 10

# The same for streams with audio. Counted separately, so people who listen can't
# keep the transcription server from finding microphones, or the other way around.
MAX_AUDIO_STREAMS = 20

# Which field of the request a setting is
_FIELDS = {
    "gain_db": problem_pb2.GAIN_DB,
    "high_pass_hz": problem_pb2.HIGH_PASS_HZ,
    "low_pass_hz": problem_pb2.LOW_PASS_HZ,
}


def _refuse(*problems: problem_pb2.Problem) -> microphone_pb2.UpdateMicrophoneSettingsResponse:
    return microphone_pb2.UpdateMicrophoneSettingsResponse(problems=problem_pb2.ProblemList(problems=problems))


class MicrophoneBackend(microphone_pb2_grpc.MicrophoneBackendServicer):
    def __init__(
        self,
        sound_dir: Path,
        settings: SettingsFile,
        find: Callable[[Path], list[alsa.Microphone]] = alsa.find_microphones,
        open_device: Callable[[alsa.Microphone, OnSamples], Device] = open_microphone,
    ) -> None:
        """
        :param sound_dir: See alsa.SOUND_DIR
        :param find: Finds the microphones in sound_dir
        :param open_device: Starts recording from a microphone
        """
        self._sound_dir = sound_dir
        self._settings = settings
        self._find = find
        self._open_device = open_device
        self._listeners = Listeners(settings, self._open_checked)
        self._open = 0
        self._open_audio = 0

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

    async def close(self) -> None:
        """Stops recording. Call it after the server stopped."""
        await self._listeners.close()

    async def _find_microphone(self, uuid: UUID, context: grpc.aio.ServicerContext) -> alsa.Microphone | None:
        """Finds a microphone that is plugged in. Ends the request if we can't look for it."""
        try:
            microphones = await self._get_microphones()
        except OSError as error:
            logger.error("Unable to find the microphones: %s", error)
            await context.abort(grpc.StatusCode.UNAVAILABLE, "Unable to find the microphones. Try again later.")
        return next((microphone for microphone in microphones if microphone.uuid == uuid), None)

    def _open_checked(self, microphone: alsa.Microphone, on_samples: OnSamples) -> Device:
        """Starts recording from a microphone, and makes sure that it's the right one"""
        device = self._open_device(microphone, on_samples)
        # The number of a sound card can go to another one as soon as it's unplugged,
        # and we would listen to the wrong room
        try:
            is_right = microphone in self._find(self._sound_dir)
        except OSError:
            is_right = False
        if not is_right:
            device.close()
            raise CaptureError("The microphone was just unplugged. Try again.")
        return device

    def _to_proto(self, microphone: alsa.Microphone) -> types_pb2.Microphone:
        """Converts a microphone to what we send, with the settings it has right now"""
        settings = self._settings.get(microphone.uuid)
        return types_pb2.Microphone(
            uuid=str(microphone.uuid),
            port=microphone.port,
            name=microphone.name,
            settings=types_pb2.MicrophoneSettings(
                gain_db=settings.gain_db,
                high_pass_hz=settings.high_pass_hz,
                low_pass_hz=settings.low_pass_hz,
            ),
        )

    async def watch_settings(self) -> None:
        """Uses changes to the settings file right away, and adds new microphones to
        it. Never ends by itself."""
        looked = None
        while True:
            try:
                await asyncio.to_thread(self._settings.reload)
                if looked is None or time.monotonic() - looked >= POLLING_PERIOD:
                    looked = time.monotonic()
                    await asyncio.to_thread(self._settings.add_missing, await self._get_microphones())
            except OSError:
                # Streams and requests report this, and it's tried again soon
                pass
            except Exception:
                # Otherwise changes would be ignored from now on, without anyone noticing
                logger.exception("Problem watching the settings file")
            await asyncio.sleep(SETTINGS_POLLING_PERIOD)

    async def UpdateMicrophoneSettings(
        self,
        request: microphone_pb2.UpdateMicrophoneSettingsRequest,
        context: grpc.aio.ServicerContext,
    ) -> microphone_pb2.UpdateMicrophoneSettingsResponse:
        """Changes the settings that are in the request, and saves them"""
        logger.debug("Received UpdateMicrophoneSettings request")
        try:
            uuid = UUID(request.microphone_uuid)
        except ValueError:
            return _refuse(
                problem_pb2.Problem(
                    problem_type=problem_pb2.INVALID_INPUT,
                    message="Microphone UUID isn't valid",
                    field=problem_pb2.MICROPHONE_UUID,
                )
            )

        changes = {name: getattr(request, name) for name in _FIELDS if request.HasField(name)}
        if mistakes := find_mistakes(changes):
            return _refuse(
                *(
                    problem_pb2.Problem(
                        problem_type=problem_pb2.INVALID_INPUT, message=mistake, field=_FIELDS[name]
                    )
                    for name, mistake in mistakes.items()
                )
            )

        microphone = await self._find_microphone(uuid, context)
        if microphone is None:
            return _refuse(
                problem_pb2.Problem(
                    problem_type=problem_pb2.NOT_FOUND,
                    message="Microphone not found. Check that it's plugged in.",
                    field=problem_pb2.MICROPHONE_UUID,
                )
            )

        try:
            await asyncio.to_thread(self._settings.update, microphone, changes)
        except MistakeError:
            # Already in the log, with what is wrong
            return _refuse(
                problem_pb2.Problem(
                    problem_type=problem_pb2.UNAVAILABLE,
                    message="There is a mistake in the settings file on the microphone server. Fix that first.",
                )
            )
        except OSError as error:
            logger.error("Unable to save the settings: %s", error)
            return _refuse(
                problem_pb2.Problem(problem_type=problem_pb2.SERVER_ERROR, message="Unable to save the settings")
            )
        return microphone_pb2.UpdateMicrophoneSettingsResponse(microphone=self._to_proto(microphone))

    async def WatchAvailableMicrophones(
        self,
        request: microphone_pb2.WatchAvailableMicrophonesRequest,
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[microphone_pb2.WatchAvailableMicrophonesResponse]:
        """Streams every microphone that is plugged in, and sends all of them again
        when that or their settings change. It's cancelled when the client leaves."""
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
                    microphones=[self._to_proto(microphone) for microphone in microphones]
                )
                # Always send the first one, even if there are none
                if last is None or response != last:
                    yield response
                    last = response
                await asyncio.sleep(POLLING_PERIOD)
        finally:
            self._open -= 1

    async def StreamAudio(
        self,
        request: microphone_pb2.StreamAudioRequest,
        context: grpc.aio.ServicerContext,
    ) -> AsyncIterator[microphone_pb2.StreamAudioResponse]:
        """Streams the audio of a microphone, with its settings applied. It's cancelled
        when the client leaves."""
        logger.debug("Received StreamAudio request")
        try:
            uuid = UUID(request.microphone_uuid)
        except ValueError:
            await context.abort(grpc.StatusCode.INVALID_ARGUMENT, "Microphone UUID isn't valid")
        if self._open_audio >= MAX_AUDIO_STREAMS:
            logger.warning("Refused StreamAudio, there are already %d streams open", MAX_AUDIO_STREAMS)
            await context.abort(
                grpc.StatusCode.RESOURCE_EXHAUSTED, "Too many people are listening. Try again later."
            )

        self._open_audio += 1
        try:
            microphone = await self._find_microphone(uuid, context)
            if microphone is None:
                await context.abort(
                    grpc.StatusCode.NOT_FOUND, "Microphone not found. Check that it's plugged in."
                )
            with self._listeners.listen(microphone) as listener:
                while True:
                    try:
                        first_sample, samples = await listener.read()
                    except CaptureError as error:
                        await context.abort(grpc.StatusCode.UNAVAILABLE, str(error))
                    yield microphone_pb2.StreamAudioResponse(
                        chunk=types_pb2.AudioChunk(samples=samples, first_sample=first_sample)
                    )
        finally:
            self._open_audio -= 1
