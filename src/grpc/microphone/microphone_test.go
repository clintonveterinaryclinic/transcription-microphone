package microphone

import (
	"context"
	"net"
	"os"
	"path/filepath"
	"slices"
	"sync/atomic"
	"testing"
	"time"

	"github.com/clintonveterinaryclinic/transcription-microphone/src/alsa"
	genmicrophone "github.com/clintonveterinaryclinic/transcription-microphone/src/generated/cvc/transcription/microphone/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
)

// connect starts a server and makes a client for it, until the test ends
//
// # Parameters
//
//   - t:
//   - implementation:
//
// # Returns
//
//   - genmicrophone.MicrophoneServiceClient:
func connect(t *testing.T, implementation *Server) genmicrophone.MicrophoneServiceClient {
	t.Helper()
	listener := bufconn.Listen(1024 * 1024)
	server := grpc.NewServer()
	genmicrophone.RegisterMicrophoneServiceServer(server, implementation)
	go server.Serve(listener)
	t.Cleanup(server.Stop)

	connection, err := grpc.NewClient("passthrough:///test", grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) { return listener.DialContext(ctx) }))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { connection.Close() })
	return genmicrophone.NewMicrophoneServiceClient(connection)
}

// TestWatchAvailableMicrophones checks that a real client gets the microphones
// right away, and again when one is plugged in or unplugged
//
// # Parameters
//
//   - t:
func TestWatchAvailableMicrophones(t *testing.T) {
	dir := t.TempDir()
	client := connect(t, NewServer(dir))
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	stream, err := client.WatchAvailableMicrophones(ctx, &genmicrophone.WatchAvailableMicrophonesRequest{})
	if err != nil {
		t.Fatal(err)
	}
	expect := func(want ...string) {
		t.Helper()
		response, err := stream.Recv()
		if err != nil {
			t.Fatal(err)
		}
		var got []string
		for _, microphone := range response.Microphones {
			got = append(got, microphone.Port)
		}
		if !slices.Equal(got, want) {
			t.Fatalf("got %q, want %q", got, want)
		}
	}

	expect()

	// The port is linked last, like udev does
	if err := os.Mkdir(filepath.Join(dir, "by-path"), 0o755); err != nil {
		t.Fatal(err)
	}
	for _, file := range []string{"controlC1", "pcmC1D0c"} {
		if err := os.WriteFile(filepath.Join(dir, file), nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	link := filepath.Join(dir, "by-path", "usb-0:2")
	if err := os.Symlink("../controlC1", link); err != nil {
		t.Fatal(err)
	}
	expect("usb-0:2")

	if err := os.Remove(link); err != nil {
		t.Fatal(err)
	}
	expect()

	cancel()
	if _, err := stream.Recv(); status.Code(err) != codes.Canceled {
		t.Errorf("after canceling: got %v", err)
	}
}

// TestManyStreams checks that streams share the work of finding microphones, and
// that there can't be too many of them
//
// # Parameters
//
//   - t:
func TestManyStreams(t *testing.T) {
	var scans atomic.Int64
	client := connect(t, &Server{find: func() ([]alsa.Microphone, error) {
		scans.Add(1)
		return nil, nil
	}})
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()

	// Every stream sends something right away, or is refused
	open := func(ctx context.Context) codes.Code {
		stream, err := client.WatchAvailableMicrophones(ctx, &genmicrophone.WatchAvailableMicrophonesRequest{})
		if err == nil {
			_, err = stream.Recv()
		}
		return status.Code(err)
	}

	start := time.Now()
	first, closeFirst := context.WithCancel(ctx)
	defer closeFirst()
	if got := open(first); got != codes.OK {
		t.Fatalf("first stream: got %s", got)
	}
	for i := 1; i < maxOpenStreams; i++ {
		if got := open(ctx); got != codes.OK {
			t.Fatalf("stream %d: got %s", i+1, got)
		}
	}
	if got := open(ctx); got != codes.ResourceExhausted {
		t.Errorf("one too many: got %s", got)
	}

	// At most one for every half period, no matter how many streams there are
	time.Sleep(2 * pollingPeriod)
	if got, most := scans.Load(), int64(time.Since(start)/(pollingPeriod/2))+1; got < 2 || got > most {
		t.Errorf("looked for microphones %d times, want 2 to %d", got, most)
	}

	// Closing one makes room for another
	closeFirst()
	for open(ctx) != codes.OK {
		if ctx.Err() != nil {
			t.Fatal("still full after closing a stream")
		}
		time.Sleep(10 * time.Millisecond)
	}
}
