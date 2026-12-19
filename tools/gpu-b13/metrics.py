#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Summarize one exported combo run. Pure offline reader, JSON to stdout."""

from collections import Counter, defaultdict
import math
import re
from statistics import median

MIB = 1 << 20
NUMBER = r"\d+(?:\.\d+)?"
STAMP = re.compile(r"^\[\s*(" + NUMBER + r")\].*?darwin console:\s+(.*)")
PAGE = re.compile(
    r"YD_MET (240|90) (\S+) (\S+) ("
    + NUMBER
    + r") (\d+) (\d+) (\S+) (\d+) ("
    + NUMBER
    + r") (\S+) (\d+) (\d+)\s*$"
)
KEYS = (
    "run240.log",
    "run90.log",
    "host-during.log",
    "usage.log",
    "fd.log",
    "host-processes.log",
    "frames.csv",
    "host.log",
    "vcpu.log",
)
OPTIONAL = (
    "first.csv",
    "end.csv",
    "guest-events.log",
    "pools.log",
    "samples.log",
    "ring-fault.log",
    "incident",
    "guest-fault",
    "finished",
    "page-watch.log",
)


def read_files(root):
    if not root.is_dir():
        raise SystemExit(f"Expected one extracted run directory: {root}")
    result, warnings = {}, []
    for name in KEYS + OPTIONAL:
        paths = [root / name] if (root / name).is_file() else list(root.rglob(name))
        if not paths and name in ("frames.csv", "host.log"):
            paths = list(root.rglob("*." + name))
        if len(paths) > 1:
            warnings.append(f"{name}: ambiguous files, refused to mix sessions")
        elif paths and paths[0].is_file():
            result[name] = paths[0].read_text(errors="replace")
    return result, warnings


def read_table(text, count, bad, tag):
    rows = []
    for line in text.splitlines():
        p = line.split()
        if not p or p[0] == "uptime":
            continue
        try:
            if len(p) != count or not re.fullmatch(NUMBER, p[0]):
                raise ValueError
            rows.append((float(p[0]), p[1], *map(int, p[2:])))
        except ValueError:
            bad[tag] += 1
    return rows


def read_frames(text, bad):
    rows = []
    for line in text.splitlines():
        if not line.strip() or line.startswith("boottime_ns,"):
            continue
        try:
            stamp, serial, source, blit, upload = line.strip().split(",")
            rows.append((int(stamp), int(serial), source, int(blit), int(upload)))
        except ValueError:
            bad["frames.csv"] += 1
    return rows


def frames_stats(rows, duration, complete):
    # A serial is a new scanout. Don't count duplicate presentations.
    if not rows:
        return None
    seen, times, missing, reversed_serial, bad_copy = set(), [], 0, 0, []
    previous = None
    for ns, sn, src, blit, upload in rows:
        if (src, blit, upload) != ("shared", 1, 0):
            bad_copy.append(sn)
        if sn in seen:
            continue
        if previous is not None:
            missing += max(0, sn - previous - 1)
            reversed_serial += sn < previous
        previous = sn
        seen.add(sn)
        times.append(ns)
    gaps = sorted((y - x) / 1e6 for x, y in zip(times, times[1:]))
    valid = complete and not missing and not reversed_serial and (not gaps or gaps[0] > 0)

    def quantile(p):
        return round(gaps[math.ceil(len(gaps) * p) - 1], 1) if gaps and valid else None

    return dict(
        observed_new_frames=len(times),
        observed_unique_fps=round(len(times) / duration, 3),
        fps=round(len(times) / duration, 3) if valid else None,
        p50_ms=quantile(0.50),
        p95_ms=quantile(0.95),
        max_gap_ms=quantile(1),
        first_serial=rows[0][1],
        last_serial=rows[-1][1],
        first_last_s=[times[0] / 1e9, times[-1] / 1e9],
        duplicate_rows=len(rows) - len(times),
        missing_serials=missing,
        reversed_serials=reversed_serial,
        bad_copy_rows=len(bad_copy),
        first_bad_serials=bad_copy[:8],
        all_recorded_shared_one_blit_zero_upload=not bad_copy,
        contiguous_evidence=valid,
    )


def cpu_stats(rows, procs, hz):
    if not rows:
        return None
    a, b = rows[0], rows[-1]
    elapsed = b[0] - a[0]

    def delta(i):
        if elapsed <= 0 or any(y[i] < x[i] for x, y in zip(rows, rows[1:])):
            return None
        return b[i] - a[i]

    def pct(i):
        ticks = delta(i)
        return round(100 * ticks / hz / elapsed, 2) if ticks is not None else None

    tot, idle = delta(6), delta(7)
    rss, members = defaultdict(int), defaultdict(set)
    for t, phase, pid, parent, born, usr, sys, pages in procs:
        if (pid, born) in members[t]:
            continue
        members[t].add((pid, born))
        rss[t] += pages
    return dict(
        samples=len(rows),
        first_last_s=[a[0], b[0]],
        duration_s=round(elapsed, 3),
        android_pct=round((1 - idle / tot) * 100, 1) if tot and idle is not None and idle <= tot else None,
        host_family_pct=pct(2),
        bridge_pct=pct(3),
        anland_pct=pct(4),
        xnu_owner_pct=pct(5),
        min_available_mib=round(min(x[8] for x in rows) / 1024, 1),
        host_max_live_processes=max(map(len, members.values())) if members else None,
        host_rss_sum_peak_mib=round(max(rss.values()) * 4096 / MIB, 1) if rss else None,
        regressed_fields=[
            k
            for i, k in enumerate(("host", "bridge", "anland", "xnu", "total", "idle"), 2)
            if elapsed > 0 and delta(i) is None
        ],
    )


def vcpu_stats(rows, hz, duration):
    if not rows:
        return None
    groups = defaultdict(list)
    for t, phase, pid, ticks, core, born in rows:
        groups[(pid, born)].append((t, ticks, core))

    def measure(data):
        start, end = data[0], data[-1]
        dt = end[0] - start[0]
        ok = dt > 0 and all(y[0] > x[0] and y[1] >= x[1] for x, y in zip(data, data[1:]))
        return dict(
            samples=len(data),
            first_last_s=[start[0], end[0]],
            duration_s=round(dt, 3),
            pct=round(100 * (end[1] - start[1]) / hz / dt, 2) if ok else None,
            cpu_ids=sorted(set(x[2] for x in data)),
        )

    parts = {f"{pid}@{born}": measure(g) for (pid, born), g in sorted(groups.items())}
    common = set.intersection(*(set(t for t, _, _ in g) for g in groups.values()))
    result = dict(
        per_pid_starttime=parts,
        common_samples=len(common),
        four_vcpu_pct=None,
        common_first_last_s=None,
        window_coverage_pct=None,
    )
    if len(groups) == 4 and len(common) >= 2 and all(x["pct"] is not None for x in parts.values()):
        lo, hi = min(common), max(common)
        ticks = sum(
            next(k for t, k, _ in g if t == hi) - next(k for t, k, _ in g if t == lo)
            for g in groups.values()
        )
        result.update(
            four_vcpu_pct=round(100 * ticks / hz / (hi - lo), 2),
            common_first_last_s=[lo, hi],
            common_duration_s=round(hi - lo, 3),
            window_coverage_pct=round(100 * (hi - lo) / duration, 1) if duration else None,
        )
    return result


def dma_stats(rows):
    if not rows:
        return None
    peak = max(rows, key=lambda x: x[2])
    tail = median(x[2] for x in rows[-5:])
    return dict(
        samples=len(rows),
        first_last_s=[rows[0][0], rows[-1][0]],
        begin_mib=round(rows[0][2] / MIB, 1),
        end_mib=round(rows[-1][2] / MIB, 1),
        peak_mib=round(peak[2] / MIB, 1),
        peak_phase=peak[1],
        peak_s=peak[0],
        count_at_peak=peak[3],
        last5_median_mib=round(tail / MIB, 1),
        peak_minus_last5_mib=round((peak[2] - tail) / MIB, 1),
    )


def host_stats(text):
    if not text:
        return None
    reqs = re.findall(r"^hostcall seq=\d+ client=\d+ op=(\d+) .*?status=(-?\d+)", text, re.M)
    return dict(
        scope="host.log including startup, no time filter",
        hostcall_by_op=dict(Counter(op for op, _ in reqs)),
        hostcall_nonzero=sum(int(st) != 0 for _, st in reqs) if reqs else None,
        renderer_starts=text.count("renderer started client="),
        dmabuf_imports=text.count("kind=Some(ImportedAsDmaBuf)"),
        map_lines=text.count("shared map token="),
        unmap_lines=text.count("shared unmap token="),
        slot_release_lines=text.count("slot released token="),
        drain_failure_counts=[int(x) for x in re.findall(r"ring drain .*?failures=(\d+)", text)],
    )


def video_records(events, label):
    rows = [(t, text) for t, text in events if text.startswith("YUDI_COMBO_PLAYBACK " + label + " ")]
    if not rows:
        return None
    done = [(t, s) for t, s in rows if "YUDI_PLAYBACK_DONE " in s]
    data = dict(re.findall(r"(\w+)=(\S+)", done[-1][1])) if done else {}

    def integer(k):
        return int(data[k]) if data.get(k, "").isdigit() else None

    return dict(
        label=label,
        done_s=done[-1][0] if done else None,
        receipt=done[-1][1] if done else None,
        observed_frames=integer("observed_frames"),
        x420_frames=integer("observed_x420_iosurface"),
        witnessed_4k_x420_two_planes=any("fmt=x420 size=3840x2160 planes=2" in s for t, s in rows),
        completion_count=len(done),
    )


def summarize(files, hz=100, warnings=None):
    warnings = list(warnings or [])
    bad = Counter()
    usage, procs, fds, vcpu = [
        read_table(files.get(f, ""), n, bad, f)
        for f, n in [("usage.log", 9), ("host-processes.log", 8), ("fd.log", 5), ("vcpu.log", 6)]
    ]
    frames = read_frames(files.get("frames.csv", ""), bad)
    bounds = [r[0] for table in [usage, fds] for r in table]
    lo, hi = (min(bounds), max(bounds)) if bounds else (None, None)
    events = [
        (float(m[1]), m[2].strip())
        for line in files.get("host-during.log", "").splitlines()
        if (m := STAMP.match(line)) and (lo is None or float(m[1]) >= lo)
    ]
    messages = [(t, m) for t, line in events if (m := PAGE.search(line))]
    if lo is None:
        warnings.append("No DMA or usage sample range. Check run identity before comparing.")
    if bad:
        warnings.append("Malformed or partial rows were excluded. See ignored_rows.")

    def window(a, b, exact=True):
        def between(data):
            return [r for r in data if a <= r[0] <= b]

        low, high = round(a * 1e9), round(b * 1e9)
        span = bool(frames and frames[0][0] <= low and frames[-1][0] >= high)
        good = exact and span and not bad.get("frames.csv")
        return dict(
            start_s=a,
            end_s=round(b, 6),
            duration_s=round(b - a, 6),
            frame_log_spans_window=span,
            frames=frames_stats([r for r in frames if low <= r[0] <= high], b - a, good),
            cpu=cpu_stats(between(usage), between(procs), hz),
            vcpu=vcpu_stats(between(vcpu), hz, b - a),
            dma=dma_stats(between(fds)),
        )

    def web(sec, label):
        log = files.get(f"run{sec}.log", "")
        stamps = set(map(int, re.findall(r"^started\s+(\d+)", log, re.M)))
        starts = [
            (t, m)
            for t, m in messages
            if int(m[1]) == sec
            and m[2] == "start"
            and m[3] == "running"
            and (not stamps or int(t) in stamps)
        ]
        if len(starts) > 1 or len(stamps) > 1:
            warnings.append(f"{sec}s: multiple runs, refused to mix sessions")
            return None
        if not starts and not stamps:
            warnings.append(f"{sec}s: no start marker")
            return None
        a = starts[0][0] if starts else next(iter(stamps))
        if not starts:
            warnings.append(f"{sec}s: only integer start available, precise FPS omitted")
        b = a + sec
        relevant = [(t, m) for t, m in messages if a <= t <= b + 30 and int(m[1]) == sec]
        finish = next(((t, m) for t, m in relevant if m[2] == "finish"), None)

        def receipt(record):
            if not record:
                return None
            t, m = record
            return dict(
                uptime=t,
                event=m[2],
                status=m[3],
                elapsed_s=float(m[4]),
                page_frames=int(m[5]),
                webgl_frames=int(m[6]),
                webgl=m[7],
                errors=int(m[8]),
                hidden_s=float(m[9]),
                viewport=[int(m[11]), int(m[12])],
                receipt=m[0],
            )

        result = window(a, b, bool(starts))
        if not finish:
            warnings.append(f"{sec}s: missing page finish receipt")
        result.update(
            start_exact=bool(starts),
            page=receipt(finish),
            last_page_sample=receipt(relevant[-1]) if relevant and not finish else None,
            viewports=sorted(set(f"{m[11]}x{m[12]}" for t, m in relevant)),
            window_changes=len(re.findall(r"^\d+ viewport ", log, re.M)) if log else None,
            restore_advanced="restore: page and WebGL advanced" in log if sec == 240 and log else None,
            target_invalid="TEST_TARGET_INVALID" in log if log else None,
            video=video_records([(t, line) for t, line in events if a <= t <= b + 30], label),
        )
        return result

    capture = window(lo, hi) if lo is not None and hi > lo else None
    all_vcpu = vcpu_stats(vcpu, hz, None)
    pools = {}
    for key in ("rejected_budget", "rejected_page_group"):
        samples = [int(x) for x in re.findall(r"\b" + key + r"=(\d+)", files.get("pools.log", ""))]
        pools[key] = dict(first=samples[0], last=samples[-1], max=max(samples)) if samples else None
    guest = Counter(re.findall(r"\b(YUDI_[A-Z0-9_]+)\b", files.get("guest-events.log", "")))
    return dict(
        missing_files=[k for k in KEYS if not files.get(k)],
        ignored_rows=dict(bad),
        units="uptime s; bridge unique serials / nominal window; nearest rank ms; "
        "process and 4-vCPU 100%=1 core; Android 100%=all cores; "
        "RSS sums 4096-byte pages including shared, DMA by inode; vCPU measured separately",
        ticks_per_s=hz,
        safari240=web(240, "before"),
        safari90=web(90, "after"),
        vcpu_full_log=all_vcpu,
        capture=capture,
        dma_by_phase={
            p: dma_stats([r for r in fds if r[1] == p]) for p in dict.fromkeys(r[1] for r in fds)
        },
        host=host_stats(files.get("host.log", "")),
        pools=pools,
        fault_markers={k: files[k][:300] for k in ("incident", "guest-fault", "finished") if k in files},
        guest_tokens=dict(guest) if files.get("guest-events.log") else None,
        warnings=warnings,
    )
