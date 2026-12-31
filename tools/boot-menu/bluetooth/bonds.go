// SPDX-License-Identifier: MIT
package main

import (
	"bufio"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
)

// HCI order is least significant byte first, text is the reverse.
func parseAddress(s string) ([]byte, error) {
	b, err := hex.DecodeString(strings.ReplaceAll(s, ":", ""))
	if err != nil || len(b) != 6 || strings.Count(s, ":") != 5 {
		return nil, errors.New("蓝牙地址无效")
	}
	slices.Reverse(b)
	return b, nil
}

func formatAddress(b []byte) string {
	return fmt.Sprintf("%02X:%02X:%02X:%02X:%02X:%02X", b[5], b[4], b[3], b[2], b[1], b[0])
}

type section struct {
	name string
	v    map[string]string
}

func parseConfig(r io.Reader) []section {
	var out []section
	s := bufio.NewScanner(r)
	s.Buffer(nil, 1<<20)
	for s.Scan() {
		l := strings.TrimSpace(s.Text())
		if strings.HasPrefix(l, "[") && strings.HasSuffix(l, "]") {
			out = append(out, section{l[1 : len(l)-1], map[string]string{}})
		} else if k, v, ok := strings.Cut(l, "="); ok && len(out) > 0 && !strings.HasPrefix(l, "#") {
			out[len(out)-1].v[strings.TrimSpace(k)] = strings.TrimSpace(v)
		}
	}
	return out
}

func adapterAddress(c []section) string {
	for _, s := range c {
		if s.name == "Adapter" || s.name == "Local Adapter" {
			if _, err := parseAddress(s.v["Address"]); err == nil {
				return strings.ToUpper(s.v["Address"])
			}
		}
	}
	return ""
}

var isAddress = regexp.MustCompile(`^(?i)[0-9a-f]{2}(:[0-9a-f]{2}){5}$`)

func key(s string, n int) []byte {
	b, err := hex.DecodeString(s)
	if err != nil || len(b) < n {
		return nil
	}
	return b
}

func authenticated(security byte) int {
	// Bluedroid stores 2 for keys without man-in-the-middle protection.
	if security >= 4 {
		return 1
	}
	return 0
}

// One Android bond as BlueZ keeps it. Android stores LE keys in HCI order and
// passes them through (ARRAY_TO_STREAM), but reverses BR/EDR link keys
// (ARRAY16_TO_STREAM). BlueZ passes both through.
func bluezInfo(s section) (address, info string, ok bool) {
	address = strings.ToUpper(s.name)
	random := s.v["AddrType"] == "1"
	var b, tech strings.Builder
	link := key(s.v["LinkKey"], 16)
	penc := key(s.v["LE_KEY_PENC"], 28)
	if link != nil {
		link = slices.Clone(link[:16])
		slices.Reverse(link)
		kind := s.v["LinkKeyType"]
		if _, err := strconv.Atoi(kind); err != nil {
			kind = "4"
		}
		pin, _ := strconv.Atoi(s.v["PinLength"])
		fmt.Fprintf(&b, "\n[LinkKey]\nKey=%X\nType=%s\nPINLength=%d\n", link, kind, pin)
		tech.WriteString("BR/EDR;")
	}
	if penc != nil {
		rand, ediv := le.Uint64(penc[16:]), le.Uint16(penc[24:])
		size := penc[27]
		if size < 7 || size > 16 {
			return "", "", false
		}
		auth := authenticated(penc[26])
		if rand == 0 && ediv == 0 {
			auth += 2 // LE Secure Connections
		}
		// The peer's key, which the central uses for old and new pairings.
		// PeripheralLongTermKey is for the tablet in the other role.
		fmt.Fprintf(&b, "\n[LongTermKey]\nKey=%X\nAuthenticated=%d\nEncSize=%d\nEDiv=%d\nRand=%d\n", penc[:16], auth, size, ediv, rand)
		tech.WriteString("LE;")
	}
	if tech.Len() == 0 {
		return "", "", false
	}
	if pid := key(s.v["LE_KEY_PID"], 23); pid != nil && penc != nil {
		fmt.Fprintf(&b, "\n[IdentityResolvingKey]\nKey=%X\n", pid[:16])
		// RawAddress keeps the order in which the address is written.
		identity := slices.Clone(pid[17:23])
		slices.Reverse(identity)
		if a := formatAddress(identity); a != "00:00:00:00:00:00" {
			address, random = a, pid[16]&1 == 1
		}
	}
	name := strings.Map(func(r rune) rune {
		if r < 32 {
			return -1
		}
		return r
	}, s.v["Name"])
	kind := "public"
	if random {
		kind = "static"
	}
	services := ""
	for _, u := range strings.Fields(s.v["Service"]) {
		services += strings.ToLower(u) + ";"
	}
	// Without a known input service BlueZ would wait for a manual connection.
	if penc != nil && link == nil && !strings.Contains(services, "00001812-") {
		services += "00001812-0000-1000-8000-00805f9b34fb;"
	}
	head := fmt.Sprintf("[General]\nName=%s\nAddressType=%s\nSupportedTechnologies=%s\nTrusted=true\nBlocked=false\nWakeAllowed=true\n", name, kind, tech.String())
	if services != "" {
		head += "Services=" + services + "\n"
	}
	return address, head + b.String(), true
}

// Only input devices: phones and headsets would try to connect to a tablet
// that offers them nothing.
func isInput(s section) bool {
	services := strings.ToLower(s.v["Service"])
	if strings.Contains(services, "00001812-") || strings.Contains(services, "00001124-") {
		return true
	}
	class, _ := strconv.Atoi(s.v["DevClass"])
	return class>>8&0x1f == 5 || strings.Contains(s.v["Name"], "Focus Pen") || strings.Contains(s.v["Name"], "Xiaomi Keyboard")
}

// Writes missing devices below state/<adapter>/. Bonds made here win.
// counts tells the log why nothing was imported, without names or addresses.
func importBonds(config []section, state, adapter string) (names []string, counts string, err error) {
	devices, input, unusable, kept := 0, 0, 0, 0
	defer func() {
		counts = fmt.Sprintf("imported=%d kept=%d android=%d input=%d unusable=%d", len(names), kept, devices, input, unusable)
	}()
	for _, s := range config {
		if !isAddress.MatchString(s.name) {
			continue
		}
		devices++
		if !isInput(s) {
			continue
		}
		input++
		address, info, ok := bluezInfo(s)
		if !ok {
			unusable++
			continue
		}
		dir := filepath.Join(state, adapter, address)
		if _, err := os.Stat(filepath.Join(dir, "info")); err == nil {
			kept++
			continue
		}
		if err = os.MkdirAll(dir, 0o700); err != nil {
			return names, "", err
		}
		if err = os.WriteFile(filepath.Join(dir, "info"), []byte(info), 0o600); err != nil {
			return names, "", err
		}
		names = append(names, s.v["Name"])
	}
	return names, "", nil
}
