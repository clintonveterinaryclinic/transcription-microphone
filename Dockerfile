# Only for make build. The server isn't used in a container, because it needs the sound cards.

# The same as Raspberry Pi OS trixie. The file needs this version or newer.
FROM    python:3.13-slim-trixie AS build
WORKDIR /build
RUN     apt-get update && \
        apt-get install -y --no-install-recommends binutils libasound2t64
# First, so changing the code doesn't download them again
COPY    pyproject.toml .
RUN     mkdir src && \
        pip install --no-cache-dir --root-user-action=ignore --only-binary=:all: ".[build]" && \
        pip uninstall -y --root-user-action=ignore transcription-microphone
COPY    . .
RUN     python tool/build.py && \
        python tool/check_build.py

# Only the file
FROM    scratch AS binary
COPY    --from=build /build/dist/transcription-microphone /
