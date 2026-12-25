package alsa

import (
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"testing"
	"unsafe"

	"golang.org/x/sys/unix"
)

// plugIn makes the files of a sound card
//
// # Parameters
//
//   - t:
//   - dir: The sound directory
//   - number: Number of the sound card
//   - pcm: Its devices, for example D0c for one that records and D0p for one that plays
//   - ports: The links to it
func plugIn(t *testing.T, dir, number string, pcm []string, ports ...string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Join(dir, "by-path"), 0o755); err != nil {
		t.Fatal(err)
	}
	files := []string{"controlC" + number}
	for _, device := range pcm {
		files = append(files, "pcmC"+number+device)
	}
	for _, file := range files {
		if err := os.WriteFile(filepath.Join(dir, file), nil, 0o644); err != nil {
			t.Fatal(err)
		}
	}
	for _, port := range ports {
		if err := os.Symlink("../controlC"+number, filepath.Join(dir, "by-path", port)); err != nil {
			t.Fatal(err)
		}
	}
}

// TestFindMicrophones checks which sound cards are found, and that the UUID only
// depends on the port
//
// # Parameters
//
//   - t:
func TestFindMicrophones(t *testing.T) {
	names := map[string]string{"controlC1": "Blue Yeti", "controlC10": "Blue Yeti", "controlC4": ""}
	errs := map[string]error{"controlC5": fs.ErrPermission, "controlC6": unix.ENODEV, "controlC7": fs.ErrNotExist}
	find := func(dir string) []Microphone {
		t.Helper()
		found, err := findMicrophones(dir, func(path string) (string, error) {
			return names[filepath.Base(path)], errs[filepath.Base(path)]
		})
		if err != nil {
			t.Fatal(err)
		}
		return found
	}

	dir := t.TempDir()
	if got := find(dir); len(got) != 0 {
		t.Errorf("no sound cards: got %v", got)
	}

	recorder := []string{"D0c"}
	plugIn(t, dir, "10", []string{"D0p", "D1c"}, "usb-0:9")
	plugIn(t, dir, "1", recorder, "pci-usb-0:2", "pci-usbv2-0:2")
	plugIn(t, dir, "2", []string{"D0p"}, "speaker")
	plugIn(t, dir, "4", recorder, "port-4")
	plugIn(t, dir, "5", recorder, "port-5")
	plugIn(t, dir, "6", recorder, "port-6-unplugged")
	plugIn(t, dir, "7", recorder, "port-7-unplugged")
	plugIn(t, dir, "8", recorder) // without a port

	first := find(dir)
	var got [][2]string
	for _, microphone := range first {
		got = append(got, [2]string{microphone.Port, microphone.Name})
	}
	want := [][2]string{{"pci-usb-0:2", "Blue Yeti"}, {"port-4", unknownName}, {"port-5", unknownName}, {"usb-0:9", "Blue Yeti"}}
	if !slices.Equal(got, want) {
		t.Errorf("got %q, want %q", got, want)
	}

	// The number of the card and the microphone can change, the port is what counts
	other := t.TempDir()
	plugIn(t, other, "4", recorder, "pci-usb-0:2")
	if again := find(other); len(again) != 1 || again[0].UUID != first[0].UUID {
		t.Errorf("another microphone on the same port: got %v, want the UUID of %v", again, first[0])
	}
	if first[0].UUID == first[3].UUID {
		t.Errorf("two ports have the same UUID")
	}
	// Rooms save this, so it can't ever change
	if got := first[0].UUID.String(); got != "d6be6934-c494-5c5c-8569-d40ae661b3bc" {
		t.Errorf("the UUID of a port changed to %s", got)
	}
}

// TestCardInfo checks the struct against the kernel's, which can't be imported
//
// # Parameters
//
//   - t:
func TestCardInfo(t *testing.T) {
	if size, offset := unsafe.Sizeof(cardInfo{}), unsafe.Offsetof(cardInfo{}.name); size != 376 || offset != 40 {
		t.Errorf("size is %d and name is at %d, want 376 and 40", size, offset)
	}
	if cardInfoRequest != 0x81785501 {
		t.Errorf("got request %#x", cardInfoRequest)
	}
}
