// SPDX-License-Identifier: MIT
// A Bluetooth controller at /dev/xnu-bt for the bench: answers commands with
// success, sends every ACL packet back, and is taken away and started again once.
package main

import (
	"encoding/binary"
	"fmt"
	"os"
	"syscall"
	"unsafe"
)

const ready = 1<<30 | 6<<16 | 'Y'<<8 | 0x42

func session(n int) (packets, commands int) {
	f, err := os.OpenFile("/dev/xnu-bt", os.O_RDWR|syscall.O_NONBLOCK, 0)
	if err != nil {
		fmt.Println("BENCH: FAIL", err)
		os.Exit(1)
	}
	defer f.Close()
	address := [6]byte{0x7c, 0x2a, 0xdb, 1, 2, 3}
	if _, _, e := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), ready, uintptr(unsafe.Pointer(&address))); e != 0 {
		fmt.Println("BENCH: FAIL ready", e)
	}
	syscall.SetNonblock(int(f.Fd()), true)
	fmt.Println("BENCH-HOST chip session", n)
	var b []byte
	buf := make([]byte, 8192)
	for {
		k, err := f.Read(buf)
		if err != nil || k == 0 {
			fmt.Println("BENCH-HOST chip ends", packets, commands, err)
			return
		}
		b = append(b, buf[:k]...)
		for len(b) > 0 {
			var size int
			switch {
			case b[0] == 1 && len(b) >= 4:
				size = 4 + int(b[3])
			case b[0] == 2 && len(b) >= 5:
				size = 5 + int(binary.LittleEndian.Uint16(b[3:]))
			case b[0] != 1 && b[0] != 2:
				fmt.Printf("BENCH: FAIL no packet % x\n", b[:min(len(b), 16)])
				return
			}
			if size == 0 || len(b) < size {
				break
			}
			p := b[:size]
			if b[0] == 2 && binary.LittleEndian.Uint16(p[1:])&0xfff == 0xfff {
				fmt.Println("BENCH-HOST the chip goes", packets, commands)
				return
			}
			if b[0] == 2 {
				packets++
				f.Write(p)
			} else {
				commands++
				op := binary.LittleEndian.Uint16(p[1:])
				fmt.Printf("BENCH-HOST command %04x\n", op)
				answer := []byte{0}
				switch op {
				case 0x1009: // address, least significant first
					answer = []byte{0, 3, 2, 1, 0xdb, 0x2a, 0x7c}
				case 0x1001:
					answer = []byte{0, 12, 1, 0, 12, 0x1d, 0, 1, 0}
				}
				f.Write(append([]byte{4, 0x0e, byte(3 + len(answer)), 1, p[1], p[2]}, answer...))
			}
			b = b[size:]
		}
	}
}

func main() {
	session(1)
	session(2)
}
