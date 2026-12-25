package microphone

import (
	"context"
	"net"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"time"

	genmicrophone "github.com/clintonveterinaryclinic/transcription-microphone/src/generated/cvc/transcription/microphone/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
)

// TestWatchAvailableMicrophones checks that a real client gets the microphones
// right away, and again when one is plugged in or unplugged
//
// # Parameters
//
//   - t:
func TestWatchAvailableMicrophones(t *testing.T) {
	dir := t.TempDir()
	listener := bufconn.Listen(1024 * 1024)
	server := grpc.NewServer()
	genmicrophone.RegisterMicrophoneServiceServer(server, &Server{SoundDir: dir})
	go server.Serve(listener)
	defer server.Stop()

	connection, err := grpc.NewClient("passthrough:///test", grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithContextDialer(func(ctx context.Context, _ string) (net.Conn, error) { return listener.DialContext(ctx) }))
	if err != nil {
		t.Fatal(err)
	}
	defer connection.Close()
	ctx, cancel := context.WithTimeout(t.Context(), 15*time.Second)
	defer cancel()
	stream, err := genmicrophone.NewMicrophoneServiceClient(connection).WatchAvailableMicrophones(ctx, &genmicrophone.WatchAvailableMicrophonesRequest{})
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
