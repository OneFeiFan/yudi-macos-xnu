#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exercise FKI scatter MAP replies with a real guest view and a model kernel."""
import argparse
from collections import Counter
import ctypes as c
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile

PAGE = 16384
RING = 33 * PAGE
VIDEO = 27_672_576


class View(c.Structure):
    _fields_ = [("base", c.c_void_p), ("token", c.c_uint64)]


def check(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def run(out):
    api = c.CDLL(str(out / "libxnu_m2v_remote.so"))
    ptr = c.POINTER(View)

    def bind(name, result, *args):
        fun = getattr(api, name)
        fun.restype, fun.argtypes = result, args
        return fun

    opened = bind("xr_guest_open", c.c_bool, ptr)
    owner = bind("xr_guest_connection", c.c_uint32)
    mapped = bind("xr_view_map", c.c_bool, c.c_uint32, c.c_uint64, ptr)
    dropped = bind("xr_view_drop", c.c_bool, c.c_uint32, ptr)
    close = bind("xr_guest_close", None, ptr)
    guest, host = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with guest, host, tempfile.TemporaryFile() as log:
        os.environ["XR_TEST_SCATTER"] = "1"
        os.environ["XR_MODEL_FD"] = str(guest.fileno())
        env = dict(os.environ, XR_MODEL_FD=str(host.fileno()), YUDI_M2V_TRACE="1")
        for k in ("YUDI_M2V_LD", "YUDI_M2V_LIB", "YUDI_M2V_MULTI"):
            env.pop(k, None)
        # No device is opened. This drives only OPEN / MAP / UNMAP / CLOSE.
        proc = subprocess.Popen([out / "xm2v-model", "-", "-", "-"], env=env,
                                pass_fds=[host.fileno()], stderr=log)
        host.close()
        ring = View()
        try:
            check(opened(ring) and owner(), "control MAP")
            session = owner()
            expected = [(session, ring.token, RING, "system", RING//4096, 1, "control")]
            data = View()
            check(not mapped(session+1, PAGE, data) and not data.token, "foreign MAP")
            # A data buffer the exact size of a control ring must still scatter.
            for size in (PAGE, VIDEO, RING):
                data = View()
                check(mapped(session, size, data) and data.token != ring.token, f"MAP {size}")
                check(not dropped(session+1, data) and data.token, "foreign UNMAP")
                expected.append((session, data.token, size, "system", size//4096, 1, "data"))
                view = (c.c_ubyte * size).from_address(data.base)
                # Mark both ends of every host page, including the final page.
                for i in range(0, size, 4096):
                    view[i], view[i+4095] = (i//4096) % 251, (i//4096) % 251 + 3
                check(all(view[i] == (i//4096) % 251 and view[i+4095] == (i//4096) % 251 + 3
                          for i in range(0, size, 4096)), "guest logical order")
                del view
                if size != RING:  # also require CLOSE to drop an outstanding data slot
                    check(dropped(session, data) and not data.token, "UNMAP")
                    check(not dropped(session, data), "double UNMAP")
            close(ring)
            check(not owner() and not ring.token, "guest CLOSE")
            check(proc.wait(timeout=6) == 0, "host CLOSE")
            log.seek(0)
            text = log.read().decode(errors="replace")
            rows = re.findall(r"m2v_map client=(\d+) token=(\d+) bytes=(\d+) heap=(\w+) ranges=(\d+) alias=(\d+) role=(\w+)", text)
            results = [(int(o), int(t), int(n), heap, int(r), int(a),role) for o,t,n,heap,r,a,role in rows]
            check(results == expected, f"unexpected backing or layout {results}")
            freed = re.findall(r"slot released token=(\d+) len=(\d+)", text)
            check(Counter((int(t), int(n)) for t,n in freed) ==
                  Counter((t, n) for _,t,n,_,_,_,_ in expected), "slot leak or double release")
            print("PASS scatter MAP 16384/4 and 27672576/6756; 540672/132 CPU ring and same-sized system data;"
                  " session isolation; UNMAP/CLOSE released all 4 slots")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    run(parser.parse_args().out.resolve())
