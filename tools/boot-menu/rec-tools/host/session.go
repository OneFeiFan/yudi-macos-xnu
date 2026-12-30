// SPDX-License-Identifier: MIT
package main

import (
	"bufio"
	"bytes"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

type host struct {
	tools, tmp, sys, proc string
	step, save, patience  time.Duration
}

func newHost(tools string) *host {
	return &host{tools, "/tmp/yudi-tools", "/sys", "/proc", 2 * time.Second, 30 * time.Second, 15 * time.Minute}
}

// One use of macOS, in MiB.
type session struct {
	start      time.Time
	policy     string
	guest, gpu int64
	keep       int64 // what Linux was to keep beyond free CMA
	spare      int64 // the least it had left of that
}

const (
	margin  = 1024 // Linux shall never have less than this
	slowly  = 512  // the reserve shrinks by at most this from one use to the next
	enough  = 15   // minutes that make a use count
	history = 8    // uses that are remembered
)

func (h *host) meminfo() map[string]int64 {
	m := map[string]int64{}
	for _, l := range strings.Split(read(h.proc+"/meminfo"), "\n") {
		if k, v, ok := strings.Cut(l, ":"); ok {
			m[k] = atoi(strings.TrimSuffix(strings.TrimSpace(v), " kB"))
		}
	}
	return m
}

func (h *host) running() bool {
	st, err := os.Stat(h.sys + "/module/xnu")
	return err == nil && st.IsDir()
}

func (h *host) line(s session, end string) string {
	return fmt.Sprintf("%s minutes=%d policy=%s guest_mib=%d keep_mib=%d spare_mib=%d max_gpu_mib=%d end=%s\n",
		s.start.Format("2006-01-02T15:04"), int(time.Since(s.start).Minutes()), s.policy, s.guest, s.keep, s.spare, s.gpu, end)
}

func (h *host) policy() string {
	if p := read(filepath.Join(h.tools, "ram")); p != "" {
		return p
	}
	return "default"
}

func (h *host) keep() int64 {
	if k := atoi(read(filepath.Join(h.tools, "guard"))); h.policy() == "auto" && k >= keepLeast && k <= keepMost {
		return k
	}
	return keepDefault
}

// The reserve for the next start. Taking d less leaves Linux d less at its
// worst moment, so every use tells what it would have needed. The most
// demanding of the last ones counts. A use that ended badly with little left,
// or that never started, asks for more at once.
func (h *host) learn() int64 {
	var uses []map[string]string
	for _, l := range strings.Split(read(h.log()), "\n") {
		if m := fields(strings.ReplaceAll(l, " ", "\n")); m["keep_mib"] != "" && (atoi(m["minutes"]) >= enough || m["end"] != "normal") {
			uses = append(uses, m)
		}
	}
	if len(uses) == 0 {
		return keepDefault
	}
	uses = uses[max(0, len(uses)-history):]
	last := uses[len(uses)-1]
	want := int64(0)
	for i, m := range uses {
		keep, spare := atoi(m["keep_mib"]), atoi(m["spare_mib"])
		need := keep - spare + margin
		switch {
		case m["end"] == "nostart":
			need = 0
			if i == len(uses)-1 { // an old failure has been dealt with
				need = keep + 256
			}
		case m["end"] == "lost" && spare < margin:
			need += 512
		}
		want = max(want, need)
	}
	want = max(want, atoi(last["keep_mib"])-slowly)
	return min(max(want, keepLeast), keepMost)
}

func (h *host) adjust() {
	if h.policy() == "auto" {
		writeFile(filepath.Join(h.tools, "guard"), fmt.Appendf(nil, "%d\n", h.learn()), 0o600)
	}
}

func (h *host) log() string     { return filepath.Join(h.tools, "sessions.log") }
func (h *host) current() string { return filepath.Join(h.tools, "session.now") }

func (h *host) append(line string) error {
	f, err := os.OpenFile(h.log(), os.O_CREATE|os.O_APPEND|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	defer f.Close()
	_, err = f.WriteString(line)
	return err
}

// A session that ended with a crash or a forced reboot only left its last
// snapshot. It counts, and it counts against the memory policy.
func (h *host) recover() {
	if l := read(h.current()); l != "" {
		h.append(strings.Replace(l, "end=running", "end=lost", 1) + "\n")
		h.adjust()
	}
	os.Remove(h.current())
}

func (h *host) watch() error {
	lock, err := os.OpenFile(filepath.Join(h.tmp, "watch.lock"), os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return err
	}
	defer lock.Close() // also keeps the lock from being collected
	if syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		return nil
	}
	h.recover()
	if _, err := os.Stat(filepath.Join(h.tools, "share.off")); err != nil {
		stop, err := h.share(shareFolder, shareRun, 1023, 2<<30)
		if err != nil {
			fmt.Println("共享文件夹不可用：", err)
		} else {
			defer stop()
		}
	}
	s := session{start: time.Now(), policy: h.policy(), keep: h.keep(), spare: 1 << 40}
	for end := time.Now().Add(h.patience); !h.running(); time.Sleep(h.step) {
		if time.Now().After(end) {
			s.start, s.spare = time.Now(), 0
			h.append(h.line(s, "nostart"))
			h.adjust()
			return errors.New("macOS 没有启动")
		}
	}
	s.start = time.Now()
	saved := time.Time{}
	for h.running() {
		m := h.meminfo()
		s.guest = max(s.guest, atoi(read(h.sys+"/module/xnu/parameters/ram_mb")))
		// Free CMA is of no use for most of what the host needs.
		s.spare = min(s.spare, max(m["MemAvailable"]-m["CmaFree"], 0)/1024)
		s.gpu = max(s.gpu, atoi(read(h.sys+"/class/kgsl/kgsl/page_alloc"))/(1<<20))
		if time.Since(saved) >= h.save {
			writeFile(h.current(), []byte(h.line(s, "running")), 0o600)
			saved = time.Now()
		}
		time.Sleep(h.step)
	}
	os.Remove(h.current())
	err = h.append(h.line(s, "normal"))
	h.adjust()
	return err
}

func (h *host) advice() string {
	if h.policy() != "auto" {
		return "内存：固定预留，没有开启自动。开启：yudi.sh ram auto"
	}
	text := fmt.Sprintf("内存：自动，下次给平板留 %d MB，其余给 macOS", h.keep())
	all := strings.Split(read(h.log()), "\n")
	for i := len(all) - 1; i >= 0; i-- {
		if m := fields(strings.ReplaceAll(all[i], " ", "\n")); atoi(m["guest_mib"]) > 0 && m["spare_mib"] != "" {
			return text + fmt.Sprintf("。上次给了 %.1f GB，平板最少剩 %s MB", float64(atoi(m["guest_mib"]))/1024, m["spare_mib"])
		}
	}
	return text + "。使用 15 分钟以上后开始调整"
}

var (
	interesting = regexp.MustCompile(`(?i)XNU panic|initproc|panic caller|stop_run|stage hook|guest halted|Event: shutdown|unmount\(|exit reason|oom|out of memory|kgsl.*(fault|hang|error)|YUDI_FKI|YudiWifi|yudi: |XnuDisplay: \d+ swaps|at most \d+ frames|Call trace|BUG:|Unable to handle|nanodev|update_pen_status|WCL_JOIN|WCL_ASSOC|Bluetooth:|bt_power|YUDI_`)
	private     = regexp.MustCompile(`(?i)[0-9a-f]{2}([:_-][0-9a-f]{2}){5}|PEN_MAC=\w+|\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b`)
	quoted      = regexp.MustCompile(`(?i)(ssid[= ]+)("[^"]*"|'[^']*'|\S+)`)
	memory      = regexp.MustCompile(`^(Mem|Cached|Active|Inactive|AnonPages|Mapped|Shmem|Slab|SRecl|SUnrecl|KernelStack|PageTables|Cma)`)
)

// Addresses, network names and identifiers never leave the tablet.
func scrub(s string) string {
	return quoted.ReplaceAllString(private.ReplaceAllString(s, "<hidden>"), "$1<hidden>")
}

func (h *host) report() []byte {
	var b bytes.Buffer
	section := func(name string) { fmt.Fprintf(&b, "\n== %s\n", name) }
	glob := func(p string) []string { m, _ := filepath.Glob(p); return m }
	tail := func(path string, n int) {
		l := strings.Split(scrub(read(path)), "\n")
		fmt.Fprintln(&b, strings.Join(l[max(0, len(l)-n):], "\n"))
	}
	fmt.Fprintf(&b, "yudi report %s\n", time.Now().Format(time.RFC3339))
	section("launcher")
	fmt.Fprintln(&b, read("/data/adb/yudi-macos/active.conf"))
	tail("/data/adb/yudi-macos/.recovery-result", 20)
	section("memory")
	for _, l := range strings.Split(read(h.proc+"/meminfo"), "\n") {
		if memory.MatchString(l) {
			fmt.Fprintln(&b, l)
		}
	}
	fmt.Fprintln(&b, h.advice())
	section("sessions")
	tail(h.log(), 20)
	tail(h.current(), 1)
	section("cpu")
	cpu := h.sys + "/devices/system/cpu/"
	for _, p := range glob(cpu + "cpufreq/policy*") {
		fmt.Fprintf(&b, "%s governor=%s min=%s max=%s cur=%s\n", filepath.Base(p), read(p+"/scaling_governor"),
			read(p+"/scaling_min_freq"), read(p+"/scaling_max_freq"), read(p+"/scaling_cur_freq"))
	}
	for _, c := range glob(cpu + "cpu*/core_ctl") {
		fmt.Fprintf(&b, "%s enable=%s min=%s\n", strings.TrimPrefix(c, cpu), read(c+"/enable"), read(c+"/min_cpus"))
	}
	for _, d := range glob(cpu + "bus_dcvs/*") {
		fmt.Fprintf(&b, "%s cur=%s boost=%s\n", filepath.Base(d), read(d+"/cur_freq"), read(d+"/boost_freq"))
	}
	tail(filepath.Join(h.tmp, "perf.log"), 12)
	section("gpu")
	gpu := h.sys + "/class/kgsl/"
	for _, f := range []string{"freq_table_mhz", "clock_mhz", "min_pwrlevel", "max_pwrlevel", "thermal_pwrlevel",
		"num_pwrlevels", "idle_timer", "gpubusy", "temp", "devfreq/governor"} {
		fmt.Fprintf(&b, "%s=%s\n", f, read(gpu+"kgsl-3d0/"+f))
	}
	fmt.Fprintf(&b, "page_alloc=%s page_alloc_max=%s\n", read(gpu+"kgsl/page_alloc"), read(gpu+"kgsl/page_alloc_max"))
	section("input")
	for _, l := range strings.Split(read(h.proc+"/bus/input/devices"), "\n") {
		if strings.HasPrefix(l, "I: ") || strings.HasPrefix(l, "N: ") || strings.HasPrefix(l, "B: PROP") {
			fmt.Fprintln(&b, l)
		}
	}
	section("bluetooth")
	tail("/tmp/yudi-bt/radio.log", 15)
	tail("/tmp/yudi-bt/bluetoothd.log", 15)
	section("share")
	tail(filepath.Join(h.tmp, "watch.log"), 10)
	section("wifi")
	tail("/tmp/yudi-wifi/dhcp.log", 10)
	section("kernel")
	out, _ := exec.Command("dmesg").Output()
	var keep []string
	s := bufio.NewScanner(bytes.NewReader(out))
	s.Buffer(nil, 1<<20)
	for s.Scan() {
		if l := s.Text(); interesting.MatchString(l) && !strings.Contains(l, "avc:") {
			if len(l) > 300 {
				l = strings.ToValidUTF8(l[:300], "")
			}
			keep = append(keep, scrub(l))
		}
	}
	fmt.Fprintln(&b, strings.Join(keep[max(0, len(keep)-1200):], "\n"))
	return b.Bytes()
}
