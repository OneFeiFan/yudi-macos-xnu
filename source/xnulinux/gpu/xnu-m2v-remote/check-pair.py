#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare direct M2V to two processes with the same host library and Vulkan ICD."""
import argparse
import os
from pathlib import Path
import socket
import struct
import subprocess
import tempfile

def endpoint(proc, sock, args, env, **kw):
    return subprocess.Popen([str(proc), *args], env=dict(env, XM2V_LOCAL_FD=str(sock.fileno())),
                            pass_fds=[sock.fileno()], **kw)

def reject_upstream_v7(out):
    # Upstream v7 uses operation 2 for open, request 1 and a 16-byte payload.
    # It must fail before touching a Vulkan loader or decoding a descriptor.
    host, guest = socket.socketpair()
    with host, guest, tempfile.TemporaryFile() as log:
        proc = endpoint(out / "xm2v-server", host, ["-", "-", "-"], os.environ, stderr=log)
        host.close()
        try:
            guest.settimeout(5)
            guest.sendall(struct.pack("<IIQQQQ", 2, 0, 16, 1, 1, 7))
            data = guest.recv(24, socket.MSG_WAITALL)
            rc = proc.wait(timeout=5)
            log.seek(0)
            if rc != 2 or data != struct.pack("<QQQ", 1, 8, 0) or b"version 7): version" not in log.read():
                raise RuntimeError("upstream v7 handshake did not fail cleanly")
            print("PASS upstream v7 rejected before device creation")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()


def compare(out, loader, icd):
    env = dict(os.environ, VK_ICD_FILENAMES=str(icd), VK_DRIVER_FILES=str(icd))
    env.pop("XM2V_LOCAL_FD", None)
    with tempfile.TemporaryDirectory(prefix="yudi-m2v-") as work:
        args = [str(loader), str(icd), work]
        direct = subprocess.check_output([str(out / "bgra-local"), *args], env=env, timeout=45)
        print("direct:", direct.decode().strip(), flush=True)
        host, guest = socket.socketpair()
        with host, guest, tempfile.TemporaryFile() as diag:
            server = endpoint(out / "xm2v-server", host, args, env, stderr=diag)
            host.close()
            client = None
            try:
                client = endpoint(out / "bgra-remote", guest, args, env, stdout=subprocess.PIPE)
                guest.close()
                data, _ = client.communicate(timeout=45)
                if client.returncode or server.wait(timeout=5):
                    raise RuntimeError("cross-process rendering failed")
                if data != direct or data.count(b"padding=ok") != 2:
                    raise RuntimeError(f"unexpected remote result {data!r}")
                print("paired:", data.decode().strip(), flush=True)
            finally:
                for child in (client, server):
                    if child is not None and child.poll() is None:
                        child.kill()
                        child.wait()
                diag.seek(0)
                output = diag.read().decode(errors="replace")
                if output:
                    print(output, end="")
            if any(s in output for s in ("failed:", "is not an object", "message is shorter")):
                raise RuntimeError("renderer reported a failed command")
        print("PASS two matching BGRA frames, explicit completion, row padding intact")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("icd", type=Path)
    parser.add_argument("--loader", default="libvulkan.so.1")
    a = parser.parse_args()
    reject_upstream_v7(a.out.resolve())
    compare(a.out.resolve(), a.loader, a.icd.resolve(strict=True))
