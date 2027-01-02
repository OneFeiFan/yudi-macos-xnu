// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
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
	keyWakeup      = 143
	volumeDown     = 114
	volumeUp       = 115
	evKey          = 1
	powerSleep     = 32 // YUDI_POWER_SLEEP
)

// media are the keys that macOS takes from any keyboard: mute, volume, next,
// play and previous. The display leaves them alone.
var media = []int{113, volumeDown, volumeUp, 163, 164, 165}

type record struct {
	Type, Code uint16
	Value      int32
}

func encode(records ...record) []byte {
	var out bytes.Buffer
	binary.Write(&out, binary.LittleEndian, records)
	return out.Bytes()
}

// tap is a press of Shift in the input stream. It wakes macOS from sleep and
// does nothing in any program.
func tap() []byte {
	return encode(record{evKey, 42, 1}, record{}, record{evKey, 42, 0}, record{})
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

// panel tells whether the screen is lit, from the connector that the display
// takes off its CRTC for sleep. known is false without such a file.
func panel(sys string) (lit, known bool) {
	files, _ := filepath.Glob(filepath.Join(sys, "class/drm/card*-*/enabled"))
	for _, f := range files {
		if b, err := os.ReadFile(f); err == nil {
			known = true
			lit = lit || strings.TrimSpace(string(b)) == "enabled"
		}
	}
	return
}

// keys serves what the keyboards and the tablet's own buttons have beside
// letters. Every node has a goroutine, the state is common: the two volume
// buttons of the tablet are two nodes.
type keys struct {
	sync.Mutex
	out   io.Writer
	sys   string
	light string       // empty without a backlight to set
	down  map[int]bool // the tablet's volume buttons, as they are
	sent  map[int]int  // pressed in macOS, from that many nodes
	both  bool         // both volume buttons ask for a shutdown, see panel.c
}

func (k *keys) send(code int, press bool) {
	n := k.sent[code]
	if press {
		k.sent[code]++
	} else if n > 0 {
		k.sent[code]--
	}
	switch {
	case press && n == 0:
		k.out.Write(encode(record{evKey, uint16(code), 1}, record{}))
	case !press && n == 1:
		k.out.Write(encode(record{evKey, uint16(code), 0}, record{}))
	}
}

func (k *keys) brightness(up bool) {
	now, ok1 := number(filepath.Join(k.light, "brightness"))
	top, ok2 := number(filepath.Join(k.light, "max_brightness"))
	// 0: the display turned the panel off. Leave it to that.
	if k.light != "" && ok1 && ok2 && now > 0 && top > 0 {
		os.WriteFile(filepath.Join(k.light, "brightness"), []byte(strconv.Itoa(step(now, top, up))), 0)
	}
}

// volume keeps the pair apart from the single buttons. What the first one of a
// pair has begun ends when the second comes, and both have to go up again.
func (k *keys) volume(code int, press bool, mine map[int]bool) bool {
	k.down[code] = press
	if k.down[volumeUp] && k.down[volumeDown] {
		k.both = true
		for _, c := range []int{volumeUp, volumeDown} {
			for k.sent[c] > 0 {
				k.send(c, false)
			}
			delete(mine, c)
		}
	}
	if k.both {
		k.both = k.down[volumeUp] || k.down[volumeDown]
		return false
	}
	return true
}

// served are the keys that event has something to do for.
var served = append([]int{keyUp, keyDown, keyPower}, media...)

func (k *keys) event(code, value int, mine map[int]bool) {
	if !slices.Contains(served, code) {
		return // letters are the display's, and too many to look at the panel for
	}
	k.Lock()
	defer k.Unlock()
	lit, known := panel(k.sys)
	switch {
	case (code == keyUp || code == keyDown) && value != 0:
		k.brightness(code == keyUp)
	case code == keyPower && value == 1:
		// Unknown counts as dark: a key that only wakes is better than one
		// that cannot.
		if lit {
			fmt.Println("YUDI_KEY_POWER sleep")
			k.out.Write(encode(record{powerType, powerSleep, 1}))
		} else {
			fmt.Println("YUDI_KEY_POWER wake")
			k.out.Write(tap())
		}
	case slices.Contains(media, code) && value != 2:
		if (code == volumeUp || code == volumeDown) && !k.volume(code, value == 1, mine) {
			return
		}
		if value == 1 {
			// In the dark it would wake macOS, and nobody sees what it does.
			if (lit || !known) && !mine[code] {
				mine[code] = true
				k.send(code, true)
			}
		} else if mine[code] {
			delete(mine, code)
			k.send(code, false)
		}
	}
}

// glass is the touch screen's node. In the dark its firmware looks for two taps
// of a finger and reports them as one key. All its other gestures report the
// power key, asked for or not, and mean nothing here.
func (k *keys) glass(code, value int) {
	if code != keyWakeup || value != 1 {
		return
	}
	k.Lock()
	defer k.Unlock()
	if lit, _ := panel(k.sys); !lit {
		fmt.Println("YUDI_KEY_TOUCH wake")
		k.out.Write(tap())
	}
}

// watch follows one input node until it is gone, and lets go of its keys then.
func (k *keys) watch(f io.Reader, touch bool) {
	mine := map[int]bool{}
	defer func() {
		k.Lock()
		defer k.Unlock()
		for code := range mine {
			if code == volumeUp || code == volumeDown {
				k.down[code] = false
			}
			k.send(code, false)
		}
	}()
	b := make([]byte, 24*16)
	for {
		n, err := f.Read(b)
		if err != nil {
			return
		}
		for e := b[:n]; len(e) >= 24; e = e[24:] {
			if binary.LittleEndian.Uint16(e[16:]) != evKey {
				continue
			}
			code, value := int(binary.LittleEndian.Uint16(e[18:])), int(int32(binary.LittleEndian.Uint32(e[20:])))
			if touch {
				k.glass(code, value)
			} else {
				k.event(code, value, mine)
			}
		}
	}
}

// twoTaps makes the stock touch driver listen in the dark instead of going to
// deep sleep: /dev/xiaomi-touch of xiaomi_touch.ko, SET_CUR_VALUE of
// Touch_Doubletap_Mode. Android sets the same for "double tap to wake". The
// driver takes 256 numbers, the first one is not for it.
func twoTaps(dev string, on int32) error {
	const setValue, doubleTap = 0x5400, 14
	arg := [256]int32{0, doubleTap, on}
	return ioctl(filepath.Join(dev, "xiaomi-touch"), setValue, uintptr(unsafe.Pointer(&arg[0])))
}

// onlyKeys keeps what is not a key from waking this program: a finger on the glass
// reports 240 times a second. Without it the events are only skipped.
func onlyKeys(f *os.File, codes ...int) {
	type mask struct {
		kind, size uint32
		codes      uint64
	}
	const evAbs, evMsc, set = 3, 4, 0x40104593 // EVIOCSMASK
	var keep [96]byte
	for _, c := range codes {
		keep[c/8] |= 1 << (c % 8)
	}
	none := [8]byte{}
	for _, m := range []struct {
		kind uint32
		bits []byte
	}{{evKey, keep[:]}, {evAbs, none[:]}, {2, none[:]}, {evMsc, none[:]}} {
		arg := mask{m.kind, uint32(len(m.bits)), uint64(uintptr(unsafe.Pointer(&m.bits[0])))}
		syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), set, uintptr(unsafe.Pointer(&arg)))
		runtime.KeepAlive(m.bits)
	}
}

func hasKey(f *os.File, keys ...int) bool { return has(f, evKey, keys...) }

// has: whether the node can report one of these codes of a kind.
func has(f *os.File, kind uintptr, keys ...int) bool {
	var bits [96]byte
	_, _, e := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), 0x80004520|uintptr(len(bits))<<16|kind, uintptr(unsafe.Pointer(&bits[0]))) // EVIOCGBIT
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

// gauge tells macOS about the battery and serves the keys beside the letters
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
	buttons := &keys{out: out, sys: sys, down: map[int]bool{}, sent: map[int]int{}}
	if len(lights) == 1 {
		buttons.light = lights[0]
	}
	if err := twoTaps(dev, 1); err != nil {
		fmt.Println("YUDI_TOUCH_WAKE_UNAVAILABLE", err)
	} else {
		fmt.Println("YUDI_TOUCH_WAKE on")
		defer twoTaps(dev, 0)
	}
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
				out.Write(tap())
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
			const slot = 0x2f // ABS_MT_SLOT
			touch := has(f, 3, slot) && hasKey(f, keyWakeup)
			if !touch && !hasKey(f, served...) {
				f.Close()
				continue
			}
			if touch {
				onlyKeys(f, keyWakeup)
			} else {
				onlyKeys(f, served...)
			}
			go func() { buttons.watch(f, touch); f.Close(); closed <- n }()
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
