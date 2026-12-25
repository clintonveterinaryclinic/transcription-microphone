# Transcription Microphone
Runs on a computer with microphones, and tells the transcription server which ones are plugged in. Written in Python. Works on x86 computers and on a Raspberry Pi with the 64-bit OS.

**It can't stream audio yet.** That will be added here too.

## Getting started
```
git clone --recurse-submodules https://github.com/clintonveterinaryclinic/transcription-microphone.git
```
Open it in its dev container, then press F5. The container needs `/dev/snd`, so it only works on a Linux host with a sound device.

Shared protos, env files, Bruno requests and the compose stack are in the `local-dev` submodule. See its README for ports and how to change them.

### Without the dev container
This also works on a Raspberry Pi. It needs Python 3.13 or newer, which Raspberry Pi OS trixie has:
```
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[dev]'
python tool/apply_proto.py
MICROPHONE_GRPC_IP=127.0.0.1 MICROPHONE_GRPC_PORT=8082 python -m transcription_microphone
```
On Debian and Ubuntu, `python3 -m venv` needs `sudo apt install python3-venv`.

## Protobuf
The Python code for the protos is generated into `src/cvc`. Generate it after cloning, and again whenever a `.proto` file changes, by running `apply` in a dev container terminal or `python tool/apply_proto.py` anywhere else. Pressing F5 does it too. You don't need `protoc`, it comes with `grpcio-tools`.

## Project layout
| Path | Purpose |
| --- | --- |
| `src/transcription_microphone/__main__.py` | Starts the server |
| `src/transcription_microphone/config.py` | Loads the environment variables |
| `src/transcription_microphone/service.py` | The requests |
| `src/transcription_microphone/alsa.py` | Finds the microphones |
| `src/transcription_microphone/log.py` | Logging |
| `src/cvc` | Generated from the protos. Not committed, don't edit it. |

## Libraries
Every library has to install on `x86_64` and `aarch64` (64-bit Raspberry Pi OS) without compiling anything. Before adding one, look under "Download files" on PyPI. It needs either a wheel for both, or one that ends with `none-any`. Check the libraries that it needs too.

32-bit Raspberry Pi OS isn't supported, because PyInstaller doesn't have a wheel for it.

## Configuration
| Variable | Development | Purpose |
| --- | --- | --- |
| `MICROPHONE_GRPC_PORT` | 50051 | Port to listen on. Required. |
| `MICROPHONE_GRPC_IP` | | IP to listen on. All of them if it isn't set. |

## Requests
| Service | Request | What it does |
| --- | --- | --- |
| `MicrophoneBackend` | `WatchAvailableMicrophones` | Streams every microphone that is plugged in. Sends all of them right away, then all of them again when one is plugged in or unplugged. |
| | `UpdateMicrophoneSettings` | Changes the gain, high pass, and low pass of a microphone. **Not written yet**, so it returns `Unimplemented`. |

Only the transcription server uses these. They are in `local-dev/proto/cvc/transcription/backend`, which the app can't use. Both have a request in Bruno, in the `microphone` folder.

## Microphones
Every sound card that can record counts as one microphone, including the one that is built into the computer.

- **Port:** Which port it's plugged into, from `/dev/snd/by-path`. For example `pci-0000:00:14.0-usb-0:2:1.0`.
- **UUID:** Made from the port. The same port always has the same UUID, so a broken microphone can be replaced without changing anything. Moving a microphone to another port makes it a different one. Never change `_PORT_NAMESPACE` in `src/transcription_microphone/alsa.py`, because that changes all of them.
- **Name:** From the sound card, like Blue Yeti. If we aren't allowed to read it, it's `Unknown microphone`. Check that the user is in the `audio` group.

It checks for changes every second. All streams share that check, and at most 10 can be open at once. After that, new ones get `ResourceExhausted`.

### Running it in a container
Mount `/dev/snd` as a volume and allow the sound devices, like in `.devcontainer/devcontainer.json`. With `--device=/dev/snd`, the ports in `by-path` are missing and no microphones are found.

## Deploying
There is no login, and nothing is encrypted by itself. Once it streams audio, anyone who can connect can listen in. So before using it outside of development:
- [ ] A firewall only lets the transcription server connect. If both are on the same computer, set `MICROPHONE_GRPC_IP=127.0.0.1` instead.
- [ ] The network between the two servers is trusted, or [Caddy](https://caddyserver.com) is in front of this server for TLS:
```
microphones.example.com {
	reverse_proxy h2c://127.0.0.1:50051
}
```
With Caddy, also set `MICROPHONE_GRPC_IP=127.0.0.1` so nobody can go around it, and use the `https` URL on the transcription server. The firewall is still needed, because Caddy doesn't check who connects.

## Building
This makes one file that has Python and every library in it, so the computer it runs on doesn't need them. In a dev container terminal:
```
pip install -e '.[build]'
python tool/build.py
```
The result is `dist/transcription-microphone`. It isn't committed.

It only runs on the same kind of processor as the one it was built on, so build it on a Raspberry Pi for a Raspberry Pi. The operating system has to be the same version or newer. To build without the dev container, on Raspberry Pi OS or Debian trixie:
```
sudo apt install git python3-venv libpython3.13 binutils
git clone --recurse-submodules https://github.com/clintonveterinaryclinic/transcription-microphone.git
cd transcription-microphone
python3 -m venv .venv
. .venv/bin/activate
pip install -e '.[build]'
python tool/build.py
```

## Installing it as a service
Read [Deploying](#deploying) first. Then copy `dist/transcription-microphone` and the `deploy` directory to the computer with the microphones, and run this from the directory that has both:
```
sudo install -m 755 dist/transcription-microphone /usr/local/bin/
sudo install -m 644 deploy/transcription-microphone.env /etc/
sudo install -m 644 deploy/transcription-microphone.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now transcription-microphone
```
It now starts with the computer, and again after 5 seconds if it stops. The settings are in `/etc/transcription-microphone.env`, see [Configuration](#configuration).

| To | Run |
| --- | --- |
| Check that it's running | `systemctl status transcription-microphone` |
| Read the log | `journalctl -u transcription-microphone -f` |
| Use changed settings | `sudo systemctl restart transcription-microphone` |
| Update it | Only the first `install` command, then restart it |
| Remove it | `sudo systemctl disable --now transcription-microphone`, then delete the three files |

It runs as a temporary user that can only use the sound devices. If you change what the server needs, like saving files, also change `deploy/transcription-microphone.service`.

## Tests
```
python -m pytest
```
They use fake sound cards, so they don't need a microphone.

## Known limitations
- It can't stream audio yet.
- Anyone who can reach this server can use it, and could keep the transcription server out by opening every stream. That's why it needs a firewall, see [Deploying](#deploying).
- A sound card with more than one input counts as one microphone.
