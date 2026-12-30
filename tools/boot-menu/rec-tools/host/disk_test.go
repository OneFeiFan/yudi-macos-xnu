// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/sha256"
	"errors"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
)

// The reviewed yudi geometry, sparse, with marked partition contents.
func image(t *testing.T) (*os.File, string) {
	t.Helper()
	const size = 50_000_000_000
	disk := filepath.Join(t.TempDir(), "work.img")
	if err := os.Mkdir(disk+".yudi", 0o700); err != nil {
		t.Fatal(err)
	}
	f, err := os.OpenFile(disk, os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { f.Close() })
	n := int64(size / sector)
	parts := []struct {
		kind        [16]byte
		first, last int64
	}{{guidISC, 40, 1024039}, {guidAPFS, 1024040, 87170527}, {guidRecovery, 87170528, 97656215}}
	head := make([]byte, front)
	head[446+4], head[510], head[511] = 0xee, 0x55, 0xaa
	le.PutUint32(head[446+8:], 1)
	le.PutUint32(head[446+12:], uint32(n-1))
	entries := head[2*sector:]
	for i, p := range parts {
		e := entries[i*128:]
		copy(e, p.kind[:])
		copy(e[16:], bytes.Repeat([]byte{byte(i + 1)}, 16))
		le.PutUint64(e[32:], uint64(p.first))
		le.PutUint64(e[40:], uint64(p.last))
		sb := make([]byte, 4096)
		copy(sb[32:], "NXSB")
		le.PutUint32(sb[36:], 4096)
		le.PutUint64(sb[40:], uint64((p.last-p.first+1)*sector/4096))
		f.WriteAt(sb, p.first*sector)
		f.WriteAt([]byte(fmt.Sprintf("tail of %d", i)), (p.last+1)*sector-512)
	}
	f.WriteAt(bytes.Repeat([]byte("recovery"), 1<<17), parts[2].first*sector+1<<20)
	hdr := func(here, other, table int64) []byte {
		h := make([]byte, sector)
		copy(h, "EFI PART\x00\x00\x01\x00")
		le.PutUint32(h[12:], 92)
		le.PutUint64(h[24:], uint64(here))
		le.PutUint64(h[32:], uint64(other))
		le.PutUint64(h[40:], 34)
		le.PutUint64(h[48:], uint64(n-34))
		copy(h[56:], bytes.Repeat([]byte{9}, 16))
		le.PutUint64(h[72:], uint64(table))
		le.PutUint32(h[80:], 128)
		le.PutUint32(h[84:], 128)
		le.PutUint32(h[88:], crc32.ChecksumIEEE(entries))
		le.PutUint32(h[16:], crc32.ChecksumIEEE(h[:92]))
		return h
	}
	copy(head[sector:], hdr(1, n-1, 2))
	f.WriteAt(head, 0)
	f.WriteAt(entries, (n-33)*sector)
	f.WriteAt(hdr(n-1, 1, n-33), (n-1)*sector)
	return f, disk
}

// Hash of everything that is not a hole, plus the length.
func fingerprint(t *testing.T, f *os.File) string {
	t.Helper()
	st, _ := f.Stat()
	h := sha256.New()
	fmt.Fprintln(h, st.Size())
	buf := make([]byte, 1<<20)
	for off := int64(0); ; {
		data, err := f.Seek(off, 3) // SEEK_DATA
		if err != nil {
			break
		}
		end, _ := f.Seek(data, 4) // SEEK_HOLE
		for data < end {
			n, err := f.ReadAt(buf[:min(int64(len(buf)), end-data)], data)
			if n == 0 && err != nil {
				t.Fatal(err)
			}
			if !bytes.Equal(buf[:n], make([]byte, n)) {
				fmt.Fprintln(h, data)
				h.Write(buf[:n])
			}
			data += int64(n)
		}
		off = end
	}
	return fmt.Sprintf("%x", h.Sum(nil))
}

func quiet(string) error { return nil }

func verify(t *testing.T, disk string) {
	t.Helper()
	if _, err := exec.LookPath("sgdisk"); err != nil {
		t.Skip("sgdisk")
	}
	out, err := exec.Command("sgdisk", "--verify", disk).CombinedOutput()
	if err != nil || !bytes.Contains(out, []byte("No problems found")) {
		t.Fatalf("%v %s", err, out)
	}
}

func TestGrowAndRollback(t *testing.T) {
	f, disk := image(t)
	verify(t, disk)
	before := fingerprint(t, f)
	old, err := inspect(f)
	if err != nil {
		t.Fatal(err)
	}
	if err = grow(f, disk, 64*gib, quiet); err != nil {
		t.Fatal(err)
	}
	verify(t, disk)
	now, err := inspect(f)
	if err != nil || now.Main != old.Main || now.Size != old.Size+64*gib ||
		(now.Recovery.First-now.Main.Last-1)*sector != 64*gib {
		t.Fatal(err, now)
	}
	for _, off := range []int64{0, 1 << 20, old.Recovery.bytes() - 512} {
		a, _ := at(f, old.Recovery.First*sector+off, 512)
		b, _ := at(f, now.Recovery.First*sector+off, 512)
		if !bytes.Equal(a, b) || off == 1<<20 && !bytes.HasPrefix(b, []byte("recovery")) {
			t.Fatal("recovery contents", off)
		}
	}
	if err = grow(f, disk, 64*gib, quiet); err == nil {
		t.Fatal("grew over unused space")
	}
	if err = rollback(f, disk); err != nil {
		t.Fatal(err)
	}
	if fingerprint(t, f) != before {
		t.Fatal("rollback is not byte exact")
	}
	verify(t, disk)
}

func TestPowerCutAnywhere(t *testing.T) {
	cut := errors.New("power")
	for _, where := range []string{"journal", "extended", "copied", "entries", "done"} {
		t.Run(where, func(t *testing.T) {
			f, disk := image(t)
			before := fingerprint(t, f)
			err := grow(f, disk, 16*gib, func(s string) error {
				if s == where {
					return cut
				}
				return nil
			})
			if !errors.Is(err, cut) {
				t.Fatal(err)
			}
			if err = rollback(f, disk); err != nil {
				t.Fatal(err)
			}
			if fingerprint(t, f) != before {
				t.Fatal("not restored")
			}
		})
	}
}

func TestRefusals(t *testing.T) {
	f, disk := image(t)
	before := fingerprint(t, f)
	for _, d := range []int64{0, gib, 8*gib + 1, -16 * gib} {
		if grow(f, disk, d, quiet) == nil {
			t.Fatal("accepted", d)
		}
	}
	if rollback(f, disk) == nil {
		t.Fatal("rollback without a record")
	}
	if fingerprint(t, f) != before {
		t.Fatal("changed")
	}
	if err := grow(f, disk, 16*gib, quiet); err != nil {
		t.Fatal(err)
	}
	// macOS has grown its container: taking the space back would destroy data.
	l, _ := inspect(f)
	sb, _ := at(f, l.Main.First*sector, 4096)
	le.PutUint64(sb[40:], le.Uint64(sb[40:])+1)
	f.WriteAt(sb, l.Main.First*sector)
	if rollback(f, disk) == nil {
		t.Fatal("rolled back a used container")
	}
	// One flipped bit in the table must stop everything.
	g, disk2 := image(t)
	b, _ := at(g, 2*sector+128+32, 1)
	b[0] ^= 8
	g.WriteAt(b, 2*sector+128+32)
	if grow(g, disk2, 16*gib, quiet) == nil {
		t.Fatal("grew a damaged table")
	}
}

// The repository's own read-only checker has to agree with the new layout.
func TestRepositoryInspector(t *testing.T) {
	f, disk := image(t)
	if err := grow(f, disk, 16*gib, quiet); err != nil {
		t.Fatal(err)
	}
	script := `
import sys; sys.path[:0]=["../../storage/resize","../../.."]
import inspect_image as s, struct
from disk_layout import read_at
from zlib import crc32
with open(sys.argv[1],"rb") as f:
    size=f.seek(0,2)
    a=read_at(f,512,92); b=read_at(f,size-512,92)
    for h in (a,b):
        z=bytearray(h); z[16:20]=bytes(4)
        assert crc32(bytes(z))==struct.unpack_from("<I",h,16)[0]
    assert struct.unpack_from("<QQ",a,24)==(1,size//512-1)
print("ok")`
	out, err := exec.Command("python3", "-IBc", script, disk).CombinedOutput()
	if err != nil {
		t.Fatalf("%v %s", err, out)
	}
	io.Discard.Write(out)
}
