// SPDX-License-Identifier: MIT
package main

import (
	"encoding/binary"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

// The Focus Pen sends its pressure over Bluetooth as input report 5, two bytes
// little endian. nt36532_touch.ko takes that very report from /dev/mipp_pen0
// and merges it with the position from the panel, as it does under Android.
type penNodes struct {
	hidraw string // /sys/class/hidraw
	dev    string // /dev
	sink   string // /dev/mipp_pen0
	keys   string // the side keys held, one byte for tools/boot-native/pen-evdev.h
}

// The panel of this tablet has no side keys. The pen sends them as input
// report 2, one keyboard usage while a key is held and 0 after it. Known from
// focus_pen_ble.py of yym108/xiaomi-pad-7-pro-mainline-linux and UkePenBle.h of
// Allenwdk/NativeFocusPenPro. The third key, F19, is left to macOS as a key.
var sideKeys = []struct {
	usage uint8
	held  byte
	key   uint32
}{
	{0x4e, 1, 0x14b}, // Page Down: BTN_STYLUS
	{0x4b, 2, 0x14c}, // Page Up: BTN_STYLUS2
}

func heldKeys(report []byte) (held byte) {
	for _, u := range report[1:] {
		for _, k := range sideKeys {
			if u == k.usage {
				held |= k.held
			}
		}
	}
	return held
}

// claim takes the two usages from the keyboard that the kernel makes of the
// pen. It would turn pages in macOS with every press.
func claim(input string) error {
	in, err := os.OpenFile(input, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer in.Close()
	for _, k := range sideKeys {
		entry := make([]byte, 40) // struct input_keymap_entry
		entry[1] = 4
		binary.LittleEndian.PutUint32(entry[4:], k.key)
		binary.LittleEndian.PutUint32(entry[8:], 7<<16|uint32(k.usage))
		if _, _, e := syscall.Syscall(syscall.SYS_IOCTL, in.Fd(), 0x40284504, uintptr(unsafe.Pointer(&entry[0]))); e != 0 && e != syscall.EINVAL {
			return e // EINVAL: another of the pen's nodes, without this key
		}
	}
	return nil
}

func penModel(uevent string) string {
	id := ""
	for _, l := range strings.Split(uevent, "\n") {
		if v, ok := strings.CutPrefix(l, "HID_ID="); ok {
			id = strings.ToUpper(v)
		}
	}
	return map[string]string{"0005:00000022:00004D80": "Focus Pen", "0005:00000022:00005081": "Focus Pen Pro"}[id]
}

func (p penNodes) find() (node, model string) {
	all, _ := filepath.Glob(filepath.Join(p.hidraw, "hidraw*"))
	for _, h := range all {
		b, err := os.ReadFile(filepath.Join(h, "device/uevent"))
		if m := penModel(string(b)); err == nil && m != "" {
			return filepath.Join(p.dev, filepath.Base(h)), m
		}
	}
	return "", ""
}

// taker is for reports that do not come by hidraw.
func (p penNodes) taker() func(string, []byte) {
	var out *os.File
	return func(_ string, report []byte) {
		if report[0] == 2 {
			if f, err := os.OpenFile(p.keys, os.O_WRONLY|os.O_CREATE|syscall.O_NOFOLLOW, 0o600); err == nil {
				f.WriteAt([]byte{heldKeys(report)}, 0)
				f.Close()
			}
			return
		}
		if out == nil {
			out, _ = os.OpenFile(p.sink, os.O_WRONLY, 0)
		}
		if out == nil {
			return
		}
		if _, err := out.Write(report[:min(len(report), 15)]); err != nil {
			out.Close()
			out = nil
		}
	}
}

// connected is told about every change, so that the panel starts and stops
// looking for the pen together with the link.
func (p penNodes) run(missing func(), connected func(string, bool)) {
	for ; ; time.Sleep(500 * time.Millisecond) {
		node, model := p.find()
		if node == "" {
			missing()
			continue
		}
		in, err := os.Open(node)
		if err != nil {
			continue
		}
		out, err := os.OpenFile(p.sink, os.O_WRONLY, 0)
		if err != nil {
			fmt.Println("触控驱动没有提供压感入口：", err)
		}
		fmt.Println("YUDI_PEN_CONNECTED", model)
		inputs, _ := filepath.Glob(filepath.Join(p.hidraw, filepath.Base(node), "device/input/input*/event*"))
		for _, i := range inputs {
			if err := claim(filepath.Join(p.dev, "input", filepath.Base(i))); err != nil {
				fmt.Println("笔的侧键仍会作为键盘按键上报：", err)
			}
		}
		keys, err := os.OpenFile(p.keys, os.O_RDWR|os.O_CREATE|syscall.O_NOFOLLOW, 0o600)
		if err != nil {
			fmt.Println("不能传递笔的侧键：", err)
		}
		hold := func(held byte) {
			if keys != nil {
				keys.WriteAt([]byte{held}, 0)
			}
		}
		hold(0)
		connected(model, true)
		report := make([]byte, 64)
		for {
			n, err := in.Read(report)
			if err != nil {
				break
			}
			if n >= 2 && report[0] == 2 {
				hold(heldKeys(report[:n]))
			}
			if n >= 3 && report[0] == 5 && out != nil {
				// The driver copies at most 15 bytes and zeroes the rest.
				if _, err = out.Write(report[:min(n, 15)]); err != nil {
					out.Close()
					out, _ = os.OpenFile(p.sink, os.O_WRONLY, 0)
				}
			}
		}
		in.Close()
		hold(0)
		if keys != nil {
			keys.Close()
		}
		if out != nil {
			// No stale pressure when the pen vanishes in mid stroke.
			out.Write([]byte{5, 0, 0})
			out.Close()
		}
		fmt.Println("YUDI_PEN_GONE")
		connected(model, false)
	}
}

// The paired pen may advertise only briefly when docked or removed. Reuse
// the existing HID poll while the pen is missing, never a continuous scan.
type penMagnet struct {
	known, docked bool
}

func (m *penMagnet) edge(a, b string) bool {
	if (a != "0" && a != "1") || (b != "0" && b != "1") {
		return false
	}
	docked := a == "0" || b == "0"
	changed := m.known && m.docked != docked
	m.known, m.docked = true, docked
	return changed
}

func missingPen(script string) func() {
	var magnet penMagnet
	busy := make(chan struct{}, 1)
	return func() {
		if script == "" {
			return
		}
		a, err := os.ReadFile("/sys/class/qcom-battery/pen_hall3")
		if err != nil {
			return
		}
		b, err := os.ReadFile("/sys/class/qcom-battery/pen_hall4")
		if err != nil || !magnet.edge(strings.TrimSpace(string(a)), strings.TrimSpace(string(b))) {
			return
		}
		select {
		case busy <- struct{}{}:
			// Do not block hidraw discovery or pressure delivery on bluetoothctl.
			go func() {
				defer func() { <-busy }()
				cmd := exec.Command("/system/bin/sh", script, "reconnect-pen")
				cmd.Stdout, cmd.Stderr = os.Stdout, os.Stderr
				cmd.SysProcAttr = &syscall.SysProcAttr{Pdeathsig: syscall.SIGTERM}
				if err := cmd.Run(); err != nil {
					fmt.Println("YUDI_PEN_RECONNECT incomplete", err)
				}
			}()
		default:
		}
	}
}
