// SPDX-License-Identifier: MIT
package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"slices"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

// The controller sleeps on the wire, also with that switched off in its
// parameters. It then hears nothing but 0xfd, and calls the tablet with 0xfd
// every 10 ms until 0xfc answers. The plain H4 of the kernel knows neither: each
// call was "Frame reassembly failed (-84)" and each command timed out, 0x0c56
// first. drivers/bluetooth/hci_qca.c has the same exchange, together with the
// firmware of another chip. So the kernel gets a pty, and this keeps the
// controller awake behind it.
const (
	sleepInd, wakeInd, wakeAck = 0xfe, 0xfd, 0xfc
	quiet                      = 150 * time.Millisecond // the controller waits 200 for more
	again                      = 100 * time.Millisecond
)

type link struct {
	u           *uart
	host, slave *os.File
	write       sync.Mutex
	ack         chan struct{}
	done        chan error
	sent        time.Time
	tap         *penTap

	stats                        sync.Mutex
	wakes, calls, silent, broken int
	first                        []byte // what came where a packet should start
}

// frame is the length of the H4 packet that b starts with. 0: more is needed,
// -1: no packet starts like this.
func frame(b []byte) int {
	n := 0
	head := map[byte]int{1: 4, 2: 5, 3: 4, 4: 3, 5: 5}[b[0]]
	switch {
	case head == 0:
		return -1
	case len(b) < head:
		return 0
	case b[0] == 4:
		n = int(b[2])
	case b[0] == 2:
		n = int(binary.LittleEndian.Uint16(b[3:]))
	case b[0] == 5:
		n = int(binary.LittleEndian.Uint16(b[3:]) & 0x3fff)
	default:
		n = int(b[3])
	}
	if len(b) < head+n {
		return 0
	}
	return head + n
}

func (l *link) raw(b []byte) error {
	l.write.Lock()
	defer l.write.Unlock()
	_, err := l.u.f.Write(b)
	return err
}

func (l *link) count(f func()) {
	l.stats.Lock()
	f()
	l.stats.Unlock()
}

func (l *link) String() string {
	l.stats.Lock()
	defer l.stats.Unlock()
	return fmt.Sprintf("YUDI_BT_LINK wakes=%d calls=%d silent=%d broken=%d first=%x", l.wakes, l.calls, l.silent, l.broken, l.first)
}

func (l *link) fromChip() error {
	var b []byte
	buf := make([]byte, 4096)
	for {
		n, err := l.u.f.Read(buf)
		if err != nil {
			return err
		}
		b = append(b, buf[:n]...)
		for len(b) > 0 {
			switch b[0] {
			case wakeInd:
				if err := l.raw([]byte{wakeAck}); err != nil {
					return err
				}
				l.count(func() { l.calls++ })
				b = b[1:]
				continue
			case wakeAck:
				select {
				case l.ack <- struct{}{}:
				default:
				}
				b = b[1:]
				continue
			case sleepInd:
				b = b[1:]
				continue
			}
			n := frame(b)
			if n == 0 {
				break
			}
			if n < 0 {
				l.count(func() {
					l.broken++
					if len(l.first) < 16 {
						l.first = append(l.first, b[0])
					}
				})
				b = b[1:]
				continue
			}
			if l.tap == nil || l.tap.fromChip(b[:n]) {
				if _, err := l.host.Write(b[:n]); err != nil {
					return err
				}
			}
			b = b[n:]
		}
	}
}

// wake makes sure that the controller hears the next packet.
func (l *link) wake() error {
	if time.Since(l.sent) < quiet {
		return nil
	}
	select {
	case <-l.ack: // of an earlier call
	default:
	}
	for range 10 {
		if err := l.raw([]byte{wakeInd}); err != nil {
			return err
		}
		select {
		case <-l.ack:
			l.count(func() { l.wakes++ })
			return nil
		case <-time.After(again):
		}
	}
	l.count(func() { l.silent++ })
	return nil // the kernel notices a controller that is gone
}

func (l *link) fromHost() error {
	var b []byte
	buf := make([]byte, 4096)
	for {
		n, err := l.host.Read(buf)
		if err != nil {
			return err
		}
		b = append(b, buf[:n]...)
		for len(b) > 0 {
			n := frame(b)
			if n == 0 {
				break
			}
			if n < 0 {
				return errors.New("内核发来的数据不完整")
			}
			if err := l.wake(); err != nil {
				return err
			}
			if l.tap != nil { // before the answer can come
				l.tap.fromHost(b[:n])
			}
			// In one piece: an answer to a call may not end up inside it.
			if err := l.raw(b[:n]); err != nil {
				return err
			}
			l.sent = time.Now()
			b = b[n:]
		}
	}
}

func openPTY() (master, slave *os.File, err error) {
	master, err = os.OpenFile("/dev/ptmx", os.O_RDWR|syscall.O_NOCTTY|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, nil, err
	}
	m, unlock := &uart{f: master}, int32(0)
	if _, err = m.ioctl(0x40045431, uintptr(unsafe.Pointer(&unlock))); err == nil { // TIOCSPTLCK
		var fd int
		if fd, err = m.ioctl(0x5441, syscall.O_RDWR|syscall.O_NOCTTY); err == nil { // TIOCGPTPEER
			return master, os.NewFile(uintptr(fd), "pts"), nil
		}
	}
	master.Close()
	return nil, nil, err
}

// attach gives the running controller to the kernel and returns its hci index.
func (u *uart) attach(t *penTap) (*link, int, error) {
	host, slave, err := openPTY()
	if err != nil {
		return nil, 0, fmt.Errorf("没有可用的虚拟终端：%w", err)
	}
	l := &link{u: u, host: host, slave: slave, tap: t, ack: make(chan struct{}, 1), done: make(chan error, 2)}
	s := &uart{f: slave}
	if err = s.speed(fastBaud, false); err != nil {
		return l, 0, err
	}
	u.flush()
	u.f.SetDeadline(time.Time{})
	go func() { l.done <- l.fromChip() }()
	go func() { l.done <- l.fromHost() }()
	n, err := s.discipline()
	return l, n, err
}

// hand gives the running controller to macOS: /dev/xnu-bt of xnu.ko, wire-host.h.
func (u *uart) hand(path string, address string, t *penTap) (*link, error) {
	var host *os.File
	var err error
	for range 1200 { // the chip may be faster than macOS
		if host, err = os.OpenFile(path, os.O_RDWR|syscall.O_NONBLOCK, 0); err == nil {
			break
		}
		time.Sleep(100 * time.Millisecond)
	}
	if err != nil {
		return nil, fmt.Errorf("macOS 没有提供蓝牙通道：%w", err)
	}
	a, err := parseAddress(address)
	if err != nil {
		host.Close()
		return nil, err
	}
	slices.Reverse(a) // as it is written
	l := &link{u: u, host: host, tap: t, ack: make(chan struct{}, 1), done: make(chan error, 2)}
	u.flush()
	u.f.SetDeadline(time.Time{})
	const ready = 1<<30 | 6<<16 | 'Y'<<8 | 0x42 // BT_READY
	if _, err = (&uart{f: host}).ioctl(ready, uintptr(unsafe.Pointer(&a[0]))); err != nil {
		return l, err
	}
	go func() { l.done <- l.fromChip() }()
	go func() { l.done <- l.fromHost() }()
	return l, nil
}

func (l *link) detach() {
	if l.slave != nil {
		line := int32(0) // N_TTY
		(&uart{f: l.slave}).ioctl(tiocsetd, uintptr(unsafe.Pointer(&line)))
		l.slave.Close()
	}
	l.host.Close()
	l.u.close()
}
