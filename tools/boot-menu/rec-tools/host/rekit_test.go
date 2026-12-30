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

func release(t *testing.T) string {
	t.Helper()
	guard, err := os.ReadFile("testdata/memory-guard.sh")
	if err != nil {
		t.Fatal(err)
	}
	src, err := os.ReadFile("../../../device-launch/boot-probe.sh")
	if err != nil {
		t.Fatal(err)
	}
	identity := ""
	for _, l := range strings.Split(string(src), "\n") {
		if strings.Contains(l, "@DISK_ID@") {
			identity = strings.Replace(l, "@DISK_ID@", "4242 50000000000", 1)
		}
	}
	if identity == "" {
		t.Fatal("identity line moved")
	}
	commonBudget, err := os.ReadFile("../../../device-launch/fki-budget.sh")
	if err != nil {
		t.Fatal(err)
	}
	base := t.TempDir()
	dir := filepath.Join(base, "releases/new")
	os.MkdirAll(filepath.Join(dir, "firmware"), 0o700)
	files := map[string]string{
		"GRAPHICS":        "native\n",
		"boot-probe.sh":   "#!/system/bin/sh\nset -eu\nfail() { echo \"$*\" >&2; exit 1; }\n" + identity + "\n" + string(commonBudget) + string(guard),
		"firmware/kc.bin": strings.Repeat("kc", 5000), "WORK-DISK": "/data/x\n",
	}
	list := ""
	for _, n := range []string{"GRAPHICS", "WORK-DISK", "boot-probe.sh", "firmware/kc.bin"} {
		os.WriteFile(filepath.Join(dir, n), []byte(files[n]), 0o600)
		list += sum([]byte(files[n])) + "  " + n + "\n"
	}
	os.WriteFile(filepath.Join(dir, table), []byte(list), 0o600)
	start := "#!/system/bin/sh\nset -eu\ncd \"$(dirname \"$0\")\"\ntest \"$(sha256sum sha256.installed | cut -d ' ' -f1)\" = " + sum([]byte(list)) + "\nsha256sum -c sha256.installed >/dev/null\necho VERIFIED\n"
	os.WriteFile(filepath.Join(dir, starter), []byte(start), 0o700)
	sha := sum([]byte(start))
	os.Rename(dir, filepath.Join(base, "releases/kit-"+sha[:16]))
	os.WriteFile(filepath.Join(base, "active.conf"), []byte("revision=kit-"+sha[:16]+"\nlauncher_sha256="+sha+"\n"), 0o600)
	return base
}

// keep: content of the learned reserve, "" for no such file.
func budget(t *testing.T, dir string, free, cma int, keep string) string {
	t.Helper()
	b, _ := os.ReadFile(filepath.Join(dir, probe))
	s := string(b)
	s = s[strings.Index(s, `if [ "$1" = desktop ]`):]
	mem := filepath.Join(t.TempDir(), "meminfo")
	os.WriteFile(mem, []byte("MemTotal: 15881200 kB\nCmaFree: "+itoa(cma)+" kB\n"), 0o600)
	s = strings.ReplaceAll(s, "/proc/meminfo", mem)
	learned := filepath.Join(filepath.Dir(mem), "guard")
	if keep != "" {
		os.WriteFile(learned, []byte(keep), 0o600)
	}
	s = strings.ReplaceAll(s, keepFile, learned)
	out, err := exec.Command("sh", "-euc", "fail(){ echo FAIL $*; exit 3; }\nfree_kb="+itoa(free)+"\nram_min=3072\n"+s+"\necho ram=$ram", "x", "desktop").CombinedOutput()
	if err != nil && !strings.Contains(string(out), "FAIL") {
		t.Fatal(err, string(out))
	}
	for _, l := range strings.Fields(string(out)) {
		if v, ok := strings.CutPrefix(l, "target_mb="); ok {
			return v
		}
	}
	return string(out)
}

func itoa(n int) string { return fmt.Sprint(n) }

func TestDerive(t *testing.T) {
	base := release(t)
	dir, old, err := selected(base)
	if err != nil {
		t.Fatal(err)
	}
	snapshot, _ := os.ReadFile(filepath.Join(dir, probe))
	// The recorded 28 December session, before any change.
	if got := budget(t, dir, 10630604, 60480, ""); got != "5888" {
		t.Fatal("baseline budget", got)
	}
	auto, err := derive(base, "auto", 0)
	if err != nil || auto == old {
		t.Fatal(err)
	}
	common, _, found := strings.Cut(string(snapshot), `if [ "$1" = desktop ]; then`)
	updated, err := os.ReadFile(filepath.Join(base, "releases/kit-"+auto[:16], probe))
	if err != nil || !found || !strings.HasPrefix(string(updated), common) {
		t.Fatal("common FKI budget changed", err)
	}
	if same, err := derive(base, "default", 0); err != nil || same != old {
		t.Fatal("default is not the kit's own rule", err)
	}
	for _, c := range []struct {
		keep      string
		free, cma int
		want      string
	}{
		{"", 10630604, 60480, "5888"}, {"3072\n", 10630604, 60480, "5888"}, // nothing learned: as before
		{"2560\n", 10630604, 60480, "6400"}, {"2048\n", 10630604, 60480, "6912"}, {"4096\n", 10630604, 60480, "4864"},
		{"2048\n", 13093656, 677152, "9216"}, {"3072\n", 13093656, 677152, "8192"}, {"4608\n", 13093656, 677152, "6656"},
		// 12 GB with the same use by everything else.
		{"3072\n", 8899352, 677152, "4096"}, {"2048\n", 8899352, 677152, "5120"},
		{"2048\n", 17000000, 60480, "12288"},
		// Damaged or silly content cannot starve Linux.
		{"1000\n", 10630604, 60480, "6912"}, {"9999\n", 10630604, 60480, "4352"}, {"0\n", 10630604, 60480, "5888"}, {"x; reboot\n", 10630604, 60480, "5888"},
		{"99999\n", 10630604, 60480, "5888"}, {"-1536", 10630604, 60480, "5888"}, {" ", 10630604, 60480, "5888"},
	} {
		if got := budget(t, filepath.Join(base, "releases/kit-"+auto[:16]), c.free, c.cma, c.keep); got != c.want {
			t.Errorf("%q: %s, want %s", c.keep, got, c.want)
		}
	}
	// From auto, and from the fixed levels of the earlier tools, back again.
	swapped := func(sha string) {
		os.WriteFile(filepath.Join(base, "active.conf"), []byte("revision=kit-"+sha[:16]+"\nlauncher_sha256="+sha+"\n"), 0o600)
	}
	swapped(auto)
	if back, err := derive(base, "default", 0); err != nil || back != old {
		t.Fatal("no way back", err)
	}
	if again, err := derive(base, "auto", 0); err != nil || again != auto {
		t.Fatal("auto on auto", err)
	}
	swapped(old)
	policies["earlier"] = policy{`host_guard=$(( (rec_cma_kb + 1023) / 1024 + 2560 ))`, `if [ "$host_guard" -lt 3328 ]; then host_guard=3328; fi`, `if [ "$rec_goal" -gt 11264 ]; then rec_goal=11264; fi`}
	earlier, err := derive(base, "earlier", 0)
	delete(policies, "earlier")
	if err != nil {
		t.Fatal(err)
	}
	swapped(earlier)
	if now, err := derive(base, "auto", 0); err != nil || now != auto {
		t.Fatal("from an earlier level", err)
	}
	swapped(old)
	sha, err := derive(base, "auto", 118719476736)
	if err != nil {
		t.Fatal(err)
	}
	again, err := derive(base, "auto", 118719476736)
	if err != nil || again != sha {
		t.Fatal("not repeatable", err)
	}
	next := filepath.Join(base, "releases/kit-"+sha[:16])
	out, err := exec.Command("sh", filepath.Join(next, starter)).CombinedOutput()
	if err != nil || strings.TrimSpace(string(out)) != "VERIFIED" {
		t.Fatal(err, string(out))
	}
	b, _ := os.ReadFile(filepath.Join(next, probe))
	if !strings.Contains(string(b), `= "1 4242 118719476736" ||`) {
		t.Fatal("disk identity")
	}
	if now, _ := os.ReadFile(filepath.Join(dir, probe)); string(now) != string(snapshot) {
		t.Fatal("original release changed")
	}
	left, _ := filepath.Glob(filepath.Join(base, "releases/.derive-*"))
	if len(left) != 0 {
		t.Fatal(left)
	}
}

func TestDeriveRefusesUnknownScripts(t *testing.T) {
	for _, edit := range [][2]string{{"rec_goal=9216; fi", "rec_goal=9216; fi #"}, {"-lt 4096", "-le 4096"}, {"%h %i %s", "%h %i"}} {
		base := release(t)
		dir, _, _ := selected(base)
		b, _ := os.ReadFile(filepath.Join(dir, probe))
		os.WriteFile(filepath.Join(dir, probe), []byte(strings.Replace(string(b), edit[0], edit[1], 1)), 0o600)
		if _, err := derive(base, "auto", 118719476736); err == nil {
			t.Fatal("accepted", edit)
		}
		all, _ := os.ReadDir(filepath.Join(base, "releases"))
		if len(all) != 1 {
			t.Fatal("left a partial release")
		}
	}
}

func TestDeriveRefusesLegacyGraphics(t *testing.T) {
	base := release(t)
	dir, _, err := selected(base)
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(dir, "GRAPHICS")
	for _, mode := range []string{"b13\n", "", "native\n"} {
		if err := os.WriteFile(path, []byte(mode), 0600); err != nil {
			t.Fatal(err)
		}
		if mode == "native\n" {
			if err := os.Mkdir(filepath.Join(dir, "bin"), 0700); err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(filepath.Join(dir, "bin/xm2v-hostcall"), nil, 0700); err != nil {
				t.Fatal(err)
			}
		}
		if _, err := derive(base, "auto", 0); err == nil {
			t.Fatal("accepted stale graphics", mode)
		}
	}
}
