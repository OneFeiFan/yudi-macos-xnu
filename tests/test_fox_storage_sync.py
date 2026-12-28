#!/usr/bin/env python3
"""Replay real XnuDisk, patch and xnu.ko handlers with synthetic IOKit and FKI."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
XNU = ROOT / "source/xnulinux"
OUT = ROOT / "out/rec-storage-1228"


def between(src, begin, end):
    start = src.index(begin)
    return src[start:src.index(end, start)]


def production():
    host = (XNU / "xnu-ko/xnu_main.c").read_text()
    patch = (XNU / "xnu-patches/0002-linux64-host-devices.patch").read_text()
    added = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+"))
    driver = (XNU / "kexts/XnuDisk/XnuDisk.cpp").read_text()
    return "\n".join((
        between(host, "if (call == LINUX64_CALL_DISK_RW)", "if (call == LINUX64_CALL_KEYSTORE_RW)"),
        "assert(false); return -1; }",
        between(added, "static long\nlinux64_rw(", "/* The keystore file:"),
        between(added, "long linux64_disk_rw(", "/*\n * A host call:"),
        between(driver, "IOReturn XnuDisk::doAsyncReadWrite", "// Module start/stop"),
    ))


STUBS = r"""
#include <cassert>
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include "linux64_abi.h"

using UInt64 = unsigned long long;
using IOByteCount = UInt64;
using IOReturn = int;
using IOStorageSynchronizeOptions = int;
using IOStorageAttributes = int;
enum { kIOReturnSuccess, kIOReturnIOError, kIOReturnBadArgument, kIODirectionOut };
constexpr UInt64 kBounce = 4096; // one small synthetic piece
static void IOLockLock(int) {}
static void IOLockUnlock(int) {}
static void IOSleep(int) {}
#define IOLog std::printf
struct IOMemoryDescriptor {
    int getDirection() { return kIODirectionOut; }
    int prepare() { return kIOReturnSuccess; }
    void complete() {}
    UInt64 readBytes(UInt64, void *, UInt64 n) { return n; }
    UInt64 writeBytes(UInt64, void *, UInt64) { assert(false); return 0; }
};
struct IOStorageCompletion { int status = -1; UInt64 done = 0; };
namespace IOStorage {
void complete(IOStorageCompletion *c, int r, UInt64 n) { c->status = r; c->done = n; }
}
struct XnuDisk {
    UInt64 fBlockSize = 4096, fBlocks = 1024;
    int fLock = 0;
    uint8_t fBounce[kBounce] = {};
    IOReturn doAsyncReadWrite(IOMemoryDescriptor *, UInt64, UInt64,
                              IOStorageAttributes *, IOStorageCompletion *);
    IOReturn doSynchronize(UInt64, UInt64, IOStorageSynchronizeOptions);
};

static int backing, *dk_file = &backing, linux64_hook = 1;
constexpr long L64_ENXIO = ENXIO;
static unsigned long acct_disk_slot[1];
static int this_slot() { return 0; }
static int sync_error, sync_calls, step;
static bool full;
static long fki_file_sync(int *f) { assert(f == &backing); ++sync_calls; return sync_error; }
static long fki_file_rw(int *f, int write, void *, unsigned long length, UInt64 off) {
    assert(f == &backing && write);
    switch (step++) {
    case 0: assert(off == 8192 && length == 4096); return 4096;
    case 1: assert(off == 12288 && length == 4096); return 768;
    case 2: assert(off == 13056 && length == 3328); return -EINTR;
    case 3: assert(off == 13056 && length == 3328); return full ? -ENOSPC : 3328;
    default: assert(false); return 0;
    }
}
static long linux64_call(enum linux64_call call, void *a1) {
"""
REPLAY = r"""
int main() {
    XnuDisk disk;
    IOMemoryDescriptor data;
    for (int i = 0; i < 2; ++i) {
        full = i;
        step = 0;
        acct_disk_slot[0] = 0;
        IOStorageCompletion c;
        assert(disk.doAsyncReadWrite(&data, 2, 2, nullptr, &c) == kIOReturnSuccess);
        assert(step == 4);
        assert(c.status == (full ? kIOReturnIOError : kIOReturnSuccess));
        assert(c.done == (full ? 4096 : 8192));
        assert(acct_disk_slot[0] == (full ? 4864 : 8192));
    }
    assert(disk.doSynchronize(0,0,0) == kIOReturnSuccess);
    sync_error = -ENOSPC;
    assert(disk.doSynchronize(0,0,0) == kIOReturnIOError);
    sync_error = -EIO;
    assert(disk.doSynchronize(0,0,0) == kIOReturnIOError);
    dk_file = nullptr;
    assert(disk.doSynchronize(0,0,0) == kIOReturnIOError);
    linux64_hook = 0;
    assert(disk.doSynchronize(0,0,0) == kIOReturnIOError);
    assert(sync_calls == 3);
    std::puts("FILE-1 expected synthetic errors propagated via write completion and sync");
}
"""


class DiskSync(unittest.TestCase):
    def test_synthetic_write_and_sync_failures(self):
        OUT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            exe = Path(tmp) / "sync-replay"
            subprocess.run(["c++", "-std=c++20", "-Wall", "-Wextra", "-Werror",
                            "-fno-strict-aliasing", "-I", XNU / "xnu-patches/include",
                            "-x", "c++", "-", "-o", exe], check=True, text=True,
                           input=STUBS + production() + REPLAY, env=dict(os.environ, TMPDIR=tmp))
            subprocess.run([exe], check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
