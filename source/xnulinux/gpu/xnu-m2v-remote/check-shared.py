#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Trace transport bytes independently from actual M2V texture placement."""
import argparse
from contextlib import ExitStack
from collections import Counter
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import tempfile


def run_case(out, sample, shared, settle, args, env, xnu=False, ring=False):
    settings = dict(env, YUDI_M2V_TRACE="1", YUDI_M2V_SHARED=str(int(shared)))
    settings.pop("YUDI_M2V_SETTLE", None)
    if settle:
        settings["YUDI_M2V_SETTLE"] = "1"
    left, right = socket.socketpair(type=socket.SOCK_SEQPACKET if ring else socket.SOCK_STREAM)
    children = []
    with left, right, tempfile.TemporaryFile() as diagnostics, ExitStack() as stack:
        model = {}
        if xnu and not ring:
            pair = socket.socketpair(type=socket.SOCK_SEQPACKET)
            model = {ch: stack.enter_context(end) for ch, end in zip((left, right), pair)}
        def start(exe, channel, stdout=None):
            fds = [channel.fileno()]
            config = dict(settings, XM2V_LOCAL_FD=str(channel.fileno()))
            if ring:
                config.pop("XM2V_LOCAL_FD", None)
                config["XR_MODEL_FD"] = str(fds[0])
            elif xnu:
                fds.append(model[channel].fileno())
                config["XR_MODEL_FD"] = str(fds[-1])
            child = subprocess.Popen([out / exe, *args], pass_fds=fds, env=config,
                                     stdout=stdout, stderr=diagnostics)
            children.append(child)
            if model:
                model[channel].close()
            channel.close()
            return child
        try:
            host = start("xm2v-model" if ring else "xm2v-server", left)
            client = start(sample + "-remote", right, subprocess.PIPE)
            data = client.communicate(timeout=50)[0].decode()
            code = host.wait(timeout=6)
        finally:
            for child in reversed(children):
                if child.poll() is None:
                    child.kill()
                    child.wait()
            diagnostics.seek(0)
            log = diagnostics.read().decode(errors="replace")
    name = f"{sample}/{'shared' if shared else 'delta'}/{'settled' if settle else 'startup'}"

    def require(ok, problem):
        if not ok:
            raise RuntimeError(f"{name}: {problem}\n{data}\n{log}")

    require(not code and not client.returncode, f"client={client.returncode}, host={code}")
    require(not any(s in log for s in ("failed:", "is not an object", "message is shorter",
                                        "renderer is gone", "unconfirmed retirement")), "command rejected")
    found = re.findall(r"wire grants=(\d+) hashed=(\d+) uploaded=(\d+) returned=(\d+) pending=(\d+) dead=(\d+)", log)
    require(len(found) == 1, "missing transport counters")
    grants, hashed, uploaded, returned, pending, dead = map(int, found[0])
    require(not pending and not dead, "no retirement confirmation")
    mapped = re.findall(r"shared map token=(\d+) len=(\d+)", log)
    unmapped = re.findall(r"shared unmap token=(\d+) len=(\d+)", log)
    expected = (2 if sample == "release" else 1) if shared else 0
    require(grants == len(mapped) == len(set(mapped)) == expected, "grant count")
    if xnu:
        pages = re.findall(r"guest map token=(\d+) bytes=(\d+)", log)
        dropped = re.findall(r"guest unmap token=(\d+)", log)
        rounded = [(token, str((int(size) + 16383) & ~16383)) for token, size in mapped]
        require(Counter(rounded) == Counter(pages), "guest mapping or rounded size mismatch")
        require(Counter(dropped) == Counter(t for t, _ in mapped), "guest mapping leak")
        require(all(int(t) and not int(t) & 0xffffffff for t in dropped), "truncated mapping token")
        if ring:
            control = re.findall(r"ring map token=(\d+) bytes=(\d+)", log)
            closed = re.findall(r"ring unmap token=(\d+)", log)
            slots = re.findall(r"slot released token=(\d+) len=(\d+)", log)
            drain = re.findall(r"ring drain token=(\d+) ops=(\d+) bytes=(\d+) answers=(\d+) failures=(\d+)", log)
            require(len(control) == 1 and int(control[0][1]) == 33 * 16384, "control map")
            require(Counter(slots) == Counter(pages + control), "slot leak")
            require(closed == [control[0][0]] and "model CLOSE failed" not in log, "control release")
            require(len(drain) == 1 and drain[0][0] == closed[0] and int(drain[0][-1]) == 0,
                    "missing drain or command failure")
            require(f"ring session bindings={expected} renderer_error=0" in log, "renderer status")
        mapped = rounded
    require(Counter(mapped) == Counter(unmapped), "mappings leaked or released twice")
    backing = re.findall(r"backing token=(\d+) kind=([^\n]+)", log)
    require(Counter(t for t, _ in backing) == Counter(t for t, _ in mapped), "missing backing evidence")
    if shared:
        require(hashed == uploaded == returned == 0, "unexpected page traffic")
    else:
        require(hashed and uploaded and returned, "missing delta control sample")
    if sample == "release":
        require("deferred=1" in log, "deferred release path not exercised")
        require("release-before-wait bytes=4096 ok" in data, "early release")
    else:
        require(data.count("padding=ok tail=ok") == 2 and "bgra=0000ffff" in data and
                "bgra=ff0000ff" in data, "stale or corrupt pixels")
    stats = re.findall(r"^placement (in_place=.*)$", log, re.M)
    require(stats, "missing M2V counters")
    metrics = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", stats[-1])}
    report = dict(case=name, grants=grants, releases=len(unmapped), hashed=hashed,
                  uploaded=uploaded, returned=returned, backing=[kind for _, kind in backing],
                  placement=metrics, output=data.splitlines())
    if xnu:
        report.update(backend="XnuDrm-model", guest_bytes=sum(int(size) for _, size in pages),
                      guest_unmap=len(dropped))
    if ring:
        report.update(backend="XnuDrm-ring-model", ring_bytes=int(control[0][1]),
                      commands=int(drain[0][1]), command_bytes=int(drain[0][2]), answers=int(drain[0][3]))
    if settle:
        elapsed = re.search(r"placement settled=true elapsed_ms=(\d+)", log)
        require(elapsed, "device checks did not settle")
        report["settle_ms"] = int(elapsed[1])
    print(json.dumps(report, sort_keys=True), flush=True)
    return report


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("out", type=Path)
    p.add_argument("icd", type=Path)
    p.add_argument("--loader", default="libvulkan.so.1")
    p.add_argument("--settled", action="store_true", help="also measure after M2V's capability checks")
    p.add_argument("--xnu-map", action="store_true", help="run only the v3 XnuDrm model")
    p.add_argument("--ring", action="store_true", help="v4 shared-memory commands with an emulated kernel")
    a = p.parse_args()
    icd = str(a.icd.resolve(strict=True))
    env = dict(os.environ, VK_ICD_FILENAMES=icd, VK_DRIVER_FILES=icd)
    with tempfile.TemporaryDirectory(prefix="yudi-shared-") as work:
        def measure(sample, shared=True, settle=False):
            return run_case(a.out.resolve(), sample, shared, settle, [a.loader, icd, work], env, a.xnu_map or a.ring, a.ring)

        if a.xnu_map or a.ring:
            measure("surface")
            measure("release")
            raise SystemExit(0)
        reference = measure("surface", False)
        candidate = measure("surface")
        if reference["output"] != candidate["output"]:
            raise RuntimeError("cross-process outputs differ")
        measure("release")
        measure("tight")
        if a.settled:
            measure("surface", settle=True)
            measure("tight", settle=True)
            measure("gap", settle=True)
            measure("rows", settle=True)
