// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func put(t *testing.T, root string, files map[string]string) {
	t.Helper()
	for name, text := range files {
		p := filepath.Join(root, name)
		os.MkdirAll(filepath.Dir(p), 0o755)
		if err := os.WriteFile(p, []byte(text+"\n"), 0o644); err != nil {
			t.Fatal(err)
		}
	}
}

func TestBattery(t *testing.T) {
	d := t.TempDir()
	if _, err := readBattery(d); err == nil {
		t.Error("no battery")
	}
	put(t, d, map[string]string{"battery/capacity": "57", "battery/status": "Discharging", "battery/current_now": "1150000", "battery/voltage_now": "7743000",
		"battery/charge_full": "9800000", "battery/charge_full_design": "10000000", "battery/cycle_count": "88", "battery/temp": "314", "usb/online": "0", "dc/online": "0"})
	b, err := readBattery(d)
	if want := (battery{0, 57, 0, 0, 290, 7743, -1150, 9800, 10000, 88, 3045}); err != nil || b != want {
		t.Error(b, err)
	}
	put(t, d, map[string]string{"battery/status": "Charging", "battery/current_now": "-3000000", "usb/online": "1"})
	if b, _ = readBattery(d); b[online] != 1 || b[charging] != 1 || b[milliamp] != 3000 || b[minutes] != 85 {
		t.Error(b)
	}
	put(t, d, map[string]string{"battery/status": "Full", "battery/capacity": "100", "battery/current_now": "0"})
	if b, _ = readBattery(d); b[online] != 1 || b[charging] != 0 || b[minutes] != 0 {
		t.Error(b)
	}
	// On a charger that is too weak, or held at a limit.
	put(t, d, map[string]string{"battery/status": "Not charging", "battery/capacity": "80", "battery/temp": "-50"})
	if b, _ = readBattery(d); b[online] != 1 || b[charging] != 0 || b[decikelvin] != 2681 {
		t.Error(b)
	}
	put(t, d, map[string]string{"battery/capacity": "101"})
	if _, err := readBattery(d); err == nil {
		t.Error("101 %")
	}
}

func TestBrightness(t *testing.T) {
	for _, top := range []int{255, 2047, 16383} {
		n, presses := top, 0
		for ; n > max(top/200, 1) && presses < 100; presses++ {
			if next := step(n, top, false); next >= n {
				t.Fatal("stuck at", n)
			} else {
				n = next
			}
		}
		if n < 1 || presses < 15 || presses > 40 {
			t.Error(top, n, presses)
		}
		for range 60 {
			n = step(n, top, true)
		}
		if n != top {
			t.Error("up", top, n)
		}
	}
	// Two presses and a repeat down, a release and another key do nothing.
	d := t.TempDir()
	put(t, d, map[string]string{"brightness": "1000", "max_brightness": "2000"})
	var ev bytes.Buffer
	for _, e := range [][3]int{{1, 224, 1}, {0, 0, 0}, {1, 224, 2}, {1, 224, 0}, {1, 30, 1}, {4, 224, 1}} {
		binary.Write(&ev, binary.LittleEndian, struct {
			T    [2]int64
			Y, C uint16
			V    int32
		}{Y: uint16(e[0]), C: uint16(e[1]), V: int32(e[2])})
	}
	again := bytes.NewReader(ev.Bytes())
	newKeys(t.TempDir(), d, io.Discard).watch(&ev, false)
	if n, _ := number(d + "/brightness"); n != 694 {
		t.Error(n)
	}
	// The panel is off.
	put(t, d, map[string]string{"brightness": "0"})
	newKeys(t.TempDir(), d, io.Discard).watch(again, false)
	if n, _ := number(d + "/brightness"); n != 0 {
		t.Error("woke the panel", n)
	}
}

// The driver's own parser has to read the same.
const parser = `
#include <cstdio>
#include "YudiPower.h"
int main() { YudiPower p{}, o; struct { uint16_t t, c; int32_t v; } e;
while (fread(&e, 8, 1, stdin) == 1) if (e.t == YUDI_POWER_TYPE && p.feed(e.c, e.v, o)) { for (int i = 1; i < YUDI_POWER_COMMIT; i++) printf("%d ", o.value[i]); puts(""); } }`

func TestParser(t *testing.T) {
	gcc, err := exec.LookPath("g++")
	if err != nil {
		t.Skip("needs g++")
	}
	d := t.TempDir()
	put(t, d, map[string]string{"p.cc": parser})
	if out, err := exec.Command(gcc, "-std=c++17", "-Wall", "-Wextra", "-Werror", "-I", "../../../source/xnulinux/kexts/XnuInput", "-o", d+"/p", d+"/p.cc").CombinedOutput(); err != nil {
		t.Fatal(string(out))
	}
	good := battery{0, 57, 1, 0, 290, 7743, -1150, 9800, 10000, 88, 3045}.records()
	bad := battery{0, 157, 1, 0, 290, 7743, -1150, 9800, 10000, 88, 3045}.records()
	c := exec.Command(d + "/p")
	// Whole, out of range, without its start, without an end and then whole again.
	c.Stdin = bytes.NewReader(bytes.Join([][]byte{good, bad, good[8:], good[:40], good, good}, nil))
	out, err := c.Output()
	line := "57 1 0 290 7743 -1150 9800 10000 88 3045 \n"
	if err != nil || string(out) != line+line+line {
		t.Errorf("%v %q", err, out)
	}
	if len(good) != 11*8 {
		t.Error(len(good))
	}
}

func TestGauge(t *testing.T) {
	d := t.TempDir()
	put(t, d, map[string]string{"module/xnu/parameters/input_in": d + "/input", "input": "", "class/power_supply/battery/capacity": "57", "class/power_supply/battery/status": "Discharging"})
	os.Truncate(d+"/input", 0)
	done := make(chan error)
	go func() { done <- gauge(d, d, d+"/stop", 10*time.Millisecond) }()
	size := func(n int64) {
		t.Helper()
		for range 200 {
			if s, err := os.Stat(d + "/input"); err == nil && s.Size() == n {
				return
			}
			time.Sleep(5 * time.Millisecond)
		}
		s, _ := os.Stat(d + "/input")
		t.Fatal(s.Size(), "instead of", n)
	}
	size(88)
	time.Sleep(200 * time.Millisecond)
	size(88) // nothing new, nothing said
	put(t, d, map[string]string{"class/power_supply/battery/capacity": "56"})
	size(176)
	os.RemoveAll(d + "/module")
	if err := <-done; err != nil {
		t.Error(err)
	}
	if err := gauge(d, d, d+"/stop", time.Microsecond); err == nil || !strings.Contains(err.Error(), "没有启动") {
		t.Error(err)
	}
}

func TestReserve(t *testing.T) {
	var r reserve
	at := func(percent_, online_, charging_ int32) int {
		var b battery
		b[percent], b[online], b[charging] = percent_, online_, charging_
		return r.add(b)
	}
	// One odd reading, then a charger in the last moment.
	if at(0, 0, 0) != 1 || at(40, 0, 0) != 0 {
		t.Error("an odd reading")
	}
	for i := 1; i < stopAt; i++ {
		if at(lowest, 0, 0) != i {
			t.Error(i)
		}
	}
	if at(lowest, 1, 0) != 0 || at(1, 1, 1) != 0 || at(lowest+1, 0, 0) != 0 {
		t.Error("a charger")
	}
	// The request is made once.
	stops := 0
	for range 50 {
		if at(1, 0, 0) == stopAt {
			stops++
		}
	}
	if stops != 1 {
		t.Error(stops)
	}
}

func TestEmpty(t *testing.T) {
	d := t.TempDir()
	put(t, d, map[string]string{"module/xnu/parameters/input_in": d + "/input", "class/power_supply/battery/capacity": "2",
		"class/power_supply/battery/status": "Discharging", "class/power_supply/usb/online": "0"})
	os.WriteFile(d+"/input", nil, 0o600)
	done := make(chan error)
	// Without the session's folder there is nobody to ask, yet.
	go func() { done <- gauge(d, d, d+"/live/stop", 5*time.Millisecond) }()
	time.Sleep(100 * time.Millisecond)
	os.Mkdir(d+"/live", 0o700)
	for range 200 {
		if _, err := os.Stat(d + "/live/stop"); err == nil {
			break
		}
		time.Sleep(5 * time.Millisecond)
	}
	if _, err := os.Stat(d + "/live/stop"); err != nil {
		t.Fatal("macOS was not shut down")
	}
	// It was woken first, with the battery's own records left whole.
	in, _ := os.ReadFile(d + "/input")
	if len(in)%8 != 0 || !bytes.HasPrefix(in[88:], tap()) {
		t.Errorf("%x", in)
	}
	os.RemoveAll(d + "/module")
	if err := <-done; err != nil {
		t.Error(err)
	}
}

func newKeys(sys, light string, out io.Writer) *keys {
	return &keys{out: out, sys: sys, light: light, down: map[int]bool{}, sent: map[int]int{}}
}

// press plays code/value pairs through one node, which is gone afterwards.
func press(k *keys, events ...[2]int) {
	var ev bytes.Buffer
	for _, e := range events {
		binary.Write(&ev, binary.LittleEndian, struct {
			T    [2]int64
			Y, C uint16
			V    int32
		}{Y: evKey, C: uint16(e[0]), V: int32(e[1])})
	}
	k.watch(&ev, false)
}

func TestPowerKey(t *testing.T) {
	sys := t.TempDir()
	sleep := encode(record{powerType, powerSleep, 1})
	try := func(want []byte, state string) {
		t.Helper()
		if state != "" {
			put(t, sys, map[string]string{"class/drm/card0-DSI-1/enabled": state, "class/drm/card0-DP-1/enabled": "disabled"})
		}
		var out bytes.Buffer
		press(newKeys(sys, "", &out), [2]int{keyPower, 1}, [2]int{keyPower, 2}, [2]int{keyPower, 0})
		if !bytes.Equal(out.Bytes(), want) {
			t.Errorf("%q: %x", state, out.Bytes())
		}
	}
	try(tap(), "") // not known
	try(sleep, "enabled")
	try(tap(), "disabled")
	// What XNU looks for while it sleeps, and nothing left pressed.
	if b := tap(); len(b) != 32 || !bytes.Equal(b[:8], []byte{1, 0, 42, 0, 1, 0, 0, 0}) || !bytes.Equal(b[16:24], []byte{1, 0, 42, 0, 0, 0, 0, 0}) {
		t.Errorf("%x", b)
	}
	// The sleep request is no key to XNU, which would wake on it.
	if binary.LittleEndian.Uint16(sleep) == evKey {
		t.Error("wakes")
	}
}

func TestTwoTaps(t *testing.T) {
	sys := t.TempDir()
	try := func(state string, want []byte, events ...[2]int) {
		t.Helper()
		put(t, sys, map[string]string{"class/drm/card0-DSI-1/enabled": state})
		var ev, out bytes.Buffer
		for _, e := range events {
			binary.Write(&ev, binary.LittleEndian, struct {
				T    [2]int64
				Y, C uint16
				V    int32
			}{Y: evKey, C: uint16(e[0]), V: int32(e[1])})
		}
		newKeys(sys, "", &out).watch(&ev, true)
		if !bytes.Equal(out.Bytes(), want) {
			t.Errorf("%s %v: %x", state, events, out.Bytes())
		}
	}
	try("disabled", tap(), [2]int{keyWakeup, 1}, [2]int{keyWakeup, 0})
	try("enabled", nil, [2]int{keyWakeup, 1}, [2]int{keyWakeup, 0})
	// Letters and swipes of the same firmware, and an ordinary finger.
	try("disabled", nil, [2]int{keyPower, 1}, [2]int{keyPower, 0}, [2]int{330, 1}, [2]int{330, 0})
	if err := twoTaps(t.TempDir(), 1); err == nil {
		t.Error("no such device")
	}
}

func TestMediaKeys(t *testing.T) {
	sys := t.TempDir()
	put(t, sys, map[string]string{"class/drm/card0-DSI-1/enabled": "enabled"})
	key := func(code uint16, v int32) []byte { return encode(record{evKey, code, v}, record{}) }
	join := func(b ...[]byte) []byte { return bytes.Join(b, nil) }
	check := func(what string, out *bytes.Buffer, want []byte) {
		t.Helper()
		if !bytes.Equal(out.Bytes(), want) {
			t.Errorf("%s: %x instead of %x", what, out.Bytes(), want)
		}
		out.Reset()
	}
	var out bytes.Buffer
	k := newKeys(sys, "", &out)
	press(k, [2]int{volumeUp, 1}, [2]int{volumeUp, 2}, [2]int{volumeUp, 0}, [2]int{30, 1}, [2]int{164, 1}, [2]int{164, 0})
	check("held, a letter, play", &out, join(key(115, 1), key(115, 0), key(164, 1), key(164, 0)))
	press(k, [2]int{volumeDown, 1})
	check("unplugged", &out, join(key(114, 1), key(114, 0)))

	// The tablet's two buttons are two nodes. Together they are no volume.
	up, down := map[int]bool{}, map[int]bool{}
	k.event(volumeUp, 1, up)
	check("the first", &out, key(115, 1))
	k.event(volumeDown, 1, down)
	check("the pair", &out, key(115, 0))
	k.event(volumeUp, 0, up)
	k.event(volumeUp, 1, up)
	k.event(volumeUp, 0, up)
	k.event(volumeDown, 0, down)
	check("until both are up", &out, nil)
	k.event(volumeDown, 1, down)
	k.event(volumeDown, 0, down)
	check("single again", &out, join(key(114, 1), key(114, 0)))

	// The same key on two keyboards is released once, by the last.
	k.event(113, 1, up)
	k.event(113, 1, down)
	k.event(113, 0, up)
	check("held by the other", &out, key(113, 1))
	k.event(113, 0, down)
	check("released", &out, key(113, 0))

	// Dark: no volume, but a key from before is let go.
	k.event(volumeUp, 1, up)
	put(t, sys, map[string]string{"class/drm/card0-DSI-1/enabled": "disabled"})
	k.event(volumeUp, 0, up)
	check("released in the dark", &out, join(key(115, 1), key(115, 0)))
	press(k, [2]int{volumeUp, 1}, [2]int{volumeUp, 0}, [2]int{164, 1}, [2]int{164, 0})
	check("dark", &out, nil)
}

func TestIdentity(t *testing.T) {
	d := t.TempDir()
	put(t, d, map[string]string{"event0": ""})
	a, ok := identity(d + "/event0")
	b, _ := identity(d + "/event0")
	if !ok || a != b {
		t.Error("the same node")
	}
	put(t, d, map[string]string{"new": ""})
	os.Rename(d+"/new", d+"/event0")
	if c, _ := identity(d + "/event0"); c == a {
		t.Error("a new node of the same name")
	}
	if _, ok := identity(d + "/gone"); ok {
		t.Error("no node")
	}
}
