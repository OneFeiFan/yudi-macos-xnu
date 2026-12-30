// SPDX-License-Identifier: MIT
package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sync"
	"syscall"
	"time"
	"unicode/utf8"
	"unsafe"
)

// One Android folder, addressed by kernel file handles. A handle names an
// inode, so it survives renames made on either side and a restart of this
// service. Each one is authenticated: only objects that were once reached
// through the folder can be opened, never another file on the same disk.
type sharedFolder struct {
	root    int // O_DIRECTORY descriptor of the folder
	rootH   []byte
	rootIno uint64
	key     []byte
	folds   bool  // names differing only in case are the same
	uid     int   // Android's media_rw
	reserve int64 // bytes that stay free for Android

	mu   sync.Mutex
	open map[string]*openFile
}

const (
	atEmptyPath = 0x1000
	atNoFollow  = 0x100
	atRemoveDir = 0x200
	oPath       = 0x200000
	macSize     = 12
	keepOpen    = 128
	idleOpen    = 5 * time.Second
)

func newSharedFolder(dir string, key []byte, uid int, reserve int64) (*sharedFolder, error) {
	if err := os.Mkdir(dir, 0o770); err != nil && !os.IsExist(err) {
		return nil, err
	}
	fd, err := syscall.Open(dir, syscall.O_RDONLY|syscall.O_DIRECTORY|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
	if err != nil {
		return nil, err
	}
	s := &sharedFolder{root: fd, key: key, uid: uid, reserve: reserve, open: map[string]*openFile{}}
	if err = errors.Join(syscall.Fchown(fd, uid, uid), syscall.Fchmod(fd, 0o2770)); err == nil {
		s.rootH, err = s.handle(fd, "")
	}
	var st syscall.Stat_t
	if err == nil {
		err = syscall.Fstat(fd, &st)
	}
	if err != nil {
		syscall.Close(fd)
		return nil, err
	}
	s.rootIno, s.folds = st.Ino, casefold(fd)
	go s.reap()
	return s, nil
}

func errnoOf(e syscall.Errno) error {
	if e != 0 {
		return e
	}
	return nil
}

func (s *sharedFolder) mac(b []byte) []byte {
	h := hmac.New(sha256.New, s.key)
	h.Write(b)
	return h.Sum(nil)[:macSize]
}

type kernelHandle struct {
	size uint32
	kind int32
	data [128]byte
}

// The object called name in dir, or dir itself when name is empty.
func (s *sharedFolder) handle(dir int, name string) ([]byte, error) {
	h := kernelHandle{size: 128}
	var mount int32
	flags := uintptr(0)
	if name == "" {
		flags = atEmptyPath
	}
	p, err := syscall.BytePtrFromString(name)
	if err != nil {
		return nil, err
	}
	_, _, e := syscall.Syscall6(sysNameToHandle, uintptr(dir), uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(&h)),
		uintptr(unsafe.Pointer(&mount)), flags, 0)
	if e != 0 {
		return nil, e
	}
	if h.size+4+macSize > 64 {
		return nil, syscall.EOVERFLOW
	}
	b := binary.LittleEndian.AppendUint32(nil, uint32(h.kind))
	b = append(b, h.data[:h.size]...)
	return append(b, s.mac(b)...), nil
}

func (s *sharedFolder) openHandle(b []byte, flags int) (int, error) {
	n := len(b) - macSize
	if n < 5 || len(b) > 64 || !hmac.Equal(s.mac(b[:n]), b[n:]) {
		return -1, errBadHandle
	}
	h := kernelHandle{size: uint32(n - 4), kind: int32(binary.LittleEndian.Uint32(b))}
	copy(h.data[:], b[4:n])
	fd, _, e := syscall.Syscall(sysOpenByHandle, uintptr(s.root), uintptr(unsafe.Pointer(&h)), uintptr(flags|syscall.O_CLOEXEC))
	if e != 0 {
		return -1, e
	}
	return int(fd), nil
}

var errBadHandle = errors.New("bad handle")

func fstatat(dir int, name string, st *syscall.Stat_t) error {
	p, err := syscall.BytePtrFromString(name)
	if err != nil {
		return err
	}
	_, _, e := syscall.Syscall6(sysFstatat, uintptr(dir), uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(st)), atNoFollow, 0, 0)
	return errnoOf(e)
}

func unlinkat(dir int, name string, flags int) error {
	p, err := syscall.BytePtrFromString(name)
	if err != nil {
		return err
	}
	_, _, e := syscall.Syscall(sysUnlinkat, uintptr(dir), uintptr(unsafe.Pointer(p)), uintptr(flags))
	return errnoOf(e)
}

func symlinkat(target string, dir int, name string) error {
	from, err := syscall.BytePtrFromString(target)
	if err != nil {
		return err
	}
	p, err := syscall.BytePtrFromString(name)
	if err != nil {
		return err
	}
	_, _, e := syscall.Syscall(sysSymlinkat, uintptr(unsafe.Pointer(from)), uintptr(dir), uintptr(unsafe.Pointer(p)))
	return errnoOf(e)
}

// nsec -2 leaves a time alone, -1 sets it to now.
func utimens(fd int, times [2]syscall.Timespec) error {
	for i := range times {
		switch times[i].Nsec {
		case -1:
			times[i].Nsec = 1<<30 - 1
		case -2:
			times[i].Nsec = 1<<30 - 2
		}
	}
	p, err := syscall.BytePtrFromString(procPath(fd))
	if err != nil {
		return err
	}
	_, _, e := syscall.Syscall6(sysUtimensat, ^uintptr(99), uintptr(unsafe.Pointer(p)), uintptr(unsafe.Pointer(&times)), 0, 0, 0)
	return errnoOf(e)
}

func readlink(fd int) ([]byte, error) {
	b, empty := make([]byte, 4096), []byte{0}
	n, _, e := syscall.Syscall6(syscall.SYS_READLINKAT, uintptr(fd), uintptr(unsafe.Pointer(&empty[0])),
		uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)), 0, 0)
	if e != 0 {
		return nil, e
	}
	return b[:n], nil
}

// Android marks its storage case-insensitive, chattr +F.
func casefold(fd int) bool {
	var flags uint64
	_, _, e := syscall.Syscall(syscall.SYS_IOCTL, uintptr(fd), 0x80086601, uintptr(unsafe.Pointer(&flags)))
	return e == 0 && flags&0x40000000 != 0
}

func procPath(fd int) string { return fmt.Sprintf("/proc/self/fd/%d", fd) }

// Names Android's own tools could not show or delete are refused.
func validName(n string) error {
	switch {
	case n == "" || n == "." || n == "..":
		return syscall.EINVAL
	case len(n) > 255:
		return syscall.ENAMETOOLONG
	case !utf8.ValidString(n) || bytes.ContainsAny([]byte(n), "/\x00"):
		return syscall.EINVAL
	}
	return nil
}

// Android's media stack only works with entries owned by media_rw. The owner's
// execute bit is kept so that applications and scripts still run in macOS.
func (s *sharedFolder) adopt(dir int, name string, directory bool, mode uint32) error {
	bits := uint32(0o660)
	if directory {
		bits = 0o2770
	} else if mode&0o111 != 0 {
		bits = 0o770
	}
	return errors.Join(syscall.Fchownat(dir, name, s.uid, s.uid, atNoFollow), syscall.Fchmodat(dir, name, bits, 0))
}

func (s *sharedFolder) space() (total, free int64) {
	var st syscall.Statfs_t
	if syscall.Fstatfs(s.root, &st) != nil {
		return 0, 0
	}
	return int64(st.Blocks) * int64(st.Bsize), max(int64(st.Bavail)*int64(st.Bsize)-s.reserve, 0)
}

// Regular files stay open for a moment, macOS reads and writes in many calls.
type openFile struct {
	fd    int
	write bool
	users int
	used  time.Time
	gone  bool
}

func (s *sharedFolder) acquire(h []byte, write bool) (*openFile, error) {
	k := string(h)
	s.mu.Lock()
	defer s.mu.Unlock()
	if f := s.open[k]; f != nil && (f.write || !write) {
		f.users++
		f.used = time.Now()
		return f, nil
	}
	flags := syscall.O_RDONLY | syscall.O_NONBLOCK
	if write {
		flags = syscall.O_RDWR | syscall.O_NONBLOCK
	}
	fd, err := s.openHandle(h, flags)
	if err != nil {
		return nil, err
	}
	var st syscall.Stat_t
	if err = syscall.Fstat(fd, &st); err == nil && st.Mode&syscall.S_IFMT != syscall.S_IFREG {
		err = syscall.EINVAL
		if st.Mode&syscall.S_IFMT == syscall.S_IFDIR {
			err = syscall.EISDIR
		}
	}
	if err != nil {
		syscall.Close(fd)
		return nil, err
	}
	s.dropLocked(k)
	f := &openFile{fd: fd, write: write, users: 1, used: time.Now()}
	if len(s.open) < keepOpen {
		s.open[k] = f
	} else {
		f.gone = true
	}
	return f, nil
}

func (s *sharedFolder) release(f *openFile) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if f.users--; f.users == 0 && f.gone {
		syscall.Close(f.fd)
	}
}

func (s *sharedFolder) dropLocked(k string) {
	if f := s.open[k]; f != nil {
		delete(s.open, k)
		if f.gone = true; f.users == 0 {
			syscall.Close(f.fd)
		}
	}
}

// Called before an object loses its name, so that its space is freed at once.
func (s *sharedFolder) forget(dir int, name string) {
	if h, err := s.handle(dir, name); err == nil {
		s.mu.Lock()
		s.dropLocked(string(h))
		s.mu.Unlock()
	}
}

func (s *sharedFolder) reap() {
	for range time.Tick(idleOpen / 2) {
		s.mu.Lock()
		for k, f := range s.open {
			if f.users == 0 && time.Since(f.used) > idleOpen {
				s.dropLocked(k)
			}
		}
		s.mu.Unlock()
	}
}

// The key only has to stay the same, so that macOS keeps its handles.
func shareKey(path string) ([]byte, error) {
	if b, err := os.ReadFile(path); err == nil && len(b) == 32 {
		return b, nil
	}
	b := make([]byte, 32)
	f, err := os.Open("/dev/urandom")
	if err != nil {
		return nil, err
	}
	defer f.Close()
	if _, err = f.Read(b); err != nil {
		return nil, err
	}
	return b, errors.Join(os.MkdirAll(filepath.Dir(path), 0o700), writeFile(path, b, 0o600))
}
