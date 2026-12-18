#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""The v3 endpoints must never receive an fd over the command stream."""
import argparse
import os
from pathlib import Path
import socket
import struct
import subprocess
from contextlib import contextmanager

V2 = 0x59440002
V3 = 0x59440003

@contextmanager
def peer(exe):
    channel, child = socket.socketpair()
    kernel, model = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with channel, child, kernel, model:
        channel.settimeout(4)
        env = dict(os.environ, XM2V_LOCAL_FD=str(child.fileno()), XR_MODEL_FD=str(model.fileno()))
        proc = subprocess.Popen([exe, "-", "-", "-"], env=env, stderr=subprocess.PIPE,
                                pass_fds=(child.fileno(), model.fileno()))
        child.close()
        model.close()
        try:
            yield channel, proc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stderr.close()


def verify(out):
    with peer(out / "xm2v-server") as (sock, host):
        sock.sendall(struct.pack("<IIQQQQ", 2, 0, 16, 1, 1, V2))
        if (sock.recv(24, socket.MSG_WAITALL) != struct.pack("<QQQ", 1, 8, 0) or
                host.wait(timeout=4) != 2 or b"): version" not in host.stderr.read()):
            raise RuntimeError("v3 host did not refuse v2 before opening the device")
    with peer(out / "surface-remote") as (sock, client):
        if sock.recv(40, socket.MSG_WAITALL) != struct.pack("<IIQQQQ", 2, 0, 16, 1, 1, V3):
            raise RuntimeError("unexpected version or open operation")
        # Deliberately leave the channel open. Waiting for ancillary data hangs here.
        sock.sendall(struct.pack("<QQ", 1, (1 << 64) - 1))
        if client.wait(timeout=4) != 1 or b"renderer is gone" not in client.stderr.read():
            raise RuntimeError("client accepted a Linux descriptor reply")
    print("PASS v3 rejects v2 and fd replies without waiting for ancillary data")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    verify(parser.parse_args().out.resolve())
