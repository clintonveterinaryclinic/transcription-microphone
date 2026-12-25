package microphone

import (
	"time"

	"github.com/clintonveterinaryclinic/transcription-microphone/src/alsa"
	genmicrophone "github.com/clintonveterinaryclinic/transcription-microphone/src/generated/cvc/transcription/microphone/v1"
	"github.com/clintonveterinaryclinic/transcription-microphone/src/log"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/proto"
)

// How often to check if a microphone was plugged in or unplugged
const pollingPeriod = time.Second

// Server implements the MicrophoneService service
type Server struct {
	genmicrophone.UnimplementedMicrophoneServiceServer

	// See alsa.SoundDir
	SoundDir string
}

// WatchAvailableMicrophones streams every microphone that is plugged in, and sends
// all of them again when that changes. The stream ends when this returns.
//
// # Parameters
//
//   - req:
//   - stream:
//
// # Returns
//
//   - error:
func (s *Server) WatchAvailableMicrophones(req *genmicrophone.WatchAvailableMicrophonesRequest, stream grpc.ServerStreamingServer[genmicrophone.WatchAvailableMicrophonesResponse]) error {
	log.Debug("Received WatchAvailableMicrophones request")

	ticker := time.NewTicker(pollingPeriod)
	defer ticker.Stop()
	var last *genmicrophone.WatchAvailableMicrophonesResponse
	for {
		microphones, err := alsa.FindMicrophones(s.SoundDir)
		if err != nil {
			log.Error("Unable to find the microphones:")
			log.Error("%v", err)
			return status.Error(codes.Unavailable, "Unable to find the microphones. Try again later.")
		}

		response := &genmicrophone.WatchAvailableMicrophonesResponse{}
		for _, microphone := range microphones {
			response.Microphones = append(response.Microphones, &genmicrophone.Microphone{
				Uuid: microphone.UUID.String(),
				Port: microphone.Port,
				Name: microphone.Name,
			})
		}
		// Always send the first one, even if there are none
		if last == nil || !proto.Equal(last, response) {
			if err := stream.Send(response); err != nil {
				return err
			}
			last = response
		}

		select {
		case <-stream.Context().Done():
			return status.FromContextError(stream.Context().Err()).Err()
		case <-ticker.C:
		}
	}
}
