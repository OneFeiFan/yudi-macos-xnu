// SPDX-License-Identifier: MIT
package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

// The macOS side with stand-ins for its commands: which step gets the blame,
// and that nothing private reaches the file.
func TestLocationCheck(t *testing.T) {
	const good = `2026 locationd wloc request to gs-loc.apple.com bssid 0c:91:92:aa:bb:cc ssid="My Home" 1.352083, 103.819836
2026 locationd wifi location 37.33182 -122.03118 ok`
	for _, c := range []struct{ name, scan, reach, on, log, want string }{
		{"works", "found 23 9 2.4G+5G", "0", "true", good, "各步都正常"},
		{"no driver", "none", "0", "true", good, "Wi-Fi 驱动没有加载"},
		{"alone", "found 1 1 2.4G", "0", "true", good, "周围 Wi-Fi 较多"},
		{"offline", "found 23 9 5G", "1", "true", good, "先确认能打开网页"},
		{"switched off", "found 23 9 5G", "0", "false", "", "隐私与安全性"},
		{"not asked", "found 23 9 5G", "0", "true", "", "点了定位箭头"},
		{"refused", "found 23 9 5G", "0", "true", good + "\nlocationd wloc query failed http 403", "发给开发者"},
	} {
		d := t.TempDir()
		stub := func(name, body string) { os.WriteFile(filepath.Join(d, name), []byte("#!/bin/sh\n"+body+"\n"), 0o755) }
		stub("uname", "echo Darwin")
		stub("sw_vers", "echo 27.2")
		stub("open", ":")
		stub("nc", "exit "+c.reach)
		stub("osascript", `case "$*" in *CoreLocation*) echo `+c.on+` ;; *) cat >/dev/null; echo "`+c.scan+`" ;; esac`)
		os.WriteFile(filepath.Join(d, "lines"), []byte(c.log+"\n"), 0o600)
		stub("log", "cat "+filepath.Join(d, "lines"))
		cmd := exec.Command("sh")
		cmd.Stdin = strings.NewReader(macLocation) // as curl | sh
		cmd.Env = []string{"PATH=" + d + ":/usr/bin:/bin", "HOME=" + d, "YUDI_LOCATION_OUT=" + d + "/out", "LC_ALL=C.UTF-8"}
		b, err := cmd.CombinedOutput()
		if err != nil {
			t.Fatal(c.name, err, string(b))
		}
		text := read(d + "/out")
		if i := strings.LastIndex(text, "结论："); i < 0 || !strings.Contains(text[i:], c.want) {
			t.Error(c.name, text)
		}
		for _, s := range []string{"0c:91", "My Home", "103.8", "37.33", "122.03"} {
			if strings.Contains(text, s) {
				t.Error(c.name, "leaks", s, text)
			}
		}
	}
}

func TestSwapSetup(t *testing.T) {
	run := func(d, prefix string, freeGB int, args ...string) (string, bool) {
		stub := func(name, body string) { os.WriteFile(filepath.Join(d, name), []byte("#!/bin/sh\n"+body+"\n"), 0o755) }
		stub("uname", "echo Darwin")
		stub("chown", ":")
		stub("id", "echo 0")
		stub("df", fmt.Sprintf("echo head; echo disk 1 1 %d", freeGB<<20))
		// The kernel side: one writable string.
		stub("sysctl", `f=`+d+`/prefix
[ "$1" = -n ] || { [ "`+prefix+`" = refuse ] || echo "${1#*=}" > "$f"; exit 0; }
case "$2" in hw.memsize) echo 8589934592 ;; vm.swapusage) echo "total = 0.00M" ;; *) cat "$f" ;; esac`)
		cmd := exec.Command("sh", append([]string{"-s", "--"}, args...)...)
		cmd.Stdin = strings.NewReader(macSwap)
		cmd.Env = []string{"PATH=" + d + ":/usr/bin:/bin", "YUDI_DATA=" + d + "/data", "LC_ALL=C.UTF-8"}
		b, err := cmd.CombinedOutput()
		return string(b), err == nil
	}
	fresh := func() (string, string) {
		d := t.TempDir()
		os.MkdirAll(d+"/data/private/etc", 0o755)
		os.MkdirAll(d+"/data/private/var", 0o755)
		os.WriteFile(d+"/prefix", []byte("/System/Volumes/VM/swapfile\n"), 0o600)
		conf := d + "/data/private/etc/sysctl.conf"
		os.WriteFile(conf, []byte("kern.memorystatus_highwater_enabled=0\n"), 0o644)
		return d, conf
	}
	d, conf := fresh()
	want := "kern.memorystatus_highwater_enabled=0\nvm.swapfileprefix=" + d + "/data/private/var/vm/swapfile"
	for range 2 { // twice is the same as once
		if out, ok := run(d, "", 30); !ok || read(conf) != want || !strings.Contains(out, "完成") {
			t.Fatal(out, read(conf))
		}
	}
	if read(d+"/prefix") != d+"/data/private/var/vm/swapfile" {
		t.Fatal("not applied now")
	}
	if out, ok := run(d, "", 30, "status"); !ok || !strings.Contains(out, "8192 MB") {
		t.Fatal(out)
	}
	if out, ok := run(d, "", 30, "undo"); !ok || read(conf) != "kern.memorystatus_highwater_enabled=0" {
		t.Fatal(out, read(conf))
	}
	for _, c := range []struct {
		mode string
		free int
	}{{"", 5}, {"refuse", 30}} {
		d, conf := fresh()
		if out, ok := run(d, c.mode, c.free); ok || read(conf) != "kern.memorystatus_highwater_enabled=0" {
			t.Fatal(c, out)
		}
		if left, _ := filepath.Glob(conf + ".*"); len(left) != 0 {
			t.Fatal(left)
		}
	}
	d, conf = fresh()
	os.Remove(conf)
	if out, ok := run(d, "", 30); !ok || !strings.HasPrefix(read(conf), "vm.swapfileprefix=") {
		t.Fatal(out)
	}
}
