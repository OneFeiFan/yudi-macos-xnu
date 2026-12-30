// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"hash/crc32"
	"io"
	"os"
	"path/filepath"
	"syscall"
)

// Grow the macOS image in place. Only the partition table and new space at
// the end are written: Recovery is copied to the new end, so the old copy,
// the old backup table and all APFS data stay where they were until macOS
// itself grows into the gap. Until then rollback restores the exact file.
const (
	sector  = 512
	gib     = int64(1) << 30
	front   = 34 * sector // protective MBR, header, 128 entries
	back    = 33 * sector // entries, header
	minGrow = 8 * gib     // must exceed Recovery, so the copies never overlap
)

var (
	guidISC      = guid("69646961-6700-11AA-AA11-00306543ECAC")
	guidAPFS     = guid("7C3457EF-0000-11AA-AA11-00306543ECAC")
	guidRecovery = guid("52637672-7900-11AA-AA11-00306543ECAC")
	le           = binary.LittleEndian
)

func guid(s string) [16]byte {
	var a uint32
	var b, c, d uint16
	var e uint64
	fmt.Sscanf(s, "%08X-%04X-%04X-%04X-%012X", &a, &b, &c, &d, &e)
	var g [16]byte
	le.PutUint32(g[0:], a)
	le.PutUint16(g[4:], b)
	le.PutUint16(g[6:], c)
	binary.BigEndian.PutUint16(g[8:], d)
	var t [8]byte
	binary.BigEndian.PutUint64(t[:], e)
	copy(g[10:], t[2:])
	return g
}

type extent struct{ First, Last int64 } // LBA, inclusive

func (e extent) bytes() int64 { return (e.Last - e.First + 1) * sector }

type layout struct {
	Size     int64  `json:"size"`
	Main     extent `json:"main"`
	Recovery extent `json:"recovery"`
	APFS     int64  `json:"apfs"` // bytes claimed by the main container
	front    []byte
	back     []byte
}

func at(f *os.File, off, n int64) ([]byte, error) {
	b := make([]byte, n)
	_, err := f.ReadAt(b, off)
	return b, err
}

func headerOK(h, entries []byte, here, other, table int64) bool {
	c := bytes.Clone(h[:92])
	le.PutUint32(c[16:], 0)
	return string(h[:8]) == "EFI PART" && le.Uint32(h[12:]) == 92 && le.Uint32(h[16:]) == crc32.ChecksumIEEE(c) &&
		int64(le.Uint64(h[24:])) == here && int64(le.Uint64(h[32:])) == other && int64(le.Uint64(h[72:])) == table &&
		le.Uint32(h[80:]) == 128 && le.Uint32(h[84:]) == 128 && le.Uint32(h[88:]) == crc32.ChecksumIEEE(entries)
}

func container(f *os.File, start int64) (int64, error) {
	b, err := at(f, start*sector, 4096)
	if err != nil {
		return 0, err
	}
	if string(b[32:36]) != "NXSB" || le.Uint32(b[36:]) != 4096 {
		return 0, errors.New("分区里没有识别到 APFS 容器")
	}
	return int64(le.Uint64(b[40:])) * 4096, nil
}

func inspect(f *os.File) (*layout, error) {
	st, err := f.Stat()
	if err != nil {
		return nil, err
	}
	bad := errors.New("分区表和预期不符，没有改动")
	l := &layout{Size: st.Size()}
	n := l.Size / sector
	if !st.Mode().IsRegular() || l.Size%sector != 0 || n < 4096 {
		return nil, bad
	}
	if l.front, err = at(f, 0, front); err != nil {
		return nil, err
	}
	if l.back, err = at(f, l.Size-back, back); err != nil {
		return nil, err
	}
	table := l.front[2*sector:]
	if l.front[510] != 0x55 || l.front[511] != 0xaa || l.front[450] != 0xee ||
		!headerOK(l.front[sector:], table, 1, n-1, 2) || !headerOK(l.back[32*sector:], l.back[:32*sector], n-1, 1, n-33) ||
		!bytes.Equal(table, l.back[:32*sector]) {
		return nil, bad
	}
	var parts [3]extent
	for i := range 128 {
		e := table[i*128 : i*128+128]
		used := !bytes.Equal(e[:16], make([]byte, 16))
		if used != (i < 3) {
			return nil, bad
		}
		if used {
			if !bytes.Equal(e[:16], [][]byte{guidISC[:], guidAPFS[:], guidRecovery[:]}[i]) {
				return nil, bad
			}
			parts[i] = extent{int64(le.Uint64(e[32:])), int64(le.Uint64(e[40:]))}
		}
	}
	if parts[0].First < 34 || parts[0].Last >= parts[1].First || parts[1].Last >= parts[2].First ||
		parts[2].Last > n-34 || parts[2].Last < parts[2].First || parts[1].First%8 != 0 {
		return nil, bad
	}
	l.Main, l.Recovery = parts[1], parts[2]
	if l.APFS, err = container(f, l.Main.First); err != nil {
		return nil, err
	}
	if l.APFS > l.Main.bytes() {
		return nil, bad
	}
	return l, nil
}

// New tables for a file that is delta bytes longer, with Recovery moved by delta.
func (l *layout) moved(delta int64) (head, tail []byte) {
	n := (l.Size + delta) / sector
	head, tail = bytes.Clone(l.front), bytes.Clone(l.back)
	le.PutUint32(head[446+12:], uint32(min(n-1, 0xffffffff)))
	table := head[2*sector:]
	e := table[2*128:]
	le.PutUint64(e[32:], uint64(l.Recovery.First+delta/sector))
	le.PutUint64(e[40:], uint64(l.Recovery.Last+delta/sector))
	copy(tail, table)
	seal := func(h []byte, here, other, entries int64) {
		le.PutUint64(h[24:], uint64(here))
		le.PutUint64(h[32:], uint64(other))
		le.PutUint64(h[48:], uint64(n-34))
		le.PutUint64(h[72:], uint64(entries))
		le.PutUint32(h[88:], crc32.ChecksumIEEE(table))
		le.PutUint32(h[16:], 0)
		le.PutUint32(h[16:], crc32.ChecksumIEEE(h[:92]))
	}
	seal(head[sector:2*sector], 1, n-1, 2)
	seal(tail[32*sector:], n-1, 1, n-33)
	return head, tail
}

// The target was just added to the file, so it already reads as zero. Leave
// empty blocks as holes instead of writing them.
func copySparse(f *os.File, to, from, size int64) error {
	b, zero := make([]byte, 1<<20), make([]byte, 1<<20)
	for done := int64(0); done < size; {
		n := min(size-done, int64(len(b)))
		if _, err := f.ReadAt(b[:n], from+done); err != nil {
			return err
		}
		if !bytes.Equal(b[:n], zero[:n]) {
			if _, err := f.WriteAt(b[:n], to+done); err != nil {
				return err
			}
		}
		done += n
	}
	return nil
}

func digest(f *os.File, off, n int64) ([]byte, error) {
	h := sha256.New()
	_, err := io.Copy(h, io.NewSectionReader(f, off, n))
	return h.Sum(nil), err
}

type journal struct {
	Before layout `json:"before"`
	Delta  int64  `json:"delta"`
	Inode  uint64 `json:"inode"`
	Front  []byte `json:"front"`
}

func journalPath(disk string) string { return disk + ".yudi/grow.json" }

func inode(f *os.File) uint64 {
	if st, err := f.Stat(); err == nil {
		return st.Sys().(*syscall.Stat_t).Ino
	}
	return 0
}

// step lets the tests cut the power between any two writes.
func grow(f *os.File, disk string, delta int64, step func(string) error) error {
	l, err := inspect(f)
	if err != nil {
		return err
	}
	if l.Main.Last+1 != l.Recovery.First {
		return errors.New("系统分区后面已有未使用空间，请先在 macOS 里完成上次扩容")
	}
	if delta < minGrow || delta%gib != 0 || delta <= l.Recovery.bytes() {
		return fmt.Errorf("每次至少增加 %d GB", minGrow/gib)
	}
	head, tail := l.moved(delta)
	j, err := json.Marshal(journal{*l, delta, inode(f), l.front})
	if err != nil {
		return err
	}
	if err = writeFile(journalPath(disk), j, 0o600); err != nil {
		return err
	}
	fail := func(err error) error {
		if e := f.Truncate(l.Size); e != nil {
			return errors.Join(err, e)
		}
		f.Sync()
		os.Remove(journalPath(disk))
		return err
	}
	if err = step("journal"); err != nil {
		return err
	}
	if err = f.Truncate(l.Size + delta); err != nil {
		return fail(err)
	}
	from, to, size := l.Recovery.First*sector, l.Recovery.First*sector+delta, l.Recovery.bytes()
	if err = step("extended"); err != nil {
		return err
	}
	if err = copySparse(f, to, from, size); err == nil {
		_, err = f.WriteAt(tail, l.Size+delta-back)
	}
	if err == nil {
		err = f.Sync()
	}
	if err != nil {
		return fail(err)
	}
	a, err := digest(f, from, size)
	if err != nil {
		return fail(err)
	}
	b, err := digest(f, to, size)
	if err != nil || !bytes.Equal(a, b) {
		return fail(errors.Join(errors.New("恢复分区复制校验不一致"), err))
	}
	if err = step("copied"); err != nil {
		return err
	}
	// The commit. Entries first, then the header that vouches for them. A torn
	// write leaves a valid backup table at the new end, which is what we want.
	if _, err = f.WriteAt(head[2*sector:], 2*sector); err == nil {
		if err = step("entries"); err != nil {
			return err
		}
		_, err = f.WriteAt(head[:2*sector], 0)
	}
	if err == nil {
		err = f.Sync()
	}
	if err != nil {
		return err
	}
	now, err := inspect(f)
	if err != nil {
		return err
	}
	if now.Size != l.Size+delta || now.Main != l.Main || now.APFS != l.APFS || now.Recovery.First*sector != to {
		return errors.New("写入后的布局不符")
	}
	return step("done")
}

// Finish or undo whatever an interrupted grow left behind, or take back a
// completed one that macOS has not used yet.
func rollback(f *os.File, disk string) error {
	b, err := os.ReadFile(journalPath(disk))
	if err != nil {
		return errors.New("没有可以撤销的扩容记录")
	}
	var j journal
	if err = json.Unmarshal(b, &j); err != nil {
		return err
	}
	if j.Inode != inode(f) || len(j.Front) != front || j.Before.Size < minGrow/8 {
		return errors.New("扩容记录不属于这个磁盘")
	}
	used, err := container(f, j.Before.Main.First)
	if err != nil {
		return err
	}
	if used != j.Before.APFS {
		return errors.New("macOS 已经使用了新空间，不能再缩回")
	}
	st, err := f.Stat()
	if err != nil {
		return err
	}
	if st.Size() < j.Before.Size {
		return errors.New("磁盘比原来还小，未处理")
	}
	if _, err = f.WriteAt(j.Front, 0); err == nil {
		if err = f.Sync(); err == nil {
			if err = f.Truncate(j.Before.Size); err == nil {
				err = f.Sync()
			}
		}
	}
	if err != nil {
		return err
	}
	now, err := inspect(f)
	if err != nil {
		return err
	}
	if now.Size != j.Before.Size || now.Main != j.Before.Main || now.Recovery != j.Before.Recovery {
		return errors.New("撤销后的布局不符")
	}
	return os.Remove(journalPath(disk))
}

func gb(n int64) string { return fmt.Sprintf("%.1f GB", float64(n)/float64(gib)) }

func diskMain(args []string) error {
	if len(args) == 0 {
		return errors.New("用法：disk plan|grow|rollback --disk 文件 [--add-gib N]")
	}
	fs := flag.NewFlagSet("disk", flag.ContinueOnError)
	disk := fs.String("disk", "", "")
	add := fs.Int64("add-gib", 0, "")
	if err := fs.Parse(args[1:]); err != nil {
		return err
	}
	f, err := os.OpenFile(*disk, os.O_RDWR|syscall.O_NOFOLLOW, 0)
	if err != nil {
		return err
	}
	defer f.Close()
	if syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		return errors.New("磁盘正在使用")
	}
	var fsinfo syscall.Statfs_t
	if err = syscall.Fstatfs(int(f.Fd()), &fsinfo); err != nil {
		return err
	}
	free := int64(fsinfo.Bavail) * int64(fsinfo.Bsize)
	switch args[0] {
	case "plan":
		l, err := inspect(f)
		if err != nil {
			return err
		}
		fmt.Printf("镜像大小：%s\n系统容器：%s\n可扩展空间：%s\n平板剩余：%s\n", gb(l.Size), gb(l.APFS), gb(l.Main.bytes()-l.APFS+(l.Recovery.First-l.Main.Last-1)*sector), gb(free))
		return nil
	case "grow":
		// The image stays sparse. Keep room for the promise and for Android.
		if delta := *add * gib; free < delta+20*gib {
			return fmt.Errorf("平板剩余 %s，扩容后须至少留 20 GB", gb(free))
		}
		if err = grow(f, *disk, *add*gib, func(string) error { return nil }); err != nil {
			return err
		}
		fmt.Printf("镜像已增加 %d GB\n", *add)
		return nil
	case "rollback":
		if err = rollback(f, *disk); err == nil {
			fmt.Println("已恢复原来的大小")
		}
		return err
	}
	return errors.New("未知操作 " + filepath.Base(args[0]))
}
