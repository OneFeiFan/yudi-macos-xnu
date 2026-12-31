// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"time"
)

// Firmware download for the QCA6490 in yudi, after Linux drivers/bluetooth/
// btqca.c (WCN6855 family) and the stock HAL's own message sequence. File
// contents come from the tablet's bluetooth partition.
const (
	opEDL     = 0xfc00
	opBaud    = 0xfc48
	opLogging = 0xfc17
	opReset   = 0x0c03
	opAddress = 0x1009 // Read BD_ADDR

	edlVersion = 0x19
	edlTLV     = 0x1e
	edlBoard   = 0x23

	segment   = 243
	fastBaud  = 3000000
	baudCode  = 14 // QCA_BAUDRATE_3000000
	baudStart = 0  // QCA_BAUDRATE_115200
)

var le = binary.LittleEndian

type version struct {
	Product uint32
	Patch   uint16
	ROM     uint16
	SoC     uint32
}

// "20" and "21" in hpbtfw20.tlv, hpnv21.b8c and so on.
func (v version) suffix() string {
	return fmt.Sprintf("%02x", (v.ROM&0xf00)>>4|v.ROM&0xf)
}

// The HSP parts from another fab need their own calibration files.
func (v version) variant() string {
	if v.SoC&0x3f00 == 0x1200 {
		return "g"
	}
	return ""
}

func (u *uart) edl(sub byte, params []byte, timeout time.Duration) ([]byte, error) {
	r, err := u.command(opEDL, append([]byte{sub}, params...), timeout)
	if err != nil {
		return nil, err
	}
	if len(r) < 2 || r[0] != 0 || r[1] != sub {
		return nil, fmt.Errorf("芯片拒绝了操作 %#02x：% x", sub, r)
	}
	return r[2:], nil
}

func (u *uart) version() (v version, err error) {
	r, err := u.edl(edlVersion, nil, 2*time.Second)
	if err != nil {
		return v, err
	}
	if len(r) < 13 {
		return v, errors.New("芯片版本应答过短")
	}
	err = binary.Read(bytes.NewReader(r[1:]), le, &v)
	if err == nil && v.SoC == 0 {
		err = errors.New("芯片没有报告型号")
	}
	return v, err
}

// Not every ROM answers. Zero selects the generic calibration.
func (u *uart) board() int {
	r, err := u.edl(edlBoard, nil, 2*time.Second)
	if err != nil || len(r) < 3 {
		return 0
	}
	return int(r[1])<<8 | int(r[2])
}

func pick(dir string, names ...string) (string, []byte, error) {
	for _, n := range names {
		if b, err := os.ReadFile(filepath.Join(dir, n)); err == nil {
			return n, b, nil
		}
	}
	return "", nil, fmt.Errorf("固件目录里没有 %s", names[0])
}

func (v version) nvmNames(board int) []string {
	base, g := "hpnv"+v.suffix(), v.variant()
	var names []string
	if board != 0 && board != 0xffff {
		names = append(names, fmt.Sprintf("%s%s.b%02x", base, g, board))
	}
	names = append(names, base+g+".bin")
	if g != "" && board != 0 && board != 0xffff {
		names = append(names, fmt.Sprintf("%s.b%02x", base, board))
	}
	return slices.Compact(append(names, base+".bin"))
}

func tlvBody(b []byte, kind byte) ([]byte, error) {
	if len(b) < 4 || b[0] != kind || int(le.Uint32(b)>>8) != len(b)-4 {
		return nil, errors.New("固件文件格式不符")
	}
	return b[4:], nil
}

// Configure the controller's UART rate and the tablet's address.
// Enable in-band sleep for the handshake implemented in link.go.
func patchNVM(b []byte, baud byte, address []byte) ([]byte, error) {
	b = bytes.Clone(b)
	body, err := tlvBody(b, 2)
	if err != nil {
		return nil, err
	}
	seen := 0
	for len(body) > 0 {
		if len(body) < 12 {
			return nil, errors.New("固件参数表不完整")
		}
		tag, n := le.Uint16(body), int(le.Uint16(body[2:]))
		if len(body) < 12+n {
			return nil, errors.New("固件参数表不完整")
		}
		data := body[12 : 12+n]
		switch {
		case tag == 2 && n == 6 && address != nil:
			copy(data, address)
			seen |= 1
		case tag == 17 && n >= 2:
			data[0] |= 0x80 // sleeping on the wire, see link.go
			data[1] = baud
			seen |= 2
		case tag == 27 && n >= 1:
			data[0] |= 1 // and in between
			seen |= 4
		}
		body = body[12+n:]
	}
	if seen&2 == 0 || address != nil && seen&1 == 0 {
		return nil, errors.New("固件参数表缺少串口或地址设置")
	}
	return b, nil
}

// skip: the controller stays silent until the last segment.
func (u *uart) download(b []byte, skip bool) error {
	for len(b) > 0 {
		n := min(segment, len(b))
		last := n < segment || len(b) == n
		p := append([]byte{edlTLV, byte(n)}, b[:n]...)
		if skip && !last {
			if err := u.write(packet(opEDL, p)); err != nil {
				return err
			}
		} else if _, err := u.edl(edlTLV, p[1:], 5*time.Second); err != nil {
			return err
		}
		b = b[n:]
	}
	return nil
}

func (u *uart) raise(baud uint32, code byte) error {
	// Hold the controller off while both ends change their clock.
	u.speed(115200, false)
	u.rts(false)
	if err := u.write(packet(opBaud, []byte{code})); err != nil {
		return err
	}
	u.drain()
	time.Sleep(20 * time.Millisecond)
	if err := u.speed(baud, false); err != nil {
		return err
	}
	time.Sleep(20 * time.Millisecond)
	u.speed(baud, true)
	u.rts(true)
	// The answer may arrive garbled. A version read is the real test.
	time.Sleep(100 * time.Millisecond)
	u.flush()
	_, err := u.version()
	return err
}

type result struct {
	Version version
	Board   int
	Patch   string
	NVM     string
	Baud    uint32
	Address string
}

// The controller has just been powered. Leaves it ready for the kernel.
func (u *uart) boot(dir string, fast bool, address []byte) (r result, err error) {
	if r.Version, err = u.version(); err != nil {
		return r, err
	}
	r.Board = u.board()
	r.Baud = 115200
	code := byte(baudStart)
	if fast {
		if err = u.raise(fastBaud, baudCode); err != nil {
			return r, fmt.Errorf("提速失败：%w", err)
		}
		r.Baud, code = fastBaud, baudCode
	}
	var patch, nvm []byte
	if r.Patch, patch, err = pick(dir, "hpbtfw"+r.Version.suffix()+".tlv"); err != nil {
		return r, err
	}
	body, err := tlvBody(patch, 1)
	if err != nil || len(body) < 24 {
		return r, errors.New("固件补丁格式不符")
	}
	if err = u.download(patch, body[10]&1 != 0); err != nil {
		return r, fmt.Errorf("写入 %s 失败：%w", r.Patch, err)
	}
	time.Sleep(20 * time.Millisecond)
	// The boot ROM answers 0. The board is known once the patch runs, which is
	// also when the drivers of Linux and Android ask.
	if b := u.board(); b != 0 {
		r.Board = b
	}
	if r.NVM, nvm, err = pick(dir, r.Version.nvmNames(r.Board)...); err != nil {
		return r, err
	}
	if nvm, err = patchNVM(nvm, code, address); err != nil {
		return r, err
	}
	if err = u.download(nvm, false); err != nil {
		return r, fmt.Errorf("写入 %s 失败：%w", r.NVM, err)
	}
	u.command(opLogging, []byte{0x14, 0}, 2*time.Second) // optional
	b, err := u.command(opReset, nil, 3*time.Second)
	if err != nil {
		return r, err
	}
	if b[0] != 0 {
		return r, fmt.Errorf("芯片复位失败 %#02x", b[0])
	}
	if b, err = u.command(opAddress, nil, 2*time.Second); err != nil {
		return r, err
	}
	if len(b) < 7 || b[0] != 0 {
		return r, errors.New("读取蓝牙地址失败")
	}
	if address != nil && !bytes.Equal(b[1:7], address) {
		return r, errors.New("芯片没有采用平板的蓝牙地址")
	}
	r.Address = formatAddress(b[1:7])
	return r, nil
}
