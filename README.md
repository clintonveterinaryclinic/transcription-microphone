# Transcription Microphone
Runs on a computer with microphones, and tells the transcription server which ones are plugged in.

**It can't stream audio yet.** That will be added here too.

## Getting started
```
git clone --recurse-submodules https://github.com/clintonveterinaryclinic/transcription-microphone.git
```
Open it in its dev container, then press F5. The container needs `/dev/snd`, so it only works on a Linux host with a sound device.

Shared protos, env files, Bruno requests and the compose stack are in the `local-dev` submodule. See its README for ports and how to change them.

To run it without the dev container, generate the Go code with `GO_MODULE=github.com/clintonveterinaryclinic/transcription-microphone ./local-dev/apply-proto-go.sh`, then:
```
MICROPHONE_GRPC_IP=127.0.0.1 MICROPHONE_GRPC_PORT=8082 go run .
```

## Project layout
| Path | Purpose |
| --- | --- |
| `main.go` | Starts the server |
| `src/config` | Loads the environment variables |
| `src/grpc/microphone` | The requests |
| `src/alsa` | Finds the microphones |
| `src/log` | Logging |
| `src/generated` | Generated from the protos. Not committed, don't edit it. |

## Configuration
| Variable | Development | Purpose |
| --- | --- | --- |
| `MICROPHONE_GRPC_PORT` | 50051 | Port to listen on. Required. |
| `MICROPHONE_GRPC_IP` | | IP to listen on. All of them if it isn't set. |

## Requests
| Service | Request | What it does |
| --- | --- | --- |
| `MicrophoneService` | `WatchAvailableMicrophones` | Streams every microphone that is plugged in. Sends all of them right away, then all of them again when one is plugged in or unplugged. |

It has a request in Bruno, in the `microphone` folder.

## Microphones
Every sound card that can record counts as one microphone, including the one that is built into the computer.

- **Port:** Which port it's plugged into, from `/dev/snd/by-path`. For example `pci-0000:00:14.0-usb-0:2:1.0`.
- **UUID:** Made from the port. The same port always has the same UUID, so a broken microphone can be replaced without changing anything. Moving a microphone to another port makes it a different one. Never change `portNamespace` in `src/alsa/alsa.go`, because that changes all of them.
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

## Tests
```
go test ./src/...
```
They use fake sound cards, so they don't need a microphone.

## Known limitations
- It can't stream audio yet.
- Anyone who can reach this server can use it, and could keep the transcription server out by opening every stream. That's why it needs a firewall, see [Deploying](#deploying).
- A sound card with more than one input counts as one microphone.
