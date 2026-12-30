// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
)

// Derive a sibling of the selected release whose boot-probe.sh carries a new
// disk size or memory policy. Same chain as cpu-core/halt/kit/runtime.py:
// boot-probe.sh -> sha256.installed -> start.sh -> release name. The original
// release is never written. Selecting the result stays with yudi-select.sh.
const probe, table, starter = "boot-probe.sh", "sha256.installed", "start.sh"

// How much Linux keeps for itself. "default" is the kit's own rule. "auto"
// reads the figure that watch learned, within hard limits, at every start. The
// file only moves the reserve between those limits, all other checks remain.
const (
	// MiB beyond free CMA. Recorded sessions used about 2.2 GiB of it, and two
	// earlier ones ran out, so the reserve may also grow beyond the kit's.
	keepDefault, keepLeast, keepMost = 3072, 2048, 4608

	keepFile = "/data/adb/yudi-tools/guard"
	readKeep = `host_keep=3072; if [ -f ` + keepFile + ` ]; then read -r host_keep < ` + keepFile +
		` || :; case "$host_keep" in [1-9][0-9][0-9][0-9]) ;; *) host_keep=3072 ;; esac; fi; ` +
		`if [ "$host_keep" -lt 2048 ]; then host_keep=2048; fi; if [ "$host_keep" -gt 4608 ]; then host_keep=4608; fi; `
)

type policy struct{ cma, floor, cap string }

var policies = map[string]policy{
	"default": {
		`host_guard=$(( (rec_cma_kb + 1023) / 1024 + 3072 ))`,
		`if [ "$host_guard" -lt 4096 ]; then host_guard=4096; fi`,
		`if [ "$rec_goal" -gt 9216 ]; then rec_goal=9216; fi`,
	},
	"auto": {
		readKeep + `host_guard=$(( (rec_cma_kb + 1023) / 1024 + host_keep ))`,
		`if [ "$host_guard" -lt $((host_keep + 1024)) ]; then host_guard=$((host_keep + 1024)); fi`,
		`if [ "$rec_goal" -gt 12288 ]; then rec_goal=12288; fi`,
	},
}

var (
	// The common FKI preflight has another host_guard floor. Match the
	// REC floor only when it follows the recovery CMA calculation.
	reGuard = regexp.MustCompile(`(?m)^([ \t]*)(?:` + regexp.QuoteMeta(readKeep) + `)?host_guard=\$\(\( \(rec_cma_kb \+ 1023\) / 1024 \+ (?:\d+|host_keep) \)\)\n` +
		`([ \t]*)if \[ "\$host_guard" -lt (?:\d+|\$\(\(host_keep \+ 1024\)\)) \]; then host_guard=(?:\d+|\$\(\(host_keep \+ 1024\)\)); fi$`)
	reCap  = regexp.MustCompile(`(?m)^([ \t]*)if \[ "\$rec_goal" -gt \d+ \]; then rec_goal=\d+; fi$`)
	reDisk = regexp.MustCompile(`(test "\$\(stat -c '%h %i %s' "\$disk"\)" = "1 \d+ )(\d+)(")`)
	hash64 = regexp.MustCompile(`^[0-9a-f]{64}$`)
)

func sum(b []byte) string { h := sha256.Sum256(b); return hex.EncodeToString(h[:]) }

func once(src []byte, re *regexp.Regexp, with string) ([]byte, error) {
	if n := len(re.FindAllIndex(src, -1)); n != 1 {
		return nil, errors.New("启动脚本和预期不符，没有改动")
	}
	return re.ReplaceAll(src, []byte(with)), nil
}

func swap(src []byte, old, new string) ([]byte, error) {
	if bytes.Count(src, []byte(old)) != 1 {
		return nil, errors.New("运行包清单和预期不符，没有改动")
	}
	return bytes.Replace(src, []byte(old), []byte(new), 1), nil
}

func selected(base string) (dir, sha string, err error) {
	conf := read(filepath.Join(base, "active.conf"))
	m := fields(conf)
	sha = m["launcher_sha256"]
	if !hash64.MatchString(sha) || m["revision"] != "kit-"+sha[:16] {
		return "", "", errors.New("active.conf 无效")
	}
	dir = filepath.Join(base, "releases", m["revision"])
	b, err := os.ReadFile(filepath.Join(dir, starter))
	if err == nil && sum(b) != sha {
		err = errors.New("当前运行包校验不一致")
	}
	return dir, sha, err
}

func copyTree(from, to string, replace map[string][]byte) error {
	return filepath.WalkDir(from, func(p string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		rel, err := filepath.Rel(from, p)
		if err != nil || rel == "." {
			return err
		}
		i, err := d.Info()
		if err != nil {
			return err
		}
		dst := filepath.Join(to, rel)
		owner := i.Sys().(*syscall.Stat_t)
		switch {
		case d.IsDir():
			if err = os.Mkdir(dst, 0o700); err != nil {
				return err
			}
		case i.Mode().IsRegular():
			out, err := os.OpenFile(dst, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
			if err != nil {
				return err
			}
			defer out.Close()
			var src io.Reader = bytes.NewReader(replace[rel])
			if replace[rel] == nil {
				in, err := os.Open(p)
				if err != nil {
					return err
				}
				defer in.Close()
				src = in
			}
			if _, err = io.Copy(out, src); err != nil {
				return err
			}
			if err = out.Sync(); err != nil {
				return err
			}
		default:
			return errors.New("运行包里有非普通文件")
		}
		if err = os.Lchown(dst, int(owner.Uid), int(owner.Gid)); err != nil {
			return err
		}
		return os.Chmod(dst, i.Mode().Perm())
	})
}

func derive(base, memory string, size int64) (string, error) {
	dir, old, err := selected(base)
	if err != nil {
		return "", err
	}
	graphics, err := os.ReadFile(filepath.Join(dir, "GRAPHICS"))
	if err != nil || string(graphics) != "native\n" {
		return "", errors.New("only a native GPU release can be updated")
	}
	for _, retired := range []string{"bin/xm2v-hostcall", "bin/yudi-tu-server", "lib/libxnu_m2v.so"} {
		if _, err := os.Lstat(filepath.Join(dir, retired)); !os.IsNotExist(err) {
			return "", errors.New("unexpected legacy GPU component")
		}
	}
	src := map[string][]byte{}
	for _, n := range []string{probe, table, starter} {
		if src[n], err = os.ReadFile(filepath.Join(dir, n)); err != nil {
			return "", err
		}
	}
	p := src[probe]
	if memory != "" {
		v, ok := policies[memory]
		if !ok {
			return "", errors.New("内存设置只能是 auto 或 default")
		}
		// Shell dollar signs are literal. The groups keep the source indentation.
		literal := strings.NewReplacer("$", "$$").Replace
		for _, edit := range []struct {
			re   *regexp.Regexp
			with string
		}{
			{reGuard, "${1}" + literal(v.cma) + "\n${2}" + literal(v.floor)},
			{reCap, "${1}" + literal(v.cap)},
		} {
			if p, err = once(p, edit.re, edit.with); err != nil {
				return "", err
			}
		}
	}
	if size != 0 {
		if p, err = once(p, reDisk, fmt.Sprintf("${1}%d${3}", size)); err != nil {
			return "", err
		}
	}
	if bytes.Equal(p, src[probe]) {
		return old, nil
	}
	t, err := swap(src[table], sum(src[probe])+"  "+probe+"\n", sum(p)+"  "+probe+"\n")
	if err != nil {
		return "", err
	}
	s, err := swap(src[starter], sum(src[table]), sum(t))
	if err != nil {
		return "", err
	}
	sha := sum(s)
	name := filepath.Join(base, "releases", "kit-"+sha[:16])
	if b, err := os.ReadFile(filepath.Join(name, starter)); err == nil && sum(b) == sha {
		return sha, nil // An earlier run already produced this exact release.
	}
	tmp, err := os.MkdirTemp(filepath.Join(base, "releases"), ".derive-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(tmp)
	if err = copyTree(dir, tmp, map[string][]byte{probe: p, table: t, starter: s}); err != nil {
		return "", err
	}
	// Trust nothing that was copied: check every file against the new list.
	for _, l := range strings.Split(strings.TrimSpace(string(t)), "\n") {
		want, file, ok := strings.Cut(l, "  ")
		b, err := os.ReadFile(filepath.Join(tmp, file))
		if !ok || err != nil || sum(b) != want {
			return "", errors.New("复制后的运行包校验失败：" + file)
		}
	}
	return sha, os.Rename(tmp, name)
}

func rekitMain(args []string) error {
	f := flag.NewFlagSet("rekit", flag.ContinueOnError)
	base := f.String("base", "/data/adb/yudi-macos", "")
	memory := f.String("memory", "", "")
	disk := f.String("disk", "", "")
	if err := f.Parse(args); err != nil {
		return err
	}
	var size int64
	if *disk != "" {
		st, err := os.Stat(*disk)
		if err != nil {
			return err
		}
		size = st.Size()
	}
	sha, err := derive(*base, *memory, size)
	if err == nil {
		fmt.Println(sha)
	}
	return err
}
