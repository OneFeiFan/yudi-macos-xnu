// SPDX-License-Identifier: MIT
package main

import (
	"errors"
	"fmt"
	"os"
	"syscall"
	"time"
	"unsafe"
)

// The controller stays on the physical UART. After firmware setup, link
// handles in-band sleep and forwards H4 frames to the kernel over a PTY.
type uart struct {
	f     *os.File
	buf   []byte
	awake bool
}

const (
	tcgets2, tcsets2 = 0x802c542a, 0x402c542b
	tcflsh           = 0x540b
	tcsbrk           = 0x5409
	tiocmbis         = 0x5416
	tiocmbic         = 0x5417
	tiocsetd         = 0x5423
	hciuartSetProto  = 0x400455c8
	hciuartGetDevice = 0x800455ca
	nHCI, protoH4    = 15, 0
	bother           = 0x1000
	crtscts          = 0x80000000
	tiocmRTS         = 4
	tiocpmGet        = 0x54ed // msm_geni_serial.ko: keep the port's clocks on
	tiocpmPut        = 0x54ee
)

type termios2 struct {
	Iflag, Oflag, Cflag, Lflag uint32
	Line                       uint8
	Cc                         [19]uint8
	Ispeed, Ospeed             uint32
}

func (u *uart) ioctl(request uintptr, arg uintptr) (int, error) {
	var n uintptr
	var e syscall.Errno
	c, err := u.f.SyscallConn()
	if err != nil {
		return 0, err
	}
	if err = c.Control(func(fd uintptr) { n, _, e = syscall.Syscall(syscall.SYS_IOCTL, fd, request, arg) }); err != nil {
		return 0, err
	}
	if e != 0 {
		return 0, e
	}
	return int(n), nil
}

func openUART(path string) (*uart, error) {
	f, err := os.OpenFile(path, os.O_RDWR|syscall.O_NOCTTY|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	u := &uart{f: f}
	u.stayAwake()
	if err = u.speed(115200, true); err != nil {
		u.close()
		return nil, err
	}
	return u, nil
}

// A suspended tablet UART drops bytes until it sees the device tree's
// qcom,wakeup-byte (0xfd). Keep the host port clocked so link can receive
// the controller's wake indications and replies intact. The controller
// manages its own sleep state independently. Drivers without this power
// management request can still use the same H4 link.
func (u *uart) stayAwake() {
	_, err := u.ioctl(tiocpmGet, 0)
	u.awake = err == nil
}

func (u *uart) speed(baud uint32, flow bool) error {
	var t termios2
	if _, err := u.ioctl(tcgets2, uintptr(unsafe.Pointer(&t))); err != nil {
		return err
	}
	t.Iflag, t.Oflag, t.Lflag = 0, 0, 0
	t.Cflag = bother | syscall.CS8 | syscall.CREAD | syscall.CLOCAL
	if flow {
		t.Cflag |= crtscts
	}
	t.Cc[syscall.VMIN], t.Cc[syscall.VTIME] = 1, 0
	t.Ispeed, t.Ospeed = baud, baud
	_, err := u.ioctl(tcsets2, uintptr(unsafe.Pointer(&t)))
	return err
}

func (u *uart) flush() {
	u.ioctl(tcflsh, 2) // TCIOFLUSH
	u.buf = nil
}

func (u *uart) rts(on bool) {
	bits, request := int32(tiocmRTS), uintptr(tiocmbic)
	if on {
		request = tiocmbis
	}
	u.ioctl(request, uintptr(unsafe.Pointer(&bits)))
}

func (u *uart) drain() { u.ioctl(tcsbrk, 1) }

func (u *uart) write(b []byte) error {
	u.f.SetWriteDeadline(time.Now().Add(5 * time.Second))
	_, err := u.f.Write(b)
	return err
}

// One HCI event without its H4 type: code, length, parameters. Sleep
// indications and stray bytes from a controller that just woke up are skipped.
func (u *uart) event(timeout time.Duration) ([]byte, error) {
	u.f.SetReadDeadline(time.Now().Add(timeout))
	chunk := make([]byte, 1024)
	for {
		for len(u.buf) > 0 && u.buf[0] != 4 {
			u.buf = u.buf[1:]
		}
		if len(u.buf) >= 3 && len(u.buf) >= 3+int(u.buf[2]) {
			n := 3 + int(u.buf[2])
			e := append([]byte(nil), u.buf[1:n]...)
			u.buf = u.buf[n:]
			return e, nil
		}
		n, err := u.f.Read(chunk)
		if err != nil {
			return nil, err
		}
		u.buf = append(u.buf, chunk[:n]...)
	}
}

func packet(opcode uint16, params []byte) []byte {
	return append([]byte{1, byte(opcode), byte(opcode >> 8), byte(len(params))}, params...)
}

// Sends a command and returns the parameters of its own command complete event.
func (u *uart) command(opcode uint16, params []byte, timeout time.Duration) ([]byte, error) {
	if err := u.write(packet(opcode, params)); err != nil {
		return nil, err
	}
	end := time.Now().Add(timeout)
	for {
		e, err := u.event(time.Until(end))
		if err != nil {
			return nil, fmt.Errorf("命令 %#04x 没有应答：%w", opcode, err)
		}
		if e[0] == 0x0e && len(e) >= 6 && e[3] == byte(opcode) && e[4] == byte(opcode>>8) {
			return e[5:], nil
		}
	}
}

// Return the host clock reference before closing the physical UART.
// The link releases the kernel line discipline on its own PTY.
func (u *uart) close() {
	if u.awake {
		u.ioctl(tiocpmPut, 0)
	}
	u.f.Close()
}

// discipline attaches the kernel HCI driver to the slave terminal.
// Keep the descriptor open for the lifetime of the link.
func (u *uart) discipline() (int, error) {
	line := int32(nHCI)
	if _, err := u.ioctl(tiocsetd, uintptr(unsafe.Pointer(&line))); err != nil {
		return 0, fmt.Errorf("内核不接受 HCI 串口：%w", err)
	}
	if _, err := u.ioctl(hciuartSetProto, protoH4); err != nil {
		return 0, fmt.Errorf("内核不接受 H4 协议：%w", err)
	}
	n, err := u.ioctl(hciuartGetDevice, 0)
	if err != nil {
		return 0, errors.New("没有出现蓝牙设备")
	}
	return n, nil
}
