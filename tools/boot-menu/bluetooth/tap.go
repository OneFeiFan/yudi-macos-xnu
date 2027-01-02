// SPDX-License-Identifier: MIT
package main

import (
	"encoding/binary"
	"encoding/json"
	"fmt"
	"os"
	"sync"
)

// penTap: when macOS owns the controller there is no hidraw here to take the pen's
// pressure from. Its packets still pass through: listen for what the other side
// and the pen tell each other about the reports, and take the two that belong to
// the panel. Everything else goes by untouched.
type penTap struct {
	sync.Mutex
	file  string // what was learnt, for the next links: a host asks only once
	known map[string]*pen
	links map[uint16]*talk
	hear  func(model string, report []byte) // id first, as from hidraw
	state func(model string, connected bool)

	listenOnly bool
}

// pen is one that was recognised, by its address.
type pen struct {
	Model   string           `json:"model"`
	Reports map[uint16]uint8 `json:"reports"` // value handle to report id
}

// talk is an LE link while nobody knows yet what is at its end.
type talk struct {
	address string
	pen     *pen
	part    []byte            // of an L2CAP frame
	asked   []byte            // the host's last ATT request
	kinds   map[uint16]uint16 // handle to 16 bit type, from the discovery
	refs    map[uint16]uint8  // report reference descriptor to report id
	said    bool
}

func newTap(file string, hear func(string, []byte), state func(string, bool)) *penTap {
	t := &penTap{file: file, known: map[string]*pen{}, links: map[uint16]*talk{}, hear: hear, state: state}
	if b, err := os.ReadFile(file); err == nil {
		json.Unmarshal(b, &t.known)
	}
	return t
}

func (t *penTap) save() {
	b, _ := json.Marshal(t.known)
	if os.WriteFile(t.file+".new", b, 0o600) == nil {
		os.Rename(t.file+".new", t.file)
	}
}

// fromChip sees each packet of the controller. false: it is not for the host.
func (t *penTap) fromChip(p []byte) bool {
	t.Lock()
	defer t.Unlock()
	if p[0] == 4 {
		t.event(p[1:])
		return true
	}
	if p[0] != 2 {
		return true
	}
	l, att, whole := t.channel(p)
	if att == nil {
		return true
	}
	if att[0] == 0x1b && len(att) > 3 { // a notification
		if l.pen == nil {
			return true
		}
		id, ok := l.pen.Reports[binary.LittleEndian.Uint16(att[1:])]
		if !ok || id != 2 && id != 5 {
			return true
		}
		report := append([]byte{id}, att[3:]...)
		t.hear(l.pen.Model, report)
		// Side keys are the pen's buttons, not keys that turn pages. In a frame
		// of several packets the first ones have gone already.
		return t.listenOnly || !whole || id == 2 && heldKeys(report) == 0
	}
	t.answer(l, att)
	return true
}

// fromHost sees each packet of the host.
func (t *penTap) fromHost(p []byte) {
	if p[0] != 2 || len(p) < 10 {
		return
	}
	t.Lock()
	defer t.Unlock()
	if l := t.links[binary.LittleEndian.Uint16(p[1:])&0xfff]; l != nil && l.pen == nil && binary.LittleEndian.Uint16(p[7:]) == 4 {
		l.asked = append(l.asked[:0], p[9:]...)
	}
}

func (t *penTap) event(e []byte) {
	switch {
	case len(e) >= 14 && e[0] == 0x3e && (e[2] == 1 || e[2] == 0x0a) && e[3] == 0:
		a := e[8:14]
		l := &talk{address: fmt.Sprintf("%d-%s", e[7]&1, formatAddress(a)), kinds: map[uint16]uint16{}, refs: map[uint16]uint8{}}
		t.links[binary.LittleEndian.Uint16(e[4:])&0xfff] = l
		if l.pen = t.known[l.address]; l.pen != nil {
			t.state(l.pen.Model, true)
			l.said = true
		}
	case len(e) >= 6 && e[0] == 5 && e[2] == 0:
		h := binary.LittleEndian.Uint16(e[3:]) & 0xfff
		if l := t.links[h]; l != nil && l.said {
			model := t.known[l.address].Model
			t.hear(model, []byte{2, 0})
			t.hear(model, []byte{5, 0, 0}) // no stale pressure
			t.state(model, false)
		}
		delete(t.links, h)
	}
}

// channel puts L2CAP frames together and returns those of ATT.
func (t *penTap) channel(p []byte) (l *talk, att []byte, whole bool) {
	if len(p) < 5 {
		return
	}
	h := binary.LittleEndian.Uint16(p[1:])
	l = t.links[h&0xfff]
	if l == nil {
		return
	}
	body := p[5:]
	if h>>12&3 == 1 { // goes on
		if l.part == nil {
			return
		}
		l.part = append(l.part, body...)
	} else {
		l.part = append([]byte(nil), body...)
		whole = true
	}
	if len(l.part) < 4 {
		return l, nil, false
	}
	n := 4 + int(binary.LittleEndian.Uint16(l.part))
	if len(l.part) < n {
		return l, nil, false
	}
	frame := l.part[:n]
	l.part = nil
	if binary.LittleEndian.Uint16(frame[2:]) != 4 || n < 5 {
		return l, nil, false
	}
	return l, frame[4:], whole
}

const (
	typeReport    = 0x2a4d
	typeReference = 0x2908
	typePnP       = 0x2a50
)

// answer learns from the discovery that any host makes: which handles there are
// (Read By Type of 0x2803, Find Information), and what some of them hold.
func (t *penTap) answer(l *talk, a []byte) {
	q := l.asked
	if l.pen != nil || len(q) < 3 || len(a) < 2 {
		return
	}
	le := binary.LittleEndian
	values := map[uint16][]byte{}
	switch {
	case a[0] == 0x05 && a[1] == 1: // Find Information, 16 bit types
		for b := a[2:]; len(b) >= 4; b = b[4:] {
			l.kinds[le.Uint16(b)] = le.Uint16(b[2:])
		}
	case a[0] == 0x09 && q[0] == 0x08 && len(q) == 7 && a[1] >= 2: // Read By Type
		for b := a[2:]; len(b) >= int(a[1]); b = b[a[1]:] {
			h, v := le.Uint16(b), b[2:a[1]]
			if kind := le.Uint16(q[5:]); kind == 0x2803 && len(v) == 5 {
				l.kinds[le.Uint16(v[1:])] = le.Uint16(v[3:])
			} else if kind != 0x2803 {
				l.kinds[h] = kind
				values[h] = v
			}
		}
	case a[0] == 0x0b && q[0] == 0x0a: // Read
		values[le.Uint16(q[1:])] = a[1:]
	case a[0] == 0x0f && q[0] == 0x0e: // Read Multiple: not by these hosts
		return
	}
	model := ""
	for h, v := range values {
		switch l.kinds[h] {
		case typeReference:
			if len(v) == 2 && v[1] == 1 { // an input report
				l.refs[h] = v[0]
			}
		case typePnP:
			if len(v) == 7 {
				model = penModel(fmt.Sprintf("HID_ID=0005:%08X:%08X", le.Uint16(v[1:]), le.Uint16(v[3:])))
			}
		}
	}
	if model != "" {
		t.known[l.address] = &pen{Model: model, Reports: map[uint16]uint8{}}
	}
	p := t.known[l.address]
	if p == nil {
		return
	}
	// A reference describes the report value that stands before it.
	for ref, id := range l.refs {
		best := uint16(0)
		for h, kind := range l.kinds {
			if kind == typeReport && h < ref && h > best {
				best = h
			}
		}
		if best != 0 {
			p.Reports[best] = id
		}
	}
	for _, id := range p.Reports {
		if id == 5 { // enough, what is missing of the others comes yet
			t.save()
			if !l.said {
				l.said = true
				t.state(p.Model, true)
			}
			if len(p.Reports) >= 2 {
				l.pen = p
			}
			return
		}
	}
}
