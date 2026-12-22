package config

import (
	"encoding/json"
	"sync"

	"github.com/caarlos0/env/v11"
	"github.com/clintonveterinaryclinic/transcription-microphone/src/log"
)

type MicrophoneConfig struct {
	MicrophoneIP   *string `env:"MICROPHONE_GRPC_IP"`
	MicrophonePort int     `env:"MICROPHONE_GRPC_PORT,required"`
}

var microphone_config MicrophoneConfig
var microphone_configOnce sync.Once

func GetMicrophoneConfig() *MicrophoneConfig {
	microphone_configOnce.Do(func() {
		log.Debug("Loading config from environment variables...")

		err := env.Parse(&microphone_config)
		if err != nil {
			log.Error("Unable to load microphone config from environment:")
			log.Abort("%v", err)
		}

		log.Debug("Done:")
		val, err := json.MarshalIndent(microphone_config, "", "\t")
		if err != nil {
			log.Abort("Problem encoding microphone config as a string")
		}

		log.Info("Config: %s", val)
	})

	return &microphone_config
}
