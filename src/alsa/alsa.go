// Package alsa finds the microphones that are plugged into this computer
package alsa

import (
	"bytes"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"unsafe"

	"github.com/google/uuid"
	"golang.org/x/sys/unix"
)

// SoundDir is where Linux puts the sound devices
const SoundDir = "/dev/snd"

// Name of a microphone that we can't get the real one of
const unknownName = "Unknown microphone"

// Namespace of the UUIDs that are made from a port. Changing it changes the UUID
// of every microphone, so rooms wouldn't find theirs anymore.
var portNamespace = uuid.MustParse("5d0c5b0e-7a0e-4c39-9a39-0b6f6f3c9a11")

// What a control device is called, with the number of its sound card
var controlDevice = regexp.MustCompile(`^controlC(\d+)$`)

// Microphone is a sound card that can record
type Microphone struct {
	// Made from the port, so it's always the same for the same port
	UUID uuid.UUID

	// Port it's plugged into, for example pci-0000:00:14.0-usb-0:2:1.0
	Port string

	// Human readable, for example Blue Yeti
	Name string
}

// FindMicrophones finds every microphone that is plugged in, sorted by port. Sound
// cards that can't record are left out.
//
// # Parameters
//
//   - soundDir: See SoundDir
//
// # Returns
//
//   - []Microphone: Empty if there are none
//   - error:
func FindMicrophones(soundDir string) ([]Microphone, error) {
	return findMicrophones(soundDir, readCardName)
}

func findMicrophones(soundDir string, readName func(controlPath string) (string, error)) ([]Microphone, error) {
	// Links from the port of every sound card to its control device, made by udev
	byPath := filepath.Join(soundDir, "by-path")
	links, err := os.ReadDir(byPath)
	if errors.Is(err, fs.ErrNotExist) {
		// It only exists if there is a sound card
		return nil, nil
	}
	if err != nil {
		return nil, err
	}

	var microphones []Microphone
	found := map[string]bool{}
	for _, link := range links {
		// Anything in here can be unplugged at any time, so skip what is gone
		target, err := os.Readlink(filepath.Join(byPath, link.Name()))
		if err != nil {
			continue
		}
		control := controlDevice.FindStringSubmatch(filepath.Base(target))
		// Newer versions of udev make two links for a USB port, with usb and usbv2
		// in the name. They are sorted, so this always keeps the usb one.
		if control == nil || found[control[1]] {
			continue
		}

		// The names of devices that can record end with a c, for capture
		recorders, err := filepath.Glob(filepath.Join(soundDir, "pcmC"+control[1]+"D*c"))
		if err != nil {
			return nil, err
		}
		if len(recorders) == 0 {
			continue
		}

		name, err := readName(filepath.Join(soundDir, control[0]))
		if errors.Is(err, fs.ErrNotExist) || errors.Is(err, unix.ENODEV) {
			continue
		}
		if err != nil || name == "" {
			name = unknownName
		}
		found[control[1]] = true
		microphones = append(microphones, Microphone{
			UUID: uuid.NewSHA1(portNamespace, []byte(link.Name())),
			Port: link.Name(),
			Name: name,
		})
	}
	return microphones, nil
}

// cardInfo is struct snd_ctl_card_info in sound/asound.h
type cardInfo struct {
	card       int32
	_          int32
	id         [16]byte
	driver     [16]byte
	name       [32]byte
	longname   [80]byte
	_          [16]byte
	mixername  [80]byte
	components [128]byte
}

// SNDRV_CTL_IOCTL_CARD_INFO in sound/asound.h: _IOR('U', 0x01, struct snd_ctl_card_info)
const cardInfoRequest = 2<<30 | unsafe.Sizeof(cardInfo{})<<16 | 'U'<<8 | 0x01

// readCardName asks a sound card for its name. /proc/asound has it too, but Docker
// hides that from containers.
//
// # Parameters
//
//   - controlPath: For example /dev/snd/controlC0
//
// # Returns
//
//   - string:
//   - error:
func readCardName(controlPath string) (string, error) {
	device, err := os.OpenFile(controlPath, os.O_RDONLY|unix.O_NONBLOCK, 0)
	if err != nil {
		return "", err
	}
	defer device.Close()

	var info cardInfo
	if _, _, errno := unix.Syscall(unix.SYS_IOCTL, device.Fd(), cardInfoRequest, uintptr(unsafe.Pointer(&info))); errno != 0 {
		return "", errno
	}
	name, _, _ := bytes.Cut(info.name[:], []byte{0})
	return string(bytes.ToValidUTF8(bytes.TrimSpace(name), nil)), nil
}
