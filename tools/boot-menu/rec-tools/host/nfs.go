// SPDX-License-Identifier: MIT
package main

import (
	"encoding/binary"
	"errors"
	"hash/fnv"
	"io"
	"net"
	"sync"
	"syscall"
	"time"
)

// NFS version 3 (RFC 1813) with its mount protocol, over one stream. Written
// for a single trusted client that reaches it through a private socket.
const (
	progMount, progNFS = 100005, 100003

	nfsOK          = 0
	nfsPerm        = 1
	nfsNoEnt       = 2
	nfsIO          = 5
	nfsAcces       = 13
	nfsExist       = 17
	nfsNotDir      = 20
	nfsIsDir       = 21
	nfsInval       = 22
	nfsFBig        = 27
	nfsNoSpc       = 28
	nfsROFS        = 30
	nfsNameTooLong = 63
	nfsNotEmpty    = 66
	nfsStale       = 70
	nfsBadHandle   = 10001
	nfsNotSync     = 10002
	nfsNotSupp     = 10004

	maxTransfer = 1 << 20
	maxRecord   = maxTransfer + 4096
	macUID      = 501 // the first account in macOS
	macGID      = 20  // staff
)

type xdr struct {
	b   []byte
	bad bool
}

func (x *xdr) fixed(n int) []byte {
	pad := (4 - n%4) % 4
	if n < 0 || len(x.b) < n+pad {
		x.bad = true
		x.b = nil
		return make([]byte, max(min(n, 64), 0))
	}
	v := x.b[:n]
	x.b = x.b[n+pad:]
	return v
}
func (x *xdr) u32() uint32 { return binary.BigEndian.Uint32(x.fixed(4)) }
func (x *xdr) u64() uint64 { return binary.BigEndian.Uint64(x.fixed(8)) }
func (x *xdr) opaque(limit int) []byte {
	n := x.u32()
	if n > uint32(limit) {
		x.bad = true
		return nil
	}
	return x.fixed(int(n))
}

type out struct{ b []byte }

func (o *out) u32(v ...uint32) {
	for _, n := range v {
		o.b = binary.BigEndian.AppendUint32(o.b, n)
	}
}
func (o *out) u64(v uint64) { o.b = binary.BigEndian.AppendUint64(o.b, v) }
func (o *out) opaque(v []byte) {
	o.u32(uint32(len(v)))
	o.b = append(o.b, v...)
	for len(o.b)%4 != 0 {
		o.b = append(o.b, 0)
	}
}

func status(err error) uint32 {
	var e syscall.Errno
	switch {
	case err == nil:
		return nfsOK
	case errors.Is(err, errBadHandle):
		return nfsBadHandle
	case !errors.As(err, &e):
		return nfsIO
	}
	switch e {
	case syscall.EPERM:
		return nfsPerm
	case syscall.ENOENT:
		return nfsNoEnt
	case syscall.EACCES:
		return nfsAcces
	case syscall.EEXIST:
		return nfsExist
	case syscall.ENOTDIR, syscall.ELOOP:
		return nfsNotDir
	case syscall.EISDIR:
		return nfsIsDir
	case syscall.EINVAL, syscall.EXDEV:
		return nfsInval
	case syscall.EFBIG:
		return nfsFBig
	case syscall.ENOSPC, syscall.EDQUOT:
		return nfsNoSpc
	case syscall.EROFS:
		return nfsROFS
	case syscall.ENAMETOOLONG:
		return nfsNameTooLong
	case syscall.ENOTEMPTY:
		return nfsNotEmpty
	case syscall.ESTALE:
		return nfsStale
	}
	return nfsIO
}

type nfsServer struct {
	fs       *sharedFolder
	verifier uint64 // changes with every start: macOS then resends unsaved writes

	mu     sync.Mutex
	replay map[uint64][]byte // answers to calls that must not run twice
	order  []uint64
}

func newNFS(fs *sharedFolder) *nfsServer {
	return &nfsServer{fs: fs, verifier: uint64(time.Now().UnixNano()), replay: map[uint64][]byte{}}
}

func (s *nfsServer) serve(l net.Listener) error {
	for {
		c, err := l.Accept()
		if err != nil {
			return err
		}
		go s.connection(c)
	}
}

func (s *nfsServer) connection(c net.Conn) {
	defer c.Close()
	var write sync.Mutex
	slots := make(chan struct{}, 24)
	head := make([]byte, 4)
	for {
		var call []byte
		for last := false; !last; {
			if _, err := io.ReadFull(c, head); err != nil {
				return
			}
			n := binary.BigEndian.Uint32(head)
			last = n>>31 == 1
			n &= 1<<31 - 1
			if int(n)+len(call) > maxRecord {
				return
			}
			at := len(call)
			call = append(call, make([]byte, n)...)
			if _, err := io.ReadFull(c, call[at:]); err != nil {
				return
			}
		}
		slots <- struct{}{}
		go func() {
			defer func() { <-slots }()
			r := s.call(call)
			if r == nil {
				return
			}
			binary.BigEndian.PutUint32(r, uint32(len(r)-4)|1<<31)
			write.Lock()
			defer write.Unlock()
			c.SetWriteDeadline(time.Now().Add(2 * time.Minute))
			if _, err := c.Write(r); err != nil {
				c.Close()
			}
		}()
	}
}

// Four bytes are left for the record mark. nil: not an RPC call.
func (s *nfsServer) call(b []byte) []byte {
	x := &xdr{b: b}
	xid, kind := x.u32(), x.u32()
	version, prog, vers, proc := x.u32(), x.u32(), x.u32(), x.u32()
	x.u32()
	x.opaque(400)
	x.u32()
	x.opaque(400)
	if x.bad || kind != 0 {
		return nil
	}
	o := &out{make([]byte, 4, 512)}
	o.u32(xid, 1)
	if version != 2 {
		o.u32(1, 0, 2, 2)
		return o.b
	}
	o.u32(0, 0, 0)
	accept := func(code ...uint32) []byte { o.u32(code...); return o.b }
	switch {
	case prog != progMount && prog != progNFS:
		return accept(1)
	case vers != 3:
		return accept(2, 3, 3)
	}
	mark := len(o.b)
	o.u32(0)
	known := true
	if prog == progMount {
		known = s.mount(proc, x, o)
	} else {
		// Everything that changes a directory may arrive again after a
		// reconnect. Answer it from memory, a second REMOVE would fail.
		once := proc == 2 || proc >= 8 && proc <= 15
		id := fnv.New64a()
		id.Write(b)
		if once {
			s.mu.Lock()
			old := s.replay[id.Sum64()]
			s.mu.Unlock()
			if old != nil {
				return append([]byte(nil), old...)
			}
		}
		known = s.nfs(proc, x, o)
		if once && known && !x.bad {
			s.mu.Lock()
			s.replay[id.Sum64()] = append([]byte(nil), o.b...)
			if s.order = append(s.order, id.Sum64()); len(s.order) > 512 {
				delete(s.replay, s.order[0])
				s.order = s.order[1:]
			}
			s.mu.Unlock()
		}
	}
	if !known || x.bad {
		o.b = o.b[:mark]
		if !known {
			return accept(3)
		}
		return accept(4)
	}
	return o.b
}

func (s *nfsServer) mount(proc uint32, x *xdr, o *out) bool {
	switch proc {
	case 0, 4: // NULL, UMNTALL
	case 1: // MNT
		if p := string(x.opaque(1024)); p != "/" && p != "" {
			o.u32(nfsNoEnt)
			return true
		}
		o.u32(nfsOK)
		o.opaque(s.fs.rootH)
		o.u32(1, 1) // AUTH_SYS
	case 2: // DUMP
		o.u32(0)
	case 3: // UMNT
		x.opaque(1024)
	case 5: // EXPORT
		o.u32(1)
		o.opaque([]byte("/"))
		o.u32(0, 0)
	default:
		return false
	}
	return true
}

func putTime(o *out, t syscall.Timespec) { o.u32(uint32(t.Sec), uint32(t.Nsec)) }

func putAttr(o *out, st *syscall.Stat_t) {
	kind := map[uint32]uint32{syscall.S_IFREG: 1, syscall.S_IFDIR: 2, syscall.S_IFBLK: 3, syscall.S_IFCHR: 4,
		syscall.S_IFLNK: 5, syscall.S_IFSOCK: 6, syscall.S_IFIFO: 7}[st.Mode&syscall.S_IFMT]
	mode := uint32(0o644)
	if st.Mode&0o100 != 0 || kind == 5 {
		mode = 0o755
	}
	o.u32(kind, mode, uint32(st.Nlink), macUID, macGID)
	o.u64(uint64(st.Size))
	o.u64(uint64(st.Blocks) * 512)
	o.u32(0, 0)
	o.u64(0x79756469) // fsid
	o.u64(st.Ino)
	putTime(o, st.Atim)
	putTime(o, st.Mtim)
	putTime(o, st.Ctim)
}

func putPost(o *out, st *syscall.Stat_t) {
	if st == nil {
		o.u32(0)
		return
	}
	o.u32(1)
	putAttr(o, st)
}

func statFD(fd int) *syscall.Stat_t {
	var st syscall.Stat_t
	if fd < 0 || syscall.Fstat(fd, &st) != nil {
		return nil
	}
	return &st
}

// Weak cache consistency: with both sides macOS knows that a change was its
// own and keeps its cached pages and names.
func putWCC(o *out, before, after *syscall.Stat_t) {
	if before == nil {
		o.u32(0)
	} else {
		o.u32(1)
		o.u64(uint64(before.Size))
		putTime(o, before.Mtim)
		putTime(o, before.Ctim)
	}
	putPost(o, after)
}

type newAttr struct {
	mode  *uint32
	size  *uint64
	times [2]syscall.Timespec
	touch bool
}

func (x *xdr) attr() (a newAttr) {
	if x.u32() != 0 {
		m := x.u32()
		a.mode = &m
	}
	for range 2 { // owner and group belong to Android
		if x.u32() != 0 {
			x.u32()
		}
	}
	if x.u32() != 0 {
		n := x.u64()
		a.size = &n
	}
	for i := range a.times {
		a.times[i].Nsec = -2
		switch x.u32() {
		case 1:
			a.times[i].Nsec, a.touch = -1, true
		case 2:
			a.times[i].Sec, a.touch = int64(x.u32()), true
			a.times[i].Nsec = int64(min(x.u32(), 999999999))
		}
	}
	return a
}

// fd may be an O_PATH descriptor.
func (s *nfsServer) change(fd int, a newAttr) error {
	st := statFD(fd)
	if st == nil {
		return syscall.ESTALE
	}
	link := st.Mode&syscall.S_IFMT == syscall.S_IFLNK
	if a.mode != nil && st.Mode&syscall.S_IFMT == syscall.S_IFREG {
		bits := uint32(0o660)
		if *a.mode&0o111 != 0 {
			bits = 0o770
		}
		if err := syscall.Chmod(procPath(fd), bits); err != nil {
			return err
		}
	}
	if a.size != nil {
		if st.Mode&syscall.S_IFMT != syscall.S_IFREG || *a.size > 1<<62 {
			return syscall.EINVAL
		}
		if err := syscall.Truncate(procPath(fd), int64(*a.size)); err != nil {
			return err
		}
	}
	if a.touch && !link {
		return utimens(fd, a.times)
	}
	return nil
}

// dir opens a directory handle and runs f with its descriptor.
func (s *nfsServer) dir(h []byte, f func(fd int) error) (before, after *syscall.Stat_t, err error) {
	fd, err := s.fs.openHandle(h, oPath|syscall.O_DIRECTORY|syscall.O_NOFOLLOW)
	if err != nil {
		return nil, nil, err
	}
	defer syscall.Close(fd)
	before = statFD(fd)
	err = f(fd)
	return before, statFD(fd), err
}

func (s *nfsServer) created(o *out, h []byte, make func(dir int) (string, error)) {
	var obj []byte
	var st syscall.Stat_t
	before, after, err := s.dir(h, func(dir int) error {
		name, err := make(dir)
		if err == nil {
			if obj, err = s.fs.handle(dir, name); err == nil {
				err = fstatat(dir, name, &st)
			}
		}
		return err
	})
	o.u32(status(err))
	if err == nil {
		o.u32(1)
		o.opaque(obj)
		putPost(o, &st)
	}
	putWCC(o, before, after)
}

func (s *nfsServer) nfs(proc uint32, x *xdr, o *out) bool {
	handle := func() []byte { return x.opaque(64) }
	name := func() string { return string(x.opaque(1024)) }
	any := func(h []byte) (int, error) { return s.fs.openHandle(h, oPath|syscall.O_NOFOLLOW) }
	switch proc {
	case 0: // NULL
	case 1: // GETATTR
		fd, err := any(handle())
		if err != nil {
			o.u32(status(err))
			return true
		}
		defer syscall.Close(fd)
		if st := statFD(fd); st != nil && st.Nlink > 0 {
			o.u32(nfsOK)
			putAttr(o, st)
		} else {
			o.u32(nfsStale)
		}
	case 2: // SETATTR
		h, a := handle(), x.attr()
		var guard *syscall.Timespec
		if x.u32() != 0 {
			guard = &syscall.Timespec{Sec: int64(x.u32()), Nsec: int64(x.u32())}
		}
		if x.bad {
			return true
		}
		fd, err := any(h)
		if err != nil {
			o.u32(status(err))
			putWCC(o, nil, nil)
			return true
		}
		defer syscall.Close(fd)
		before := statFD(fd)
		if guard != nil && before != nil && (uint32(guard.Sec) != uint32(before.Ctim.Sec) || guard.Nsec != before.Ctim.Nsec) {
			o.u32(nfsNotSync)
		} else {
			o.u32(status(s.change(fd, a)))
		}
		putWCC(o, before, statFD(fd))
	case 3: // LOOKUP
		h, n := handle(), name()
		var obj []byte
		var st syscall.Stat_t
		_, after, err := s.dir(h, func(dir int) error {
			if n == ".." {
				if d := statFD(dir); d != nil && d.Ino == s.fs.rootIno {
					n = "."
				}
			}
			if n != "." && n != ".." {
				if err := validName(n); err != nil {
					return syscall.ENOENT
				}
			}
			err := fstatat(dir, n, &st)
			if err == nil {
				obj, err = s.fs.handle(dir, n)
			}
			return err
		})
		o.u32(status(err))
		if err == nil {
			o.opaque(obj)
			putPost(o, &st)
		}
		putPost(o, after)
	case 4: // ACCESS
		h, want := handle(), x.u32()
		fd, err := any(h)
		if err != nil {
			o.u32(status(err), 0)
			return true
		}
		defer syscall.Close(fd)
		st := statFD(fd)
		if st != nil && st.Mode&syscall.S_IFMT == syscall.S_IFREG && st.Mode&0o100 == 0 {
			want &^= 0x20 // EXECUTE
		}
		o.u32(nfsOK)
		putPost(o, st)
		o.u32(want & 0x3f)
	case 5: // READLINK
		fd, err := any(handle())
		if err != nil {
			o.u32(status(err), 0)
			return true
		}
		defer syscall.Close(fd)
		b, err := readlink(fd)
		o.u32(status(err))
		putPost(o, statFD(fd))
		if err == nil {
			o.opaque(b)
		}
	case 6: // READ
		h, at, n := handle(), x.u64(), x.u32()
		f, err := s.fs.acquire(h, false)
		if err != nil || at > 1<<62 {
			if err == nil {
				s.fs.release(f)
				err = syscall.EINVAL
			}
			o.u32(status(err), 0)
			return true
		}
		defer s.fs.release(f)
		b := make([]byte, min(n, maxTransfer))
		got := 0
		for got < len(b) {
			r, e := syscall.Pread(f.fd, b[got:], int64(at)+int64(got))
			if e == syscall.EINTR {
				continue
			}
			if err = e; r <= 0 || err != nil {
				break
			}
			got += r
		}
		st := statFD(f.fd)
		if err != nil && got == 0 {
			o.u32(status(err))
			putPost(o, st)
			return true
		}
		o.u32(nfsOK)
		putPost(o, st)
		end := uint32(0)
		if st == nil || int64(at)+int64(got) >= st.Size {
			end = 1
		}
		o.u32(uint32(got), end)
		o.opaque(b[:got])
	case 7: // WRITE
		h, at := handle(), x.u64()
		x.u32()
		stable := x.u32()
		data := x.opaque(maxTransfer)
		if x.bad {
			return true
		}
		if _, free := s.fs.space(); free < int64(len(data)) {
			o.u32(nfsNoSpc)
			putWCC(o, nil, nil)
			return true
		}
		f, err := s.fs.acquire(h, true)
		if err != nil {
			o.u32(status(err))
			putWCC(o, nil, nil)
			return true
		}
		defer s.fs.release(f)
		before := statFD(f.fd)
		done := 0
		if at > 1<<62 {
			err = syscall.EFBIG
		}
		for done < len(data) && err == nil {
			w, e := syscall.Pwrite(f.fd, data[done:], int64(at)+int64(done))
			if e == syscall.EINTR {
				continue
			}
			if err = e; err == nil {
				done += w
			}
		}
		if err == nil && stable != 0 {
			err = syscall.Fdatasync(f.fd)
		}
		o.u32(status(err))
		putWCC(o, before, statFD(f.fd))
		if err == nil {
			o.u32(uint32(done), min(stable, 2))
			o.u64(s.verifier)
		}
	case 8: // CREATE
		h, n, how := handle(), name(), x.u32()
		var a newAttr
		var verifier uint64
		if how == 2 {
			verifier = x.u64()
		} else {
			a = x.attr()
		}
		if x.bad || how > 2 {
			x.bad = true
			return true
		}
		s.created(o, h, func(dir int) (string, error) { return n, s.create(dir, n, how, a, verifier) })
	case 9: // MKDIR
		h, n := handle(), name()
		x.attr()
		if x.bad {
			return true
		}
		s.created(o, h, func(dir int) (string, error) {
			err := validName(n)
			if err == nil {
				if err = syscall.Mkdirat(dir, n, 0o770); err == nil {
					err = s.fs.adopt(dir, n, true, 0)
				}
			}
			return n, err
		})
	case 10: // SYMLINK
		h, n := handle(), name()
		x.attr()
		target := string(x.opaque(4096))
		if x.bad {
			return true
		}
		s.created(o, h, func(dir int) (string, error) {
			err := validName(n)
			if err == nil {
				if err = symlinkat(target, dir, n); err == nil {
					err = syscall.Fchownat(dir, n, s.fs.uid, s.fs.uid, atNoFollow)
				}
			}
			return n, err
		})
	case 11: // MKNOD
		o.u32(nfsNotSupp)
		putWCC(o, nil, nil)
		x.b = nil
	case 12, 13: // REMOVE, RMDIR
		h, n := handle(), name()
		if x.bad {
			return true
		}
		before, after, err := s.dir(h, func(dir int) error {
			if err := validName(n); err != nil {
				return err
			}
			if proc == 13 {
				return unlinkat(dir, n, atRemoveDir)
			}
			s.fs.forget(dir, n)
			return unlinkat(dir, n, 0)
		})
		o.u32(status(err))
		putWCC(o, before, after)
	case 14: // RENAME
		from, a, to, b := handle(), name(), handle(), name()
		if x.bad {
			return true
		}
		var before2, after2 *syscall.Stat_t
		before, after, err := s.dir(from, func(src int) (err error) {
			before2, after2, err = s.dir(to, func(dst int) error {
				if err := errors.Join(validName(a), validName(b)); err != nil {
					return syscall.EINVAL
				}
				s.fs.forget(dst, b)
				return syscall.Renameat(src, a, dst, b)
			})
			return err
		})
		o.u32(status(err))
		putWCC(o, before, after)
		putWCC(o, before2, after2)
	case 15: // LINK
		handle()
		handle()
		name()
		o.u32(nfsNotSupp, 0)
		putWCC(o, nil, nil)
	case 16, 17: // READDIR, READDIRPLUS
		s.list(proc == 17, x, o)
	case 18: // FSSTAT
		handle()
		total, free := s.fs.space()
		o.u32(nfsOK)
		putPost(o, statFD(s.fs.root))
		for _, v := range []int64{total, free, free, 1 << 24, 1 << 23, 1 << 23} {
			o.u64(uint64(v))
		}
		o.u32(0)
	case 19: // FSINFO
		handle()
		o.u32(nfsOK)
		putPost(o, statFD(s.fs.root))
		o.u32(maxTransfer, 1<<17, 4096, maxTransfer, 1<<17, 4096, 1<<15)
		o.u64(1 << 43)
		o.u32(0, 1, 0x1a) // times to the nanosecond, symbolic links, settable times
	case 20: // PATHCONF
		handle()
		o.u32(nfsOK)
		putPost(o, statFD(s.fs.root))
		folds := uint32(0)
		if s.fs.folds {
			folds = 1
		}
		o.u32(1, 255, 1, 1, folds, 1)
	case 21: // COMMIT
		h := handle()
		x.u64()
		x.u32()
		f, err := s.fs.acquire(h, true)
		if err != nil {
			o.u32(status(err))
			putWCC(o, nil, nil)
			return true
		}
		defer s.fs.release(f)
		st := statFD(f.fd)
		err = syscall.Fdatasync(f.fd)
		o.u32(status(err))
		putWCC(o, st, statFD(f.fd))
		if err == nil {
			o.u64(s.verifier)
		}
	default:
		return false
	}
	return true
}

func (s *nfsServer) create(dir int, n string, how uint32, a newAttr, verifier uint64) error {
	if err := validName(n); err != nil {
		return err
	}
	if _, free := s.fs.space(); free == 0 {
		return syscall.ENOSPC
	}
	// The proof of an exclusive create is kept in the times until the client
	// sets the real ones, so that a repeated call recognises its own file.
	stamp := [2]syscall.Timespec{{Sec: int64(verifier >> 32 & 0x7fffffff)}, {Sec: int64(verifier & 0x7fffffff)}}
	flags := syscall.O_CREAT | syscall.O_EXCL | syscall.O_RDWR | syscall.O_NOFOLLOW | syscall.O_CLOEXEC
	fd, err := syscall.Openat(dir, n, flags, 0o660)
	fresh := err == nil
	if err == syscall.EEXIST && how != 1 {
		var st syscall.Stat_t
		if err = fstatat(dir, n, &st); err != nil {
			return err
		}
		if st.Mode&syscall.S_IFMT != syscall.S_IFREG {
			return syscall.EEXIST
		}
		if how == 2 {
			if st.Atim.Sec == stamp[0].Sec && st.Mtim.Sec == stamp[1].Sec {
				return nil
			}
			return syscall.EEXIST
		}
		fd, err = syscall.Openat(dir, n, syscall.O_RDWR|syscall.O_NOFOLLOW|syscall.O_CLOEXEC, 0)
	}
	if err != nil {
		return err
	}
	defer syscall.Close(fd)
	if fresh {
		mode := uint32(0)
		if a.mode != nil {
			mode = *a.mode
		}
		if err = s.fs.adopt(dir, n, false, mode); err != nil {
			return err
		}
		a.mode = nil
	}
	if how == 2 {
		return utimens(fd, stamp)
	}
	return s.change(fd, a)
}

// Cookies are the kernel's own directory offsets, valid across restarts.
func (s *nfsServer) list(plus bool, x *xdr, o *out) {
	h, cookie := x.opaque(64), x.u64()
	x.u64()
	limit := int(x.u32())
	names := limit
	if plus {
		names = limit
		limit = int(x.u32())
	}
	limit, names = min(max(limit, 1024), maxTransfer), max(names, 1024)
	if x.bad {
		return
	}
	fd, err := s.fs.openHandle(h, syscall.O_RDONLY|syscall.O_DIRECTORY)
	if err == nil {
		defer syscall.Close(fd)
		if cookie != 0 {
			_, err = syscall.Seek(fd, int64(cookie), io.SeekStart)
		}
	}
	if err != nil {
		o.u32(status(err), 0)
		return
	}
	start := len(o.b)
	o.u32(nfsOK)
	putPost(o, statFD(fd))
	o.u64(0)
	buf := make([]byte, 32<<10)
	used, end := 0, false
	for full := false; !full && !end; {
		n, err := syscall.Getdents(fd, buf)
		if err != nil {
			o.b = o.b[:start]
			o.u32(status(err), 0)
			return
		}
		end = n <= 0
		for b := buf[:max(n, 0)]; len(b) > 0; {
			ino, next := binary.LittleEndian.Uint64(b), binary.LittleEndian.Uint64(b[8:])
			size := int(binary.LittleEndian.Uint16(b[16:]))
			raw := b[19:size]
			for i, c := range raw {
				if c == 0 {
					raw = raw[:i]
					break
				}
			}
			b = b[size:]
			name := string(raw)
			if name == ".." && statIno(fd) == s.fs.rootIno {
				ino = s.fs.rootIno
			}
			e := &out{}
			e.u32(1)
			e.u64(ino)
			e.opaque(raw)
			e.u64(next)
			used += len(e.b)
			if plus {
				var st syscall.Stat_t
				if name == ".." || fstatat(fd, name, &st) != nil {
					e.u32(0, 0)
				} else if obj, err := s.fs.handle(fd, name); err != nil {
					putPost(e, &st)
					e.u32(0)
				} else {
					putPost(e, &st)
					e.u32(1)
					e.opaque(obj)
				}
			}
			if len(o.b)-start+len(e.b)+8 > limit || used > names {
				full = true
				break
			}
			o.b = append(o.b, e.b...)
		}
	}
	done := uint32(0)
	if end {
		done = 1
	}
	o.u32(0, done)
}

func statIno(fd int) uint64 {
	if st := statFD(fd); st != nil {
		return st.Ino
	}
	return 0
}
