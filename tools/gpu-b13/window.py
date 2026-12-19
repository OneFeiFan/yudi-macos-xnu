#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Report WindowServer sample witnesses and attributed host handoff attempts, offline only."""

from collections import Counter, defaultdict
import re


def page_intervals(host, lo, hi):
    # dmesg -w includes preexisting messages. A stopped or partial page is
    # useful for attribution, but can never establish a completed stage.
    observed = {}
    for line in host:
        m = re.match(
            r"^\[\s*(\d+\.\d+)\].*darwin console: YD_MET (240|90) (start running|finish [a-z_-]+) ", line
        )
        if m and lo <= float(m[1]) <= hi:
            observed.setdefault(m[2], []).append((float(m[1]), m[3]))
    phases = {}
    for label, events in observed.items():
        if not events or events[0][1] != "start running" or len(events) > 2:
            continue
        name = "safari" + label
        if len(events) == 1:
            end = hi
            name += "_partial"
        elif not events[1][1].startswith("finish "):
            continue
        else:
            end = events[1][0]
            if events[1][1] != "finish completed":
                name += "_partial"
        if events[0][0] < end:
            phases[name] = (events[0][0], end)
    if len(phases) == 2:
        a, b = sorted(phases.values())
        if a[1] >= b[0]:
            return {}
    return phases


def report(base, run):
    p = base / ("yudi-" + run)
    o = base / "xnu-native-e2e-test/first-fault" / run
    if not (o / "finished").is_file():
        raise ValueError("incomplete diagnostic collection")
    lines = (o / "guest-events.log").read_text(errors="replace").splitlines()
    assert any(" stream_ready source=" in x for x in lines)
    valid = re.compile(
        r"guest_console_printk=(\d+\.\d+) event guest_seq=(\d+) guest_wall=\S+ guest_process=WindowServer\[(\d+):[0-9A-Fa-f]+\] guest_event=window_sample YUDI_WINDOW_SAMPLE count=(\d+) sid=(\d+) seed=(\d+) bytes=(\d+)$"
    )
    selected = [x for x in lines if "guest_event=window_sample YUDI_WINDOW_SAMPLE " in x]
    if (p / "window-samples.log").exists():
        assert selected == (p / "window-samples.log").read_text().splitlines()
    expected = (
        re.search(
            r"Y10_INSTALLED pid=(\d+) sha=([0-9a-f]{64}) live=(yes|unknown)",
            (p / "guest-plugin.log").read_text(),
        )
        if (p / "guest-plugin.log").is_file()
        else None
    )
    lo = next(
        float(m[1])
        for x in lines
        if (m := re.search(r"guest_console_printk=(\d+\.\d+) anchor guest_epoch_s=", x))
    )
    hi = float((o / "finished").read_text().strip()) + 0.01
    assert 0 < lo < hi
    fd = p / "fd.log"
    since = max(lo, float(fd.read_text().split()[0])) if fd.exists() and fd.stat().st_size else lo
    host_during = p / "host-during.log"
    phases = (
        page_intervals(host_during.read_text(errors="replace").splitlines(), since, hi)
        if host_during.exists()
        else {}
    )
    samples = []
    prev = defaultdict(int)
    seq = 0
    for line in selected:
        m = valid.search(line)
        if not m:
            raise ValueError("invalid or truncated WindowServer receipt")
        t = float(m[1])
        if not lo <= t <= hi:
            continue
        sq, pid, count, sid, seed, size = map(int, m.groups()[1:])
        assert sq > seq and count > prev[pid] and (count <= 8 or count % 128 == 0)
        assert size and not size % 4 and size <= 64 * 1024 * 1024 and sid
        phase = next((k for k, (start, end) in phases.items() if start <= t <= end), "other")
        prev[pid] = count
        seq = sq
        samples.append(dict(t=t, pid=pid, count=count, sid=sid, seed=seed, active_bytes=size, phase=phase))
    events = []
    begin = p / "host-start.bytes"
    end = p / "host.log"
    if begin.exists() and end.exists():
        host = end.read_bytes()
        start = int(begin.read_text())
        assert 0 <= start <= len(host)
        for m in re.finditer(
            rb"window handoff offers=(\d+) granted=(\d+) misses=(\d+) pinned=(\d+)", host[start:]
        ):
            events.append(dict(zip(("offers", "granted", "misses", "pinned"), map(int, m.groups()))))
    return dict(
        run=run,
        receipt_windows=phases,
        incident=(o / "incident").is_file() or (o / "guest-fault").is_file(),
        guest_binary=expected[2] if expected else None,
        loaded_path_observed=bool(expected and expected[3] == "yes"),
        process_matches=bool(expected and prev and set(prev) == {int(expected[1])}),
        sample_records=len(samples),
        sample_receipt_windows=Counter(x["phase"] for x in samples),
        witness_only_active_bytes=sum(x["active_bytes"] for x in samples),
        last_cumulative_by_pid=dict(prev),
        samples=samples,
        host_cumulative_snapshots=events,
        note="Host cumulative snapshots are taken from bind to export. A sample indicates alias creation and validation, not a retired draw. Missing samples do not prove zero hits. Only logged rows contribute to witness bytes.",
    )
