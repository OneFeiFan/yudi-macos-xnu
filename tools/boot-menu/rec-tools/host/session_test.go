// SPDX-License-Identifier: MIT
package main

import (
	"fmt"
	"os"
	"strings"
	"testing"
	"time"
)

func fake(t *testing.T) *host {
	d := t.TempDir()
	for _, p := range []string{"/t", "/tmp", "/sys/module", "/sys/class/kgsl/kgsl", "/proc"} {
		os.MkdirAll(d+p, 0o700)
	}
	return &host{d + "/t", d + "/tmp", d + "/sys", d + "/proc", 5 * time.Millisecond, time.Millisecond, 200 * time.Millisecond}
}

func (h *host) set(free, available, gpu int) {
	os.WriteFile(h.proc+"/meminfo.new", fmt.Appendf(nil, "MemFree: %d kB\nMemAvailable: %d kB\nCmaFree: 102400 kB\n", free*1024, available*1024), 0o600)
	os.Rename(h.proc+"/meminfo.new", h.proc+"/meminfo")
	os.WriteFile(h.sys+"/class/kgsl/kgsl/page_alloc", fmt.Append(nil, gpu<<20), 0o600)
}

func TestWatch(t *testing.T) {
	h := fake(t)
	h.set(4000, 4100, 100)
	os.WriteFile(h.tools+"/ram", []byte("auto\n"), 0o600)
	os.WriteFile(h.tools+"/guard", []byte("2560\n"), 0o600)
	os.WriteFile(h.tools+"/share.off", nil, 0o600)
	done := make(chan error)
	go func() { done <- h.watch() }()
	time.Sleep(20 * time.Millisecond)
	os.MkdirAll(h.sys+"/module/xnu/parameters", 0o700)
	os.WriteFile(h.sys+"/module/xnu/parameters/ram_mb", []byte("6656\n"), 0o600)
	for _, v := range [][3]int{{3000, 3500, 900}, {200, 1500, 2036}, {2500, 3000, 300}} {
		h.set(v[0], v[1], v[2])
		time.Sleep(40 * time.Millisecond)
	}
	if !strings.Contains(read(h.current()), "end=running") {
		t.Fatal("no snapshot for a crash")
	}
	other := *h
	if err := other.watch(); err != nil { // a second start is harmless
		t.Fatal(err)
	}
	os.RemoveAll(h.sys + "/module/xnu")
	if err := <-done; err != nil {
		t.Fatal(err)
	}
	// 1500 available, 100 of it free CMA.
	if l := read(h.log()); !strings.Contains(l, "policy=auto guest_mib=6656 keep_mib=2560 spare_mib=1400 max_gpu_mib=2036 end=normal") {
		t.Fatal(l)
	}
	if read(h.current()) != "" {
		t.Fatal("snapshot left")
	}
	// The next start never came, and the one before it died with nothing left.
	os.WriteFile(h.current(), []byte("2026-01-01T00:00 minutes=30 policy=auto guest_mib=7168 keep_mib=2048 spare_mib=300 end=running\n"), 0o600)
	if h.watch() == nil {
		t.Fatal("no error")
	}
	l := strings.Split(read(h.log()), "\n")
	if !strings.HasSuffix(l[1], "end=lost") || !strings.HasSuffix(l[2], "end=nostart") || !strings.Contains(l[2], "keep_mib=3284") {
		t.Fatal(l)
	}
	// 2048 - 300 + 1024 + 512 for the crash, and a little more after a start
	// with that never came.
	if read(h.tools+"/guard") != "3540" {
		t.Fatal(read(h.tools + "/guard"))
	}
	// Without auto nothing is written.
	os.Remove(h.tools + "/guard")
	os.WriteFile(h.tools+"/ram", []byte("default\n"), 0o600)
	h.adjust()
	if read(h.tools+"/guard") != "" || h.keep() != keepDefault {
		t.Fatal("fixed rule changed")
	}
}

func TestLearning(t *testing.T) {
	use := func(minutes, keep, spare int, end string) string {
		return fmt.Sprintf("x minutes=%d policy=auto guest_mib=6000 keep_mib=%d spare_mib=%d max_gpu_mib=0 end=%s", minutes, keep, spare, end)
	}
	for _, c := range []struct {
		name string
		log  []string
		want int64
	}{
		{"nothing known", nil, 3072},
		{"too short to tell", []string{use(5, 3072, 2900, "normal")}, 3072},
		{"plenty left, one step", []string{use(60, 3072, 2900, "normal")}, 2560},
		{"needs 2272", []string{use(60, 3072, 2400, "normal"), use(60, 2560, 1800, "normal"), use(60, 2560, 1312, "normal")}, 2272},
		{"limit", []string{use(60, 2100, 1900, "normal")}, 2048},
		{"the recorded 16 GB session", []string{use(20, 3072, 1600, "normal")}, 2560},
		{"more than the kit keeps", []string{use(60, 3072, 200, "normal")}, 3896},
		{"upper limit", []string{use(20, 4608, 0, "lost")}, 4608},
		{"a demanding use counts at once", []string{use(60, 2560, 1800, "normal"), use(60, 2048, 500, "normal")}, 2572},
		{"and is remembered", []string{use(60, 2048, 500, "normal"), use(60, 2572, 2300, "normal")}, 2572},
		{"but not for ever", append([]string{use(60, 2048, 500, "normal")}, strings.Split(strings.TrimSpace(strings.Repeat(use(60, 2572, 2300, "normal")+"\n", 8)), "\n")...), 2060},
		{"crash with little left", []string{use(3, 2048, 300, "lost")}, 3284},
		{"forced off with plenty left", []string{use(60, 2560, 1700, "lost")}, 2048},
		{"did not start", []string{use(60, 2560, 1700, "normal"), use(0, 2060, 0, "nostart")}, 2316},
		{"old failure to start", []string{use(0, 2048, 0, "nostart"), use(60, 2304, 1000, "normal")}, 2328},
	} {
		h := fake(t)
		os.WriteFile(h.log(), []byte(strings.Join(c.log, "\n")+"\n"), 0o600)
		if got := h.learn(); got != c.want {
			t.Errorf("%s: %d, want %d", c.name, got, c.want)
		}
	}
}

// Settles just above what the host really needs and stays there.
func TestConverges(t *testing.T) {
	h := fake(t)
	const needs = 1500 // beyond free CMA
	keep := int64(3072)
	for i := 0; i < 12; i++ {
		h.append(fmt.Sprintf("x minutes=60 policy=auto guest_mib=1 keep_mib=%d spare_mib=%d max_gpu_mib=0 end=normal\n", keep, keep-needs))
		keep = h.learn()
	}
	if keep != needs+margin {
		t.Fatal(keep)
	}
}

func TestReportHidesIdentifiers(t *testing.T) {
	l := scrub(`wlan0: ssid="My Home" bssid=02:00:00:aa:bb:cc PEN_MAC=7061ee61ffe9 dev_7C_61_66_11_22_33 id 8e47b47c-01d8-4bb0-881e-3419e9503f1a`)
	for _, s := range []string{"My Home", "aa:bb", "7061ee", "7C_61", "8e47b47c"} {
		if strings.Contains(l, s) {
			t.Error("leaks", s, l)
		}
	}
	if r := string(fake(t).report()); !strings.Contains(r, "== kernel") || !strings.Contains(r, "== sessions") {
		t.Error(r)
	}
}
