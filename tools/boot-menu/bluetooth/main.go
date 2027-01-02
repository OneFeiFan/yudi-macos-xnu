// SPDX-License-Identifier: MIT
// Bluetooth for standalone macOS on yudi: powers the QCA6490, loads the
// tablet's own firmware over ttyHS0 and hands the wire to the kernel. BlueZ
// does the rest. Bonds made under Android keep working on both sides.
package main

import (
	"errors"
	"flag"
	"fmt"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
	"unsafe"
)

const btPower = 0xbfad // BT_CMD_PWR_CTRL

func ioctl(path string, request, arg uintptr) error {
	f, err := os.OpenFile(path, os.O_RDWR, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	if _, _, e := syscall.Syscall(syscall.SYS_IOCTL, f.Fd(), request, arg); e != 0 {
		return e
	}
	return nil
}

func power(node string, on uintptr) error {
	if node == "" {
		return nil
	}
	if err := ioctl(node, btPower, on); err != nil {
		return fmt.Errorf("蓝牙供电失败：%w", err)
	}
	return nil
}

// Touch mode 20 is how Android tells nt36532_touch.ko that a pen is linked:
// 0x10 plus the model while connected, the model alone when it has gone.
func penMode(node string, model string, on bool) error {
	var buf [256]int32
	buf[1], buf[2] = 20, 3
	if model == "Focus Pen Pro" {
		buf[2] = 8
	}
	if on {
		buf[2] |= 0x10
	}
	return ioctl(node, 0, uintptr(unsafe.Pointer(&buf)))
}

// The fast path can finish before an H4 transport error becomes visible.
// Allow a diagnostic run that never switches the controller to 3 Mbaud.
func bootRates(slowOnly bool) []bool {
	if slowOnly {
		return []bool{false}
	}
	return []bool{true, false}
}

func start(port, node, firmware string, address []byte, slowOnly bool) (u *uart, r result, err error) {
	for _, fast := range bootRates(slowOnly) {
		power(node, 0)
		time.Sleep(50 * time.Millisecond)
		if err = power(node, 1); err != nil {
			return nil, r, err
		}
		time.Sleep(150 * time.Millisecond)
		if u, err = openUART(port); err != nil {
			return nil, r, err
		}
		u.flush()
		if r, err = u.boot(firmware, fast, address); err == nil {
			return u, r, nil
		}
		u.close()
		fmt.Printf("YUDI_BT_RETRY fast=%t %v\n", fast, err)
	}
	return nil, r, err
}

func up(args []string) error {
	f := flag.NewFlagSet("up", flag.ContinueOnError)
	slowOnly := f.Bool("slow-only", false, "仅以 115200 启动，用于排查内核接管后的串口超时")
	port := f.String("port", "/dev/ttyHS0", "")
	node := f.String("power", "/dev/btpower", "")
	firmware := f.String("firmware", "", "目录，含 hpbtfw21.tlv")
	state := f.String("state", "", "BlueZ 状态目录")
	android := f.String("android", "/data/misc/bluedroid/bt_config.conf", "")
	touch := f.String("touch", "/dev/xiaomi-touch", "")
	sink := f.String("pen", "/dev/mipp_pen0", "")
	keys := f.String("pen-keys", "/tmp/yudi-pen-keys", "笔侧键的状态文件")
	reconnect := f.String("pen-reconnect", "", "磁吸变化时回连已受信任的笔")
	hidraw := f.String("hidraw", "/sys/class/hidraw", "")
	native := f.String("native", "", "交给 macOS 自己的蓝牙：/dev/xnu-bt")
	learnt := f.String("pen-state", "", "原生方式下记住笔的报告编号")
	listen := f.String("pen-listen", "", "仅供测试：BlueZ 工作时旁听，压感写到这里")
	if err := f.Parse(args); err != nil {
		return err
	}
	var config []section
	if c, err := os.Open(*android); err == nil {
		config = parseConfig(c)
		c.Close()
	}
	// The same address as under Android, or the bonds would not match.
	var address []byte
	if a := adapterAddress(config); a != "" {
		address, _ = parseAddress(a)
	} else {
		fmt.Println("没有读到安卓的蓝牙设置，使用芯片默认地址，已有配对不可用")
	}
	if *native != "" && address != nil {
		// A host of its own to every device. With Android's address, pairing in
		// macOS would replace the key that Android has for the same device.
		address[0] ^= 0x80
	}
	u, r, err := start(*port, *node, *firmware, address, *slowOnly)
	if err != nil {
		power(*node, 0)
		return err
	}
	// Leave nothing half done when the service is stopped.
	term := make(chan os.Signal, 1)
	signal.Notify(term, syscall.SIGTERM, syscall.SIGINT, syscall.SIGHUP)
	model := ""
	set := func(m string, on bool) {
		if err := penMode(*touch, m, on); err != nil {
			fmt.Println("触控驱动没有接受笔状态：", err)
		}
	}
	pens := penNodes{*hidraw, "/dev", *sink, *keys}
	var l *link
	var index int
	if *native != "" {
		t := newTap(*learnt, pens.taker(), func(m string, on bool) {
			fmt.Println(map[bool]string{true: "YUDI_PEN_CONNECTED", false: "YUDI_PEN_GONE"}[on], m)
			model = m
			go set(m, on)
		})
		l, err = u.hand(*native, r.Address, t)
	} else {
		var t *penTap
		if *listen != "" {
			t = newTap(*learnt, penNodes{sink: *listen, keys: *listen + ".keys"}.taker(), func(m string, on bool) { fmt.Println("YUDI_PEN_HEARD", m, on) })
			t.listenOnly = true
		}
		l, index, err = u.attach(t)
	}
	defer func() {
		if l != nil {
			fmt.Println(l)
			l.detach()
		} else {
			u.close()
		}
		time.Sleep(200 * time.Millisecond)
		power(*node, 0)
	}()
	if err != nil {
		return err
	}
	if *state != "" && *native == "" {
		_, counts, err := importBonds(config, *state, r.Address)
		if err != nil {
			fmt.Println("导入安卓配对失败：", err)
		}
		fmt.Println("YUDI_BT_BONDS", counts)
	}
	who := fmt.Sprintf("hci%d", index)
	if *native != "" {
		who = "macos"
	}
	fmt.Printf("YUDI_BT_READY %s rom=%s board=%x patch=%s nvm=%s baud=%d awake=%t\n", who, r.Version.suffix(), r.Board, r.Patch, r.NVM, r.Baud, u.awake)
	if *native == "" {
		go pens.run(missingPen(*reconnect), func(m string, on bool) { model = m; set(m, on) })
	}
	// The figures tell in a log whether the two sides understand each other.
	tick := time.NewTicker(time.Minute)
	defer tick.Stop()
	last := ""
wait:
	for early := time.After(5 * time.Second); ; {
		select {
		case <-term:
			break wait
		case err = <-l.done:
			err = fmt.Errorf("蓝牙串口中断：%w", err)
			break wait
		case <-early:
		case <-tick.C:
		}
		if s := l.String(); s != last {
			last = s
			fmt.Println(s)
		}
	}
	if model != "" {
		set(model, false)
	}
	return err
}

func bonds(args []string) error {
	if len(args) != 2 {
		return errors.New("用法：yudi-bt bonds bt_config.conf 状态目录")
	}
	f, err := os.Open(args[0])
	if err != nil {
		return err
	}
	defer f.Close()
	c := parseConfig(f)
	a := adapterAddress(c)
	if a == "" {
		return errors.New("没有读到本机蓝牙地址")
	}
	names, _, err := importBonds(c, args[1], a)
	fmt.Println(filepath.Join(args[1], a), strings.Join(names, "、"))
	return err
}

func main() {
	err := errors.New("用法：yudi-bt up ... | bonds ... | power")
	if len(os.Args) > 1 {
		switch os.Args[1] {
		case "up":
			err = up(os.Args[2:])
		case "bonds":
			err = bonds(os.Args[2:])
		case "power":
			err = gauge("/sys", "/dev", "/tmp/yudi-recovery-live/stop", 5*time.Second)
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "失败：", err)
		os.Exit(1)
	}
}
