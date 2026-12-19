#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Model one serialized FKI slot and three concurrent XnuDrm connections.

Only kernel calls pass through this fixture. Each guest and its renderer use
their own real command ring. One renderer is deliberately killed while the
other two are opening their first data mappings.
"""
import argparse
from contextlib import ExitStack
import errno
import mmap
import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ
import signal
import socket
import struct
import subprocess
import tempfile
import time

HEADER = struct.Struct("<QIIIiQQII")
OPEN, CLOSE, MAP, UNMAP = 1, 2, 4, 5
MAGIC, ALIAS = 0x4D52444E, 0x59414C31
RING, BUFFER = 0x594D325700000000, 0x594D325600000000
RING_BYTES = 33 * 16384


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def check(out, icd, ld):
    with ExitStack() as stack:
        cache = stack.enter_context(tempfile.TemporaryDirectory())
        log = stack.enter_context(tempfile.TemporaryFile())
        fki, service = socket.socketpair(type=socket.SOCK_SEQPACKET)
        stack.enter_context(fki)
        stack.enter_context(service)
        fki.settimeout(10)
        sel = stack.enter_context(DefaultSelector())
        env = dict(os.environ, VK_DRIVER_FILES=str(icd), VK_ICD_FILENAMES=str(icd),
                   YUDI_M2V_TRACE="1", YUDI_M2V_MULTI="1")
        for key in ("XM2V_LOCAL_FD", "YUDI_M2V_LD", "YUDI_M2V_LIB"):
            env.pop(key, None)

        def run(args, fd):
            child = subprocess.Popen(args, env=dict(env, XR_MODEL_FD=str(fd.fileno())),
                                     pass_fds=[fd.fileno()], stderr=log, stdout=subprocess.PIPE)
            fd.close()
            def stop():
                if child.poll() is None:
                    child.kill()
                child.wait()
                child.stdout.close()
            stack.callback(stop)
            return child

        command = [out / "xm2v-model", "libvulkan.so.1", icd, cache]
        if ld:
            env.update(YUDI_M2V_LD=str(ld), YUDI_M2V_LIB=str(out))
            command = [ld, "--library-path", out, *command]
        host = run(command, service)
        seq = 0

        def call(op, owner, a=0, b=0, expected=0):
            nonlocal seq
            seq += 1
            fki.sendall(HEADER.pack(seq, MAGIC, op, owner, 0, a, b, 0, 0))
            packet = fki.recv(256)
            n, magic, kind, client, status, token, _, size, pad = HEADER.unpack_from(packet)
            require((n, magic, kind, status, size, pad) ==
                    (seq, MAGIC, op, expected, len(packet) - HEADER.size, 0), packet)
            require(client and (op == OPEN or client == owner), "wrong client")
            fd = None
            if op == MAP and not status:
                marker, rights, _, _ = socket.recv_fds(fki, 1, 1)
                require(marker == b'Y' and len(rights) == 1 and size == 16, "MAP grant")
                fd, = rights
            return client, token, packet, fd

        broken, *_ = call(OPEN, 0, 1, ALIAS)
        _, ring_token, _, fd = call(MAP, broken, RING, RING_BYTES)
        ring = stack.enter_context(mmap.mmap(fd, RING_BYTES))
        os.close(fd)
        _, data_token, _, fd = call(MAP, broken, BUFFER, 16384)
        data = stack.enter_context(mmap.mmap(fd, 16384))
        os.close(fd)
        data[0], data[-1] = 17, 193
        proc = Path("/proc") / str(host.pid)
        children = proc / "task" / str(host.pid) / "children"
        pid, = children.read_text().split()
        victim = os.pidfd_open(int(pid))
        stack.callback(os.close, victim)

        guests, owners, pending = {}, {}, []
        for sample in ("surface", "release"):
            kernel, user = socket.socketpair(type=socket.SOCK_SEQPACKET)
            stack.enter_context(kernel)
            stack.enter_context(user)
            guests[sample] = run([out / (sample + "-remote"), "-", "-", "-"], user)
            sel.register(kernel, EVENT_READ, sample)

        def respond(peer, packet, fd):
            peer.sendall(packet)
            if fd is not None:
                try:
                    socket.send_fds(peer, [b'Y'], [fd])
                finally:
                    os.close(fd)

        interrupted = False
        while sel.get_map():
            ready = sel.select(15)
            require(ready, "FKI call timeout")
            for key, _ in ready:
                peer, sample = key.fileobj, key.data
                request = peer.recv(256)
                if not request:
                    sel.unregister(peer)
                    continue
                _, magic, op, owner, status, a, b, size, pad = HEADER.unpack(request)
                require((magic, owner, status, size, pad) ==
                        (MAGIC, owners.get(sample, 0), 0, 0, 0), "invalid guest call")
                client, token, packet, fd = call(op, owner, a, b)
                if op == OPEN:
                    require(client != broken and client not in owners.values(), "reused client")
                    owners[sample] = client
                reply = (peer, request[:8] + packet[8:], fd)
                if interrupted or op != MAP or a != BUFFER:
                    respond(*reply)
                    continue
                # Hold these replies so all three rings and data slots are live.
                pending.append(reply)
                if len(pending) < 2:
                    continue
                call(UNMAP, owner, data_token, expected=-errno.ENOENT)
                call(UNMAP, broken, token, expected=-errno.ENOENT)
                ids = children.read_text().split()
                require(host.poll() is None and len(ids) == 3 and pid in ids, "renderer isolation")
                signal.pidfd_send_signal(victim, signal.SIGKILL)
                deadline = time.monotonic() + 3
                while not struct.unpack_from("<I", ring, 16)[0]:
                    require(time.monotonic() < deadline, "orphan ring still running")
                    time.sleep(0.005)
                require((data[0], data[-1]) == (17, 193), "early recycle")
                slots = [p for p in (proc / "fd").iterdir()
                         if os.readlink(p).startswith("/memfd:model-xnu")]
                require(len(slots) == 6, "guest references missing after renderer exit")
                data.close()
                call(UNMAP, broken, data_token)
                ring.close()
                call(UNMAP, broken, ring_token)
                call(CLOSE, broken)
                call(CLOSE, broken, expected=-errno.EBADF)
                interrupted = True
                for item in pending:
                    respond(*item)
        require(interrupted, "concurrency not exercised")
        for sample, guest in guests.items():
            output = guest.communicate(timeout=5)[0]
            require(guest.returncode == 0, sample)
            if sample == "surface":
                require(output.count(b"padding=ok tail=ok") == 2 and b"bgra=0000ffff" in output
                        and b"bgra=ff0000ff" in output, output)
            else:
                require(b"release-before-wait bytes=4096 ok" in output, output)
        fki.close()
        rc = host.wait(timeout=5)
        log.seek(0)
        text = log.read().decode(errors="replace")
        results = re.findall(r"ring session bindings=(\d+) renderer_error=(\d+) client=(\d+)", text)
        require(rc == 1 and sorted(results) == [
            ("0", "1", str(broken)), ("1", "0", str(owners["surface"])),
            ("2", "0", str(owners["release"]))], text)
        require(text.count("slot released token=") == 7 and "model CLOSE failed" not in text, text)
        print("PASS three concurrent rings, foreign UNMAP and stale CLOSE rejected, "
              "one renderer killed, both other clients completed, all 7 slots retired")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("icd", type=Path)
    parser.add_argument("--ld", type=Path, help="test invocation with an explicit ELF interpreter")
    args = parser.parse_args()
    check(args.out.resolve(), args.icd.resolve(strict=True), args.ld)
