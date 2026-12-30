// SPDX-License-Identifier: MIT
package main

import (
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"
)

// The Focus Pen sends its pressure over Bluetooth as input report 5, two bytes
// little endian. nt36532_touch.ko takes that very report from /dev/mipp_pen0
// and merges it with the position from the panel, as it does under Android.
type penNodes struct {
	hidraw string // /sys/class/hidraw
	dev    string // /dev
	sink   string // /dev/mipp_pen0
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

// connected is told about every change, so that the panel starts and stops
// looking for the pen together with the link.
func (p penNodes) run(connected func(string, bool)) {
	for ; ; time.Sleep(500 * time.Millisecond) {
		node, model := p.find()
		if node == "" {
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
		connected(model, true)
		report := make([]byte, 64)
		for {
			n, err := in.Read(report)
			if err != nil {
				break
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
		if out != nil {
			// No stale pressure when the pen vanishes in mid stroke.
			out.Write([]byte{5, 0, 0})
			out.Close()
		}
		fmt.Println("YUDI_PEN_GONE")
		connected(model, false)
	}
}
