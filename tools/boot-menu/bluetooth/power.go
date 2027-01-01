// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

// What YudiPower.h in the input driver expects, in this order.
const (
	powerType = 0x5951
	percent   = iota // 1
	online
	charging
	minutes
	millivolt
	milliamp
	fullMAh
	designMAh
	cycles
	decikelvin
	commit
)

type battery [commit]int32

func number(path string) (int, bool) {
	b, err := os.ReadFile(path)
	if err != nil {
		return 0, false
	}
	n, err := strconv.Atoi(strings.TrimSpace(string(b)))
	return n, err == nil
}

func clamp(n, lo, hi int) int32 { return int32(min(max(n, lo), hi)) }

// readBattery takes the gauge from /sys/class/power_supply. Only the charge has
// to be there, the rest is for System Information.
func readBattery(class string) (b battery, err error) {
	dir := filepath.Join(class, "battery")
	get := func(name string) int { n, _ := number(filepath.Join(dir, name)); return n }
	n, ok := number(filepath.Join(dir, "capacity"))
	if !ok || n < 0 || n > 100 {
		return b, fmt.Errorf("读不到电量")
	}
	b[percent] = int32(n)
	supplies, _ := filepath.Glob(filepath.Join(class, "*", "online"))
	for _, s := range supplies {
		if on, _ := number(s); on > 0 {
			b[online] = 1
		}
	}
	status, _ := os.ReadFile(filepath.Join(dir, "status"))
	switch strings.TrimSpace(string(status)) {
	case "Charging":
		b[online], b[charging] = 1, 1
	case "Full":
		b[online] = 1
	}
	// Linux says µV, µA and µAh. Drivers disagree on the sign of the current.
	amp := get("current_now") / 1000
	if amp < 0 {
		amp = -amp
	}
	if b[charging] == 0 && b[online] == 0 {
		amp = -amp
	}
	b[millivolt] = clamp(get("voltage_now")/1000, 0, 20000)
	b[milliamp] = clamp(amp, -20000, 20000)
	b[fullMAh] = clamp(get("charge_full")/1000, 0, 30000)
	b[designMAh] = clamp(get("charge_full_design")/1000, 0, 30000)
	b[cycles] = clamp(get("cycle_count"), 0, 10000)
	if t := get("temp"); t != 0 { // tenths of a degree
		b[decikelvin] = clamp(t+2731, 0, 4000)
	}
	// The current jumps about, so the time comes from the charge and is coarse.
	if full := int(b[fullMAh]); full > 0 && amp != 0 {
		left := full * n / 100
		if amp > 0 {
			left = full - left
		} else {
			amp = -amp
		}
		if m := left * 60 / amp; m >= 5 && m < 48*60 {
			b[minutes] = int32((m + 2) / 5 * 5)
		}
	}
	return b, nil
}

// records is one append, which the display's own appends cannot split.
func (b battery) records() []byte {
	var out bytes.Buffer
	for code := percent; code <= commit; code++ {
		v := int32(commit - 1)
		if code < commit {
			v = b[code]
		}
		binary.Write(&out, binary.LittleEndian, struct {
			Type, Code uint16
			Value      int32
		}{powerType, uint16(code), v})
	}
	return out.Bytes()
}

// worth telling at once: what the menu bar shows. The rest can wait a minute.
func (b battery) shown() [3]int32 { return [3]int32{b[percent], b[online], b[charging]} }

// step is the next brightness for a key. Equal steps to the eye are ratios, and
// the panel never goes dark, since nobody could find the key again.
func step(now, top int, up bool) int {
	least := max(top/200, 1)
	next := now * 5 / 6
	if up {
		next = max(now*6/5, now+least)
	}
	return min(max(next, least), top)
}

const (
	keyDown, keyUp = 224, 225 // KEY_BRIGHTNESSDOWN, KEY_BRIGHTNESSUP
	keyPower       = 116
	evKey          = 1
)

// tap is a press of Shift in the input stream. It wakes macOS from sleep and
// does nothing in any program.
func tap() []byte {
	var out bytes.Buffer
	for _, e := range [4][3]int32{{evKey, 42, 1}, {}, {evKey, 42, 0}, {}} {
		binary.Write(&out, binary.LittleEndian, struct {
			Type, Code uint16
			Value      int32
		}{uint16(e[0]), uint16(e[1]), e[2]})
	}
	return out.Bytes()
}

// At this charge macOS is shut down in good order. It may be asleep while Linux
// runs on, and nobody else would save its disk before the gauge is at zero.
const lowest = 3

// reserve counts readings in a row. One odd value must not end a session, and a
// charger that comes in time calls it off.
type reserve int

const (
	wakeAt = 3
	stopAt = 6
)

func (r *reserve) add(b battery) int {
	if b[percent] > lowest || b[online] != 0 || b[charging] != 0 {
		*r = 0
	} else if *r <= stopAt {
		*r++
	}
	return int(*r)
}

// ask leaves the same request as the volume keys do, for yudi-recovery.sh.
func ask(stop string) error {
	f, err := os.OpenFile(stop, os.O_WRONLY|os.O_CREATE|syscall.O_NOFOLLOW, 0o600)
	if err != nil {
		return err
	}
	return f.Close()
}

// watchKeys follows one input node that has a brightness or the power key, until
// it is gone. light is empty without a backlight to set.
func watchKeys(f io.Reader, light string, wake func()) {
	b := make([]byte, 24*16)
	for {
		n, err := f.Read(b)
		if err != nil {
			return
		}
		for e := b[:n]; len(e) >= 24; e = e[24:] {
			code, value := binary.LittleEndian.Uint16(e[18:]), binary.LittleEndian.Uint32(e[20:])
			if binary.LittleEndian.Uint16(e[16:]) != evKey || value == 0 {
				continue
			}
			if code == keyPower && value == 1 {
				wake()
			}
			if light == "" || code != keyUp && code != keyDown {
				continue
			}
			now, ok1 := number(filepath.Join(light, "brightness"))
			top, ok2 := number(filepath.Join(light, "max_brightness"))
			// 0: the display turned the panel off. Leave it to that.
			if ok1 && ok2 && now > 0 && top > 0 {
				os.WriteFile(filepath.Join(light, "brightness"), []byte(strconv.Itoa(step(now, top, code == keyUp))), 0)
			}
		}
	}
}

func hasKey(f *os.File, keys ...int) bool {
	var bits [96]byte
	_, _, e := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), 0x80004520|uintptr(len(bits))<<16|evKey, uintptr(unsafe.Pointer(&bits[0]))) // EVIOCGBIT
	for _, key := range keys {
		if e == 0 && bits[key/8]&(1<<(key%8)) != 0 {
			return true
		}
	}
	return false
}

// node tells an input node from a later one of the same name.
type node struct {
	inode          uint64
	seconds, nanos int64
}

func identity(path string) (n node, ok bool) {
	var st syscall.Stat_t
	if syscall.Stat(path, &st) != nil {
		return n, false
	}
	return node{uint64(st.Ino), int64(st.Ctim.Sec), int64(st.Ctim.Nsec)}, true
}

// gauge tells macOS about the battery and serves the brightness and power keys
// until the module that runs macOS is gone. stop asks for a shutdown.
func gauge(sys, dev, stop string, each time.Duration) error {
	param := filepath.Join(sys, "module/xnu/parameters/input_in")
	var path string
	for range 600 {
		if b, err := os.ReadFile(param); err == nil {
			path = strings.TrimSpace(string(b))
			break
		}
		time.Sleep(each / 5)
	}
	if !filepath.IsAbs(path) {
		return fmt.Errorf("macOS 没有启动")
	}
	out, err := os.OpenFile(path, os.O_WRONLY|os.O_APPEND|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer out.Close()
	lights, _ := filepath.Glob(filepath.Join(sys, "class/backlight/*"))
	light := ""
	if len(lights) == 1 {
		light = lights[0]
	}
	wake := func() { out.Write(tap()) }
	// Every node is opened once, not every five seconds: opening one can power
	// up its device.
	known := map[string]node{}
	closed := make(chan string)
	var last battery
	var low reserve
	for tick := 0; ; tick++ {
		if _, err := os.Stat(param); err != nil {
			return nil
		}
		b, err := readBattery(filepath.Join(sys, "class/power_supply"))
		if err != nil && tick == 0 {
			fmt.Println("YUDI_POWER_NO_BATTERY", err)
		}
		if err == nil && (tick == 0 || b.shown() != last.shown() || tick%12 == 0 && b != last) {
			if _, err := out.Write(b.records()); err != nil {
				return err
			}
			if tick == 0 || b.shown() != last.shown() {
				fmt.Printf("YUDI_POWER percent=%d online=%d charging=%d\n", b[percent], b[online], b[charging])
			}
			last = b
		}
		if err == nil {
			switch low.add(b) {
			case wakeAt: // the shutdown needs macOS awake
				fmt.Printf("YUDI_POWER_LOW percent=%d\n", b[percent])
				wake()
			case stopAt:
				if err := ask(stop); err != nil {
					fmt.Println("YUDI_POWER_STOP_FAILED", err)
					low = 0 // try again
				} else {
					fmt.Printf("YUDI_POWER_STOP percent=%d\n", b[percent])
				}
			}
		}
		nodes, _ := filepath.Glob(filepath.Join(dev, "input/event*"))
		for _, n := range nodes {
			id, ok := identity(n)
			if !ok || known[n] == id {
				continue
			}
			f, err := os.Open(n)
			if err != nil {
				continue
			}
			known[n] = id
			if !hasKey(f, keyUp, keyPower) {
				f.Close()
				continue
			}
			go func() { watchKeys(f, light, wake); f.Close(); closed <- n }()
		}
		for wait := time.After(each); wait != nil; {
			select {
			case n := <-closed:
				delete(known, n)
			case <-wait:
				wait = nil
			}
		}
	}
}
