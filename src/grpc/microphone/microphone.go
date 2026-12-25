package microphone

import (
	"sync"
	"sync/atomic"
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

// Max number of streams that can be open at once, from all clients together. Only
// the transcription server needs one, the rest is for reconnecting and debugging.
const maxOpenStreams = 10

// Server implements the MicrophoneService service. Make it with NewServer.
type Server struct {
	genmicrophone.UnimplementedMicrophoneServiceServer

	open atomic.Int64
	find func() ([]alsa.Microphone, error)

	// The last time we looked for microphones, shared by every stream
	mutex       sync.Mutex
	checked     time.Time
	microphones []alsa.Microphone
	err         error
}

// NewServer
//
// # Parameters
//
//   - soundDir: See alsa.SoundDir
//
// # Returns
//
//   - *Server:
func NewServer(soundDir string) *Server {
	return &Server{find: func() ([]alsa.Microphone, error) { return alsa.FindMicrophones(soundDir) }}
}

// getMicrophones gets the microphones that are plugged in. Streams that ask at
// about the same time get the same result, so more streams don't mean more work.
//
// # Returns
//
//   - []alsa.Microphone: Don't change it, other streams use it too
//   - error:
func (s *Server) getMicrophones() ([]alsa.Microphone, error) {
	s.mutex.Lock()
	defer s.mutex.Unlock()
	// Less than the period, so a stream never gets its own last result again
	if s.checked.IsZero() || time.Since(s.checked) > pollingPeriod/2 {
		s.microphones, s.err = s.find()
		s.checked = time.Now()
	}
	return s.microphones, s.err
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

	// Count it before checking, so streams that start together can't all fit
	defer s.open.Add(-1)
	if s.open.Add(1) > maxOpenStreams {
		log.Warn("Refused WatchAvailableMicrophones, there are already %d streams open", maxOpenStreams)
		return status.Error(codes.ResourceExhausted, "Too many open streams. Try again later.")
	}

	ticker := time.NewTicker(pollingPeriod)
	defer ticker.Stop()
	var last *genmicrophone.WatchAvailableMicrophonesResponse
	for {
		microphones, err := s.getMicrophones()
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
