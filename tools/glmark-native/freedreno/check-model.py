#!/usr/bin/env python3
"""Correlate v4 model or real XnuDrm, worker and KGSL logs. The system CGL check requires --cgl and a dedicated log."""
import argparse
from pathlib import Path
import re


def require(ok, why):
    if not ok:
        raise SystemExit(why)


def verify(log, trace, guest=None, mesh=False):
    def one(pattern):
        hits = re.findall(pattern, log, re.M)
        require(len(hits) == 1, f"missing or ambiguous record {pattern}")
        return hits[0]

    pid, req = one(r"^fdgl worker=(\d+) req=(\d+) rc=0$")
    one(rf"^backend=egl-device pid={pid}$")
    one(r"^egl_device=\d+ bound=1 kgsl=1$")
    require("invalid param id:" not in log, "unhandled KGSL property")
    one(r"^GL_VENDOR=freedreno GL_RENDERER=FD\d+ GL_VERSION=.*Mesa .* kgsl_fd_count=[1-9]\d*$")
    one(r"^host_rc=0 remaining_kgsl_fds=0$")
    client = one(r"^ring session bindings=0 renderer_error=0 client=(\d+)$")
    valid = rf"fdgl req={req} tx={336 if mesh else 32} rx=32 pixels=4 valid=1"
    if guest is None:
        route = "XR_MAP_TEST"
        one(rf"^{valid}$")
        one(r"^transport=xr-map-model rc=0$")
        token = one(r"^ring map token=(\d+) bytes=540672$")
        one(rf"^ring unmap token={token}$")
        one(rf"^slot released token={token} len=540672$")
    else:
        route = "XNUDRM"
        # Ignore host excerpts within console captures. Isolate a single session
        # and require both transports to identify the very same challenge.
        prefix = r"(?:.*darwin console: )?(?:GD_ring )?"
        lines = [re.sub("^" + prefix, "", line) for line in guest.splitlines()]
        records = [line for line in lines if line.startswith(("fdgl req=", "transport=", "done="))]
        require(records == [valid, "transport=xnudrm rc=0", "done=0"], "guest/client mismatch")
        one(rf"^renderer started client={client} pid={pid}$")
        token = one(rf"^m2v_map client={client} token=(\d+) bytes=540672 heap=system ranges=\d+ alias=1 role=control$")
        calls = re.findall(rf"^hostcall seq=\d+ client={client} op=(\d+) arg0=(\d+) .* status=(\d+) .* errno=(\d+)$",
                           log, re.M)
        require(calls == [("1", "1", "0", "0"), ("4", token, "0", "0"),
                          ("5", token, "0", "0"), ("2", "0", "0", "0")],
                "incomplete XnuDrm lifecycle")
    colors = [f"{int(req) & 255:02x}316dff", f"13{212 ^ ((int(req) >> 8) & 255):02x}41ff"]
    for i, color in enumerate(colors):
        left, right = color, "0000ffff"
        if mesh:
            left = color[2:6] + color[:2] + color[6:]
            if (int(req) & 1) ^ i:
                left, right = right, left
        one(rf"^draw={i} inside={left} outside={right} error=0$")
    ctx, retired = context(trace, pid)
    print(f"{route} worker={pid} ctx={ctx} retired={retired} pixels=4 CGL=untested")


def context(trace, pid):
    events = ("kgsl_issueibcmds", "adreno_cmdbatch_submitted", "adreno_cmdbatch_retired")
    live = {}
    completed = []
    for line in trace.splitlines():
        m = re.search(r"\bctx=(\d+)\b", line)
        if not m:
            continue
        ctx = m[1]
        if "kgsl_context_create:" in line:
            require(ctx not in live, "lost context boundary")
            if re.search(rf"-{pid}\s+\[", line):
                live[ctx] = [[], [], []]
        elif ctx in live:
            if "kgsl_context_destroy:" in line:
                entries = live.pop(ctx)
                if any(entries):
                    completed.append((ctx, entries))
                continue
            for i, event in enumerate(events):
                if event + ":" in line:
                    stamp = re.search(r"\bts=(\d+)\b", line)
                    require(stamp, "no timestamp")
                    if i == 0:
                        require(re.search(r"\bresult=0\b", line), "submit error")
                    if i == 2:
                        require(re.search(r"\brecovery=none\b", line), "GPU recovery")
                    live[ctx][i].append(int(stamp[1]))
    require(not live and len(completed) == 1, "need one complete drawing context")
    ctx, (issued, submitted, retired) = completed[0]
    require(issued == submitted == retired and len(set(issued)) == len(issued) >= 2,
            "incomplete KGSL work")
    return ctx, len(retired)


def render_sample(log, pid):
    # tools/gpu-b13/runtime.patch take(): a process reports only one short
    # (<15 ms) completion per second. Two draw calls can share one sample.
    for row in log.splitlines():
        if not row.startswith(f"m2v_gpu pid={pid} ") or not row.endswith(" end=gpu"):
            continue
        fields = dict(word.split("=", 1) for word in row.split() if "=" in word)
        if not all(re.fullmatch(r"[1-9]\d*", fields.get(k, ""))
                   for k in ("cb", "submit_ns", "gpu_ns", "valid")):
            continue
        for rank in range(4):
            enc = fields.get(f"e{rank}", "").split(",")
            area = fields.get(f"a{rank}", "").split(",")
            if (len(enc) >= 3 and enc[1] == "Render" and re.fullmatch(r"[1-9]\d*", enc[2])
                    and area[:2] == ["64x64", "64x64"] and "RGBA8Unorm" in area):
                return True
    return False


def cgl(log, trace, guest, profile):
    """One isolated CGL process per capture. No drawing inference from a device string."""
    require(not re.search(r'FALLBACK|software|\bSW (?:vertex|fragment)|invalid draw', guest, re.I),
            "software path or unsupported operation")
    rows = [re.sub(r'^.*darwin console: (?:GD_\w+ )?', '', x) for x in guest.splitlines()]
    def single(pattern):
        matches = [m.groups() for line in rows if (m := re.fullmatch(pattern, line))]
        require(len(matches)==1, "missing or ambiguous: "+pattern)
        return matches[0]

    single("route=apple-metal")
    guest_pid, = single(rf"backend=system-cgl pid=(\d+) profile={profile} choose=0 formats=[1-9]\d*")
    rid, = single(r"format_id=(0x[1-9a-f][a-f0-9]*) accelerated=1")
    single(rf"screen=\d+ renderer_id={rid} accelerated=1 vendor=Apple renderer=Turnip Adreno .* version=.*Metal.*")
    single("step=draw cgl_error=0 context=1")
    single("apple_gld=1 xnu_metal=1")
    single("cgl_rc=0 error=0")
    single("done=0")
    for i, color in enumerate(("ef2b5bff", "11ca47ff")):
        single(f"draw={i} inside={color} outside=0000ffff error=0")
    workers = re.findall(r"^renderer started client=(\d+) pid=(\d+)$", log, re.M)
    require(len(workers)==1, "isolate one new client in this interval")
    client, pid = workers[0]
    require(re.search(rf"^ring session bindings=\d+ renderer_error=0 client={client}$",log,re.M),
            "missing clean worker close")
    require(render_sample(log,pid), "missing complete 64x64 RGBA8 GPU render sample")
    ctx, retired = context(trace,pid)
    print(f"CGL={profile} guest={guest_pid} client={client} worker={pid} ctx={ctx} retired={retired} pixels=4")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("host_log", type=Path)
    parser.add_argument("kgsl_trace", type=Path)
    parser.add_argument("--guest-log", type=Path, help="require the real XnuDrm client and control lifecycle")
    parser.add_argument("--mesh", action="store_true", help="check guest shaders, vertex positions and both half-frame samples")
    parser.add_argument("--cgl", choices=("legacy","core32"), help="system macOS OpenGL only")
    args = parser.parse_args()
    if args.cgl:
        if args.mesh or not args.guest_log:
            parser.error("--cgl requires --guest-log and excludes --mesh")
        cgl(args.host_log.read_text(), args.kgsl_trace.read_text(), args.guest_log.read_text(), args.cgl)
        raise SystemExit(0)
    verify(args.host_log.read_text(), args.kgsl_trace.read_text(),
           args.guest_log.read_text() if args.guest_log else None, args.mesh)
