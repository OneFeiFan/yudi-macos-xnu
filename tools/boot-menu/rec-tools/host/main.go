// SPDX-License-Identifier: MIT
// Host-side helper for standalone macOS on yudi: image size, memory policy,
// a record of each session's lowest memory, and one diagnostic text file.
package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

func read(path string) string {
	b, err := os.ReadFile(path)
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

func atoi(s string) int64 {
	n, _ := strconv.ParseInt(strings.TrimSpace(s), 10, 64)
	return n
}

func fields(s string) map[string]string {
	m := map[string]string{}
	for _, l := range strings.Split(s, "\n") {
		if k, v, ok := strings.Cut(l, "="); ok {
			m[k] = v
		}
	}
	return m
}

// Replace a small file atomically.
func writeFile(path string, data []byte, mode os.FileMode) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".yudi-*")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if err = f.Chmod(mode); err == nil {
		if _, err = f.Write(data); err == nil {
			err = f.Sync()
		}
	}
	if e := f.Close(); err == nil {
		err = e
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

func main() {
	err := errors.New("用法：yudi-host disk ... | rekit ... | watch 目录 | settle 目录 | advice 目录 | report 目录")
	if len(os.Args) > 2 {
		switch os.Args[1] {
		case "disk":
			err = diskMain(os.Args[2:])
		case "rekit":
			err = rekitMain(os.Args[2:])
		case "watch":
			err = newHost(os.Args[2]).watch()
		case "settle":
			h := newHost(os.Args[2])
			h.recover()
			h.adjust()
			err = nil
		case "advice":
			fmt.Println(newHost(os.Args[2]).advice())
			err = nil
		case "report":
			_, err = os.Stdout.Write(newHost(os.Args[2]).report())
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "失败：", err)
		os.Exit(1)
	}
}
