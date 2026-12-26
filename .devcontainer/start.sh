#!/bin/sh

# Refresh local-dev
echo Refreshing local-dev...
git submodule update --init --remote --merge
echo Done!

# Add the apply alias once
grep -q "alias apply=" /home/vscode/.bashrc || \
  echo "alias apply='python /workspaces/transcription-microphone/tool/apply_proto.py'" >> /home/vscode/.bashrc

# Install the dependencies
pip install --user -e "$(dirname "$0")/..[dev]"

# Needed to record from a microphone
ldconfig -p | grep -q libasound.so.2 || (sudo apt-get update && sudo apt-get install -y libasound2t64)
