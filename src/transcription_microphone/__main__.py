import asyncio
import logging
import signal
import sys

import grpc

from cvc.transcription.backend.microphone.v1 import microphone_pb2_grpc

# Not relative, because the binary runs this file as a script
from transcription_microphone import alsa, log
from transcription_microphone.config import Config, ConfigError
from transcription_microphone.service import MicrophoneBackend
from transcription_microphone.settings import SettingsFile

logger = logging.getLogger(__name__)


async def serve(config: Config) -> None:
    """Runs the server until the process is told to stop"""
    # By default, a second server could use the same port without an error, and
    # each of them would get some of the connections
    server = grpc.aio.server(options=[("grpc.so_reuseport", 0)])
    backend = MicrophoneBackend(alsa.SOUND_DIR, SettingsFile(config.settings_file))
    microphone_pb2_grpc.add_MicrophoneBackendServicer_to_server(backend, server)
    server.add_insecure_port(config.address)

    # Python ignores SIGTERM when it's the first process of a container
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for number in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(number, stop.set)

    await server.start()
    logger.info("Listening on %s", config.address)
    watching = asyncio.create_task(backend.watch_settings())
    await stop.wait()
    logger.info("Stopping")
    watching.cancel()
    # Streams never end by themselves, so don't wait for them
    await server.stop(grace=None)


def main() -> None:
    log.setup()
    try:
        config = Config.from_env()
    except ConfigError as error:
        logger.error("Unable to load the config from the environment: %s", error)
        sys.exit(1)
    logger.info("Config: %s", config)

    try:
        asyncio.run(serve(config))
    except RuntimeError as error:
        # What grpc raises when it can't use the port
        logger.error("Problem running the gRPC server: %s", error)
        sys.exit(1)


if __name__ == "__main__":
    main()
