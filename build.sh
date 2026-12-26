#!/usr/bin/env bash
# Builds the server as one file that doesn't need Python: dist/transcription-microphone
#
# It's for the kind of processor that this computer has. The "Build" workflow on GitHub
# makes it for x86 and ARM. Only needs Docker.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"

if [ ! -d local-dev/proto ]; then
  echo "There are no protos. Run: git submodule update --init" >&2
  exit 1
fi

docker build --target binary --output dist .
echo "Built dist/transcription-microphone"
