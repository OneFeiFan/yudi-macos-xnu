#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stop only the isolated test renderer while the model guest holds a buffer."""
import argparse
import ctypes as c
import os
from pathlib import Path
import signal
import socket
import subprocess
import tempfile
import time


def check(out, icd):
    api = c.CDLL(str(out / "libxnu_m2v_remote.so"))
    ptr = c.c_void_p

    def bind(symbol, result, *args):
        fn = getattr(api, 'xm2v_' + symbol)
        fn.argtypes, fn.restype = args, result
        return fn

    opened = bind("device_open", ptr, c.c_char_p, c.c_char_p, c.c_char_p)
    allocate = bind("buffer_new", ptr, ptr, c.c_uint64, c.c_uint64, ptr)
    mapped = bind("buffer_contents", ptr, ptr)
    address = bind("buffer_gpu_address", c.c_uint64, ptr)
    generation = bind("device_recovery_generation", c.c_uint64, ptr)
    release = bind("buffer_release", None, ptr)
    close = bind("device_release", None, ptr)
    name = bind("device_name", c.c_size_t, ptr, ptr, c.c_size_t)
    guest, service = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with guest, service, tempfile.TemporaryDirectory() as cache, tempfile.TemporaryFile() as log:
        args = ["libvulkan.so.1", str(icd), cache]
        env = dict(os.environ, XR_MODEL_FD=str(service.fileno()), VK_DRIVER_FILES=str(icd),
                   VK_ICD_FILENAMES=str(icd), YUDI_M2V_TRACE="1")
        env.pop("XM2V_LOCAL_FD", None)
        os.environ.pop("XM2V_LOCAL_FD", None)
        os.environ["XR_MODEL_FD"] = str(guest.fileno())
        parent = subprocess.Popen([out / "xm2v-model", *args], env=env,
                                  pass_fds=[service.fileno()], stderr=log)
        service.close()
        proc = Path("/proc") / str(parent.pid)

        def slots():
            return sum(os.readlink(path).startswith("/memfd:model-xnu") for path in (proc / "fd").iterdir())

        try:
            dev = opened(*map(os.fsencode, args))
            buf = allocate(dev, 16384, 0, None)
            if not dev or not buf or not mapped(buf) or slots() != 2:
                raise RuntimeError("control and data mappings required")
            page = (c.c_ubyte * 16384).from_address(mapped(buf))
            page[0], page[-1] = 17, 193
            children = proc / "task" / str(parent.pid) / "children"
            child, = children.read_text().split()
            # Pin the PID and verify parentage again before signalling.
            fd = os.pidfd_open(int(child))
            try:
                if parent.poll() is not None or children.read_text().split() != [child]:
                    raise RuntimeError("not the renderer of this test")
                signal.pidfd_send_signal(fd, signal.SIGKILL)
            finally:
                os.close(fd)
            reply = c.create_string_buffer(512)
            start = time.monotonic()
            # The first address request must cross the ring. Name and
            # recovery generation normally do not need a host round trip.
            if address(buf) or time.monotonic() - start > 3:
                raise RuntimeError("renderer loss did not wake a pending query")
            if name(dev, reply, len(reply)) or generation(dev) != 2**64 - 1:
                raise RuntimeError("stale device metadata after peer loss")
            if slots() != 2 or (page[0], page[-1]) != (17, 193):
                raise RuntimeError("guest pages recycled before unmap")
            release(buf)
            if slots() != 1:
                raise RuntimeError("the data slot survived UNMAP")
            close(dev)
            rc = parent.wait(timeout=5)
            log.seek(0)
            text = log.read().decode(errors="replace")
            if (rc != 1 or "bindings=1 renderer_error=1" not in text
                    or text.count("slot released token=") != 2):
                raise RuntimeError(text)
            print("PASS renderer exit woke query, both slots held, data dropped on UNMAP, ring on CLOSE")
        finally:
            if parent.poll() is None:
                parent.kill()
                parent.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("icd", type=Path)
    opts = parser.parse_args()
    check(opts.out.resolve(), opts.icd.resolve(strict=True))
