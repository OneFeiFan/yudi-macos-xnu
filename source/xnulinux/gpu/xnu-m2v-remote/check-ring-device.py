#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check already captured single-client XnuDrm/Turnip probe sessions offline."""
import argparse
import json
from pathlib import Path
import re


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def numbers(line):
    return {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}


def kgsl(trace, role):
    # Context IDs are recycled between sessions. Scope by marker AND lifetime.
    marker = "tracing_mark_write: " + role + "\n"
    require(trace.count(marker) == 1, "ambiguous trace marker")
    events = trace.split(marker)[1].split("tracing_mark_write:")[0]
    created = re.findall(r"^.*(?:ld-linux-aarch6|xm2v-hostcall)-\d+ .*kgsl_context_create: .*?ctx=(\d+)\b.*$", events, re.M)
    require(len(created) == 1, "expected a single renderer context")
    ctx = created[0]
    events = [line for line in events.splitlines() if re.search(rf"\bctx={ctx}\b", line)]
    require("kgsl_context_create:" in events[0] and "kgsl_context_destroy:" in events[-1],
            "incomplete context lifetime")
    timestamps = []
    for event in ("kgsl_issueibcmds", "adreno_cmdbatch_submitted", "adreno_cmdbatch_retired"):
        lines = [line for line in events if event + ":" in line]
        require(lines, "missing " + event)
        timestamps.append(sorted(numbers(line)["ts"] for line in lines))
        if event == "kgsl_issueibcmds":
            require(all(" result=0 " in line + " " for line in lines), "issue failed")
        if event == "adreno_cmdbatch_retired":
            require(all(" recovery=none " in line + " " for line in lines), "recovery")
    n = len(timestamps[0])
    require(all(x == list(range(1, n + 1)) for x in timestamps), "unmatched KGSL timestamps")
    return n


def check(root, trace, kernel, role, probe, settle):
    require(re.fullmatch(r"[a-zA-Z0-9_-]+", role), "invalid session name")
    host = (root / (role + ".host")).read_text()
    invocation = f"YUDI_M2V_TRACE=1 ./{probe}-remote - - -; echo XR_DONE_{role}=$?"
    require(kernel.count(invocation) == 1, "missing or repeated guest invocation")
    log = kernel.split(invocation)[1]
    end = f"darwin console: XR_DONE_{role}="
    require(log.count(end) == 1 and log.split(end)[1].splitlines()[0] == "0", "guest failure")
    log = log.split(end)[0]
    release = probe == "release"
    grants = 2 if release else 1
    require(f"wire grants={grants} hashed=0 uploaded=0 returned=0 pending=0 dead=0 deferred={int(release)}" in log,
            "wire traffic, outstanding work or unexpected release")
    if release:
        require("release-before-wait bytes=4096 ok" in log, "missing release receipt")
    else:
        for i, color in enumerate(("0000ffff", "ff0000ff")):
            require(f"frame={i} pixels=2747 bgra={color} pitch=320 padding=ok tail=ok" in log, "pixel check")
    require("Turnip Adreno" in host and "M2V single-session endpoint ready" in host,
            "missing hardware endpoint")
    ids = re.findall(r"backing token=(\d+) kind=Some\(ImportedAsDmaBuf\)", host)
    maps = re.findall(r"shared map token=(\d+) len=\d+", host)
    require(len(set(ids)) == grants == len(ids) and sorted(ids) == sorted(maps), "DMA-BUF import")
    drain = re.findall(r"ring drain token=\d+ (ops=\d+ bytes=\d+ answers=\d+ failures=\d+)", host)
    require(len(drain) == 1 and numbers(drain[0])["failures"] == 0, "drain failure")
    require(f"ring session bindings={grants} renderer_error=0" in host, "renderer did not exit cleanly")
    settled = re.findall(r"placement settled=true elapsed_ms=(\d+)", host)
    require(len(settled) == int(settle), "unexpected device check mode")
    placement = re.findall(r"^placement (in_place=.*)$", host, re.M)
    require(placement, "missing placement counters")
    before, after = [numbers((root / (role + suffix)).read_text()) for suffix in (".before", ".after")]
    for key in ("charged_bytes", "shared_charged_bytes", "rejected_budget", "rejected_page_group"):
        require(after[key] == before[key] == 0, "non-idle DMA16 accounting for " + key)
    return dict(session=role, probe=probe, kgsl_issue_submit_retire_matched=kgsl(trace, role),
                dma_buf_imports=grants, wire_buffer_bytes=0, drain=numbers(drain[0]),
                placement=numbers(placement[-1]), settle_ms=int(settled[0]) if settled else None,
                dma16_charged_after=after["charged_bytes"], dma16_cached_after=after["recycled_bytes"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("surface")
    parser.add_argument("release")
    parser.add_argument("--settled")
    args = parser.parse_args()
    trace = (args.root / "final.trace").read_text()
    kernel = (args.root / "kernel.log").read_text(errors="replace")
    totals = re.search(r"entries-in-buffer/entries-written: (\d+)/(\d+)", trace)
    require(totals and totals[1] == totals[2], "trace wrapped or lost")
    require(not re.search(r"(adreno_(?:cmdbatch|gpu)_fault|kgsl_mmu_pagefault):", trace), "GPU fault")
    require("event=capture_ready" in (args.root / "capture.status").read_text(), "capture not armed")
    cases = [(args.surface, "surface", False), (args.release, "release", False)]
    if args.settled:
        cases.append((args.settled, "surface", True))
    print(json.dumps([check(args.root, trace, kernel, *case) for case in cases], indent=2))


if __name__ == "__main__":
    main()
