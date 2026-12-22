# Transcription Microphone
Server that clients can connect to to get an audio stream from the selected microphone.

## Getting started
```
git clone --recurse-submodules https://github.com/clintonveterinaryclinic/transcription-microphone.git
```
Open it in its dev container, then press F5. The container needs `/dev/snd`, so it only starts on a Linux host with a sound device.

Shared protos, env files, Bruno requests and the compose stack are in the `local-dev` submodule. See its README for ports and how to change them.
