#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Validate local capability results and count actual replies on a v4 ring."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import ctypes as c
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile


def check(out, icd, mirror):
    api = c.CDLL(str(out / "libxnu_m2v_remote.so"))
    ptr, u64 = c.c_void_p, c.c_uint64

    def bind(name, result, *args):
        fn = getattr(api, "xm2v_" + name)
        fn.argtypes, fn.restype = args, result
        return fn

    opened = bind("device_open", ptr, c.c_char_p, c.c_char_p, c.c_char_p)
    name = bind("device_name", c.c_size_t, ptr, ptr, c.c_size_t)
    limit = bind("device_max_buffer_length", u64, ptr)
    views = bind("device_max_viewports", c.c_uint32, ptr)
    threads = bind("device_max_threads_per_threadgroup", c.c_bool, ptr, ptr)
    generation = bind("device_recovery_generation", u64, ptr)
    samples = bind("device_supports_texture_sample_count", c.c_bool, ptr, u64)
    family = bind("device_supports_family", c.c_bool, ptr, c.c_int64)
    close = bind("device_release", None, ptr)
    left, right = socket.socketpair(type=socket.SOCK_SEQPACKET)
    with left, right, tempfile.TemporaryDirectory() as cache, tempfile.TemporaryFile() as log:
        os.environ["XR_MODEL_FD"] = str(left.fileno())
        env = dict(os.environ, XR_MODEL_FD=str(right.fileno()), YUDI_M2V_TRACE="1",
                   VK_DRIVER_FILES=str(icd), VK_ICD_FILENAMES=str(icd))
        env.pop("XM2V_LOCAL_FD", None)
        host = subprocess.Popen([out / "xm2v-model", "libvulkan.so.1", icd, cache],
                                pass_fds=(right.fileno(),), env=env, stderr=log)
        right.close()
        try:
            dev = opened(b"-", b"-", b"-")
            assert dev, "OPEN failed"
            text = c.create_string_buffer(256)
            size = name(dev, text, len(text))
            assert size == len(text.value) and size > 2

            def query(_):
                v = (u64 * 3)()
                short = c.create_string_buffer(3)
                assert name(dev, short, 3) == size and short.value == text.value[:2]
                assert threads(dev, v) and min(v) > 0
                return (generation(dev), limit(dev), views(dev), tuple(v),
                        samples(dev, 1), samples(dev, 4), family(dev, 1001), family(dev, 2001))

            first = query(0)
            assert first[0] != 2**64-1 and first[1] and first[2] and first[4]
            with ThreadPoolExecutor(max_workers=4) as pool:
                assert all(v == first for v in pool.map(query, range(64)))
            close(dev)
            assert host.wait(timeout=10) == 0
        finally:
            if host.poll() is None:
                host.kill()
                host.wait()
        log.seek(0)
        rows = dict()
        for key, wire, local in re.findall(r'm2v_query .*? op=(\S+) requests=(\d+) local=(\d+)', log.read().decode()):
            rows[key] = (int(wire), int(local))
        expected = {"device_name": (0, 66), "device_max_buffer_length": (0, 65),
                    "device_max_viewports": (0, 65), "device_max_threads_per_threadgroup": (0, 65),
                    "device_supports_texture_sample_count": (2, 128), "device_supports_family": (2, 128),
                    "device_recovery_generation": (0, 65) if mirror else (65, 0)}
        for key, counts in expected.items():
            assert rows.get(key) == counts, (key, counts, rows)
        print("PASS device properties, four readers, requests/local:", expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    parser.add_argument("icd", type=Path)
    parser.add_argument("--no-mirror", action="store_true", help="older M2V without the generation export")
    args = parser.parse_args()
    check(args.out.resolve(), args.icd.resolve(strict=True), not args.no_mirror)
