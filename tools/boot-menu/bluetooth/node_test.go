// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"testing"
	"time"
)

// A touch screen like the tablet's made with uinput, so only where that is:
// the virtual machine of tests/test_rec_bluetooth.py runs this one.
func TestRealGlass(t *testing.T) {
	u, err := os.OpenFile("/dev/uinput", os.O_WRONLY, 0)
	if err != nil {
		t.Skip(err)
	}
	defer u.Close()
	do := func(request, arg uintptr) {
		t.Helper()
		if _, _, e := syscall.Syscall(syscall.SYS_IOCTL, u.Fd(), request, arg); e != 0 {
			t.Fatal(e)
		}
	}
	const evBit, keyBit, absBit, create = 0x40045564, 0x40045565, 0x40045567, 0x5501
	do(evBit, 1)
	do(evBit, 3)
	for _, k := range []uintptr{keyPower, keyWakeup, 330} {
		do(keyBit, k)
	}
	for _, a := range []uintptr{0x2f, 0x35, 0x36, 0x39} {
		do(absBit, a)
	}
	var dev struct { // uinput_user_dev
		Name                 [80]byte
		ID                   [4]uint16
		Effects              uint32
		Max, Min, Fuzz, Flat [64]int32
	}
	copy(dev.Name[:], "Test Glass")
	for _, a := range []int{0x2f, 0x35, 0x36, 0x39} {
		dev.Max[a] = 9999
	}
	dev.Max[0x2f] = 9
	if err = binary.Write(u, binary.LittleEndian, &dev); err != nil {
		t.Fatal(err)
	}
	do(create, 0)
	var node string
	for range 50 {
		names, _ := filepath.Glob("/sys/class/input/event*/device/name")
		for _, n := range names {
			if b, _ := os.ReadFile(n); strings.TrimSpace(string(b)) == "Test Glass" {
				node = "/dev/input/" + filepath.Base(filepath.Dir(filepath.Dir(n)))
			}
		}
		if node != "" {
			break
		}
		time.Sleep(100 * time.Millisecond)
	}
	f, err := os.Open(node)
	if err != nil {
		t.Fatal(err)
	}
	defer f.Close()
	if !has(f, 3, 0x2f) || !hasKey(f, keyWakeup) || hasKey(f, volumeUp) {
		t.Fatal("what it can do is read wrong")
	}
	onlyKeys(f, keyWakeup)
	emit := func(events ...[3]int) {
		var b bytes.Buffer
		for _, e := range append(events, [3]int{}) {
			binary.Write(&b, binary.LittleEndian, struct {
				T    [2]int64
				Y, C uint16
				V    int32
			}{Y: uint16(e[0]), C: uint16(e[1]), V: int32(e[2])})
		}
		u.Write(b.Bytes())
	}
	// A finger draws, then the firmware reports two taps.
	emit([3]int{3, 0x39, 7}, [3]int{1, 330, 1})
	for i := range 100 {
		emit([3]int{3, 0x35, i * 10}, [3]int{3, 0x36, i * 20})
	}
	emit([3]int{1, keyPower, 1})
	emit([3]int{1, keyWakeup, 1})
	f.SetReadDeadline(time.Now().Add(3 * time.Second))
	b := make([]byte, 24*64)
	n, err := f.Read(b)
	if err != nil || n != 48 || binary.LittleEndian.Uint16(b[18:]) != keyWakeup || binary.LittleEndian.Uint32(b[20:]) != 1 {
		t.Fatalf("%d bytes came through, %v: % x", n, err, b[:min(n, 96)])
	}
}
