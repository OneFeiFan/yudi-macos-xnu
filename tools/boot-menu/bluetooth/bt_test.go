// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/hex"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"testing"
	"time"
)

const android = `
[Info]
FileSource = Backup
[Adapter]
Address = 7c:2a:db:01:02:03
[c0:11:22:33:44:55]
Name = Xiaomi Focus Pen
AddrType = 1
LE_KEY_PENC = 000102030405060708090a0b0c0d0e0f0000000000000000000002 10
LE_KEY_PID = a0a1a2a3a4a5a6a7a8a9aaabacadaeaf01d0d1d2d3d4d5
[00:1f:20:aa:bb:cc]
Name = Classic Keyboard
DevClass = 1344
LinkKeyType = 5
LinkKey = 000102030405060708090a0b0c0d0e0f
Service = 00001124-0000-1000-8000-00805f9b34fb
[11:22:33:44:55:66]
Name = Phone
LinkKey = 000102030405060708090a0b0c0d0e0f
LinkKeyType = 5
[11:22:33:44:55:77]
Name = Broken Focus Pen
LE_KEY_PENC = 0001
`

func TestBonds(t *testing.T) {
	c := parseConfig(strings.NewReader(strings.ReplaceAll(android, "02 10", "0210")))
	a := adapterAddress(c)
	if a != "7C:2A:DB:01:02:03" {
		t.Fatal(a)
	}
	dir := t.TempDir()
	names, counts, err := importBonds(c, dir, a)
	if err != nil || strings.Join(names, ",") != "Xiaomi Focus Pen,Classic Keyboard" {
		t.Fatal(names, err)
	}
	// Stored under the identity address, key bytes as they are.
	b, err := os.ReadFile(filepath.Join(dir, a, "D0:D1:D2:D3:D4:D5/info"))
	for _, want := range []string{"AddressType=static", "SupportedTechnologies=LE;", "[LongTermKey]\nKey=000102030405060708090A0B0C0D0E0F\nAuthenticated=2\nEncSize=16\nEDiv=0\nRand=0",
		"[IdentityResolvingKey]\nKey=A0A1A2A3A4A5A6A7A8A9AAABACADAEAF", "00001812-", "Trusted=true"} {
		if err != nil || !strings.Contains(string(b), want) {
			t.Error(want, "missing in", string(b), err)
		}
	}
	// Classic link keys are reversed, see ARRAY16_TO_STREAM in AOSP.
	b, _ = os.ReadFile(filepath.Join(dir, a, "00:1F:20:AA:BB:CC/info"))
	if !strings.Contains(string(b), "[LinkKey]\nKey=0F0E0D0C0B0A09080706050403020100\nType=5\nPINLength=0") || !strings.Contains(string(b), "Technologies=BR/EDR;") {
		t.Error(string(b))
	}
	// A bond that BlueZ has refreshed since is not replaced.
	f := filepath.Join(dir, a, "00:1F:20:AA:BB:CC/info")
	os.WriteFile(f, []byte("newer"), 0o600)
	if !strings.HasPrefix(counts, "imported=2 kept=0 ") {
		t.Error(counts)
	}
	if names, counts, _ = importBonds(c, dir, a); len(names) != 0 || !strings.HasPrefix(counts, "imported=0 kept=2 ") {
		t.Error("imported again", names)
	}
	if b, _ = os.ReadFile(f); string(b) != "newer" {
		t.Error("overwrote a bond")
	}
}

func TestBootRates(t *testing.T) {
	if got := bootRates(false); !slices.Equal(got, []bool{true, false}) {
		t.Fatalf("default must try fast then slow, got %v", got)
	}
	if got := bootRates(true); !slices.Equal(got, []bool{false}) {
		t.Fatalf("diagnostic must only try 115200, got %v", got)
	}
}

func TestFirmwareNames(t *testing.T) {
	v := version{ROM: 0x0201, SoC: 0x400c0210}
	if v.suffix() != "21" || strings.Join(v.nvmNames(0x8c), " ") != "hpnv21.b8c hpnv21.bin" {
		t.Error(v.suffix(), v.nvmNames(0x8c))
	}
	v.SoC = 0x400c1211
	if strings.Join(v.nvmNames(0x10c), " ") != "hpnv21g.b10c hpnv21g.bin hpnv21.b10c hpnv21.bin" || strings.Join(v.nvmNames(0), " ") != "hpnv21g.bin hpnv21.bin" {
		t.Error(v.nvmNames(0x10c))
	}
}

func TestPatchNVM(t *testing.T) {
	tag := func(id byte, data string) string {
		b, _ := hex.DecodeString(data)
		return hex.EncodeToString(append([]byte{id, 0, byte(len(b)), 0, 0, 0, 0, 0, 0, 0, 0, 0}, b...))
	}
	make := func(s string) []byte {
		b, _ := hex.DecodeString(s)
		n := uint32(len(b))<<8 | 2
		return append(le.AppendUint32(nil, n), b...)
	}
	in := make(tag(2, "ad5a00000000") + tag(9, "ff") + tag(17, "151122002e00") + tag(27, "00010a"))
	before := bytes.Clone(in)
	out, err := patchNVM(in, 14, []byte{1, 2, 3, 4, 5, 6})
	if err != nil || !bytes.Equal(out, make(tag(2, "010203040506")+tag(9, "ff")+tag(17, "950e22002e00")+tag(27, "01010a"))) || !bytes.Equal(in, before) {
		t.Fatal(err, hex.EncodeToString(out))
	}
	for _, bad := range [][]byte{nil, in[:20], append(bytes.Clone(in), 0), make(tag(9, "ff"))} {
		if _, err := patchNVM(bad, 14, nil); err == nil {
			t.Error("accepted", hex.EncodeToString(bad))
		}
	}
}

func TestPenModel(t *testing.T) {
	for id, want := range map[string]string{"0005:00000022:00004d80": "Focus Pen", "0005:00000022:00005081": "Focus Pen Pro",
		"0003:00000022:00004D80": "", "0005:00000022:00005080": "", "0006:000015D9:000000A3": ""} {
		if got := penModel("DRIVER=hid-generic\nHID_ID=" + id + "\nHID_NAME=x"); got != want {
			t.Error(id, got)
		}
	}
}

func TestHeldKeys(t *testing.T) {
	for _, tt := range []struct {
		report []byte
		want   byte
	}{
		{[]byte{2, 0x4e}, 1},
		{[]byte{2, 0x4b}, 2},
		{[]byte{2, 0, 0x4b, 0x4e}, 3},
		{[]byte{2, 0x6e}, 0}, // F19 remains a keyboard event.
		{[]byte{2, 0}, 0},
	} {
		if got := heldKeys(tt.report); got != tt.want {
			t.Errorf("report %x: got %d, want %d", tt.report, got, tt.want)
		}
	}
}

// The controller of the tablet: asleep, deaf but for 0xfd, and calling.
func TestLink(t *testing.T) {
	ends := func() (*os.File, *os.File) {
		fd, err := syscall.Socketpair(syscall.AF_UNIX, syscall.SOCK_STREAM|syscall.SOCK_NONBLOCK, 0)
		if err != nil {
			t.Fatal(err)
		}
		return os.NewFile(uintptr(fd[0]), "a"), os.NewFile(uintptr(fd[1]), "b")
	}
	wire, chip := ends()
	host, kernel := ends()
	l := &link{u: &uart{f: wire}, host: host, ack: make(chan struct{}, 1), done: make(chan error, 2)}
	go func() { l.done <- l.fromChip() }()
	go func() { l.done <- l.fromHost() }()
	expect := func(f *os.File, want string) {
		t.Helper()
		b := make([]byte, len(want)/2)
		f.SetReadDeadline(time.Now().Add(3 * time.Second))
		if _, err := io.ReadFull(f, b); err != nil || hex.EncodeToString(b) != want {
			t.Fatalf("%x %v, want %s", b, err, want)
		}
	}
	send := func(f *os.File, s string) { b, _ := hex.DecodeString(s); f.Write(b) }
	// Nothing is said before the controller answers, and it is asked again.
	send(kernel, "01560c0101")
	expect(chip, "fdfd")
	send(chip, "fc")
	expect(chip, "01560c0101")
	// While it listens, no more calls. A command in two pieces goes out as one.
	send(kernel, "01030c")
	time.Sleep(20 * time.Millisecond)
	send(kernel, "00")
	expect(chip, "01030c00")
	// Its own calls are answered, and do not reach the kernel, nor does a stray byte.
	send(chip, "fefdfd04")
	expect(chip, "fcfc")
	send(chip, "0e0401030c00"+"77"+"fd"+"0201200400aabbccdd"+"fe")
	expect(kernel, "040e0401030c00"+"0201200400aabbccdd")
	expect(chip, "fc")
	// Quiet for longer than the controller waits: it has to be woken again.
	time.Sleep(2 * quiet)
	send(kernel, "01090c00")
	expect(chip, "fd")
	send(chip, "fc")
	expect(chip, "01090c00")
	if s := l.String(); s != "YUDI_BT_LINK wakes=2 calls=3 silent=0 broken=1 first=77" {
		t.Error(s)
	}
}

func TestFrame(t *testing.T) {
	for s, want := range map[string]int{"01": 0, "01030c00": 4, "01030c02aa": 0, "040e01aa": 4, "040e": 0, "0201200200aabb": 7, "020120": 0,
		"03012001aa": 5, "0501200140aa": 6, "fd": -1, "00": -1, "77040e": -1} {
		b, _ := hex.DecodeString(s)
		if got := frame(b); got != want {
			t.Error(s, got, want)
		}
	}
}

func TestPenMagnet(t *testing.T) {
	var m penMagnet
	for _, s := range []struct {
		a, b string
		want bool
	}{
		{"1", "1", false}, {"1", "1", false}, {"1", "0", true}, {"0", "1", false},
		{"", "1", false}, {"0", "0", false}, {"1", "1", true}, {"1", "1", false},
	} {
		if got := m.edge(s.a, s.b); got != s.want {
			t.Fatalf("hall %s%s trigger=%v", s.a, s.b, got)
		}
	}
	var seated penMagnet
	if seated.edge("0", "1") || !seated.edge("1", "1") {
		t.Fatal("lift after docked boot")
	}
}
