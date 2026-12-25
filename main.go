package main

import (
	"net"
	"strconv"

	"github.com/clintonveterinaryclinic/transcription-microphone/src/alsa"
	"github.com/clintonveterinaryclinic/transcription-microphone/src/config"
	"github.com/clintonveterinaryclinic/transcription-microphone/src/log"
	"google.golang.org/grpc"

	genmicrophone "github.com/clintonveterinaryclinic/transcription-microphone/src/generated/cvc/transcription/microphone/v1"
	grpcmicrophone "github.com/clintonveterinaryclinic/transcription-microphone/src/grpc/microphone"
)

func main() {
	config := config.GetMicrophoneConfig()
	listener := makeListener(config)
	server := grpc.NewServer()
	genmicrophone.RegisterMicrophoneServiceServer(server, &grpcmicrophone.Server{SoundDir: alsa.SoundDir})

	log.Info("Starting gRPC server")
	if err := server.Serve(*listener); err != nil {
		log.Error("Problem starting gRPC server:")
		log.Abort("%v", err)
	}
}

func makeListener(config *config.MicrophoneConfig) *net.Listener {
	if config.MicrophoneIP == nil {
		listener, err := net.Listen("tcp", ":"+strconv.Itoa(config.MicrophonePort))
		if err != nil {
			log.Error("Unable to start server listener:")
			log.Abort("%v", err)
		}
		return &listener
	}

	listener, err := net.Listen("tcp", *config.MicrophoneIP+":"+strconv.Itoa(config.MicrophonePort))
	if err != nil {
		log.Error("Unable to start server listener:")
		log.Abort("%v", err)
	}
	return &listener
}
