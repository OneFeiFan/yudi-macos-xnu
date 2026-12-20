#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Join B13 plane requests, decoder switches and preceding render batches offline.

Input is the collected yudi-combo-ring-* directory. Batch counters describe
a commit interval, not individual instructions in the overlapping prefix.
"""
import argparse
from bisect import bisect_right
from collections import Counter, defaultdict
import json
from pathlib import Path
import re


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def parse_host(path):
    requests, runs = defaultdict(list), defaultdict(list)
    batches, commits = {}, {}
    mixed = 0
    for line in path.open(errors="replace"):
        if not line.startswith("m2v_") and line.count("m2v_") == 1 and "m2v_xt10host " in line:
            # A foreign diagnostic can straddle an otherwise intact identity
            # and timing prefix. Do not infer a torn command count or suffix.
            prefix = re.search(r"m2v_xt10host pid=\d+ batch=\d+ cb=\d+ req=\d+ begin=\d+ "
                               r"end=\d+ uid=\d+ ok=\d+ run_us=\d+ cpu_us=\d+ ", line)
            if not prefix:
                continue
            mixed += 1
            line = prefix.group()
        if line.startswith(("m2v_xt9 ", "m2v_xt10run ", "m2v_cmd10 ", "m2v_xt10host ")) and "m2v_" in line[4:]:
            mixed += 1
            # Multiple decoder processes write stderr concurrently. Retain
            # only a complete prefix, never merge fields from two writers.
            prefix = line[:line.index("m2v_", 4)]
            last = {"m2v_xt10host": "ok", "m2v_cmd10": "err", "m2v_xt10run": "ahead"}
            if not re.search(r"\b" + last.get(line.split()[0], "unused") + r"=\d+\s", prefix):
                continue
            line = prefix
        if line.startswith("m2v_xt9 "):
            pid, lost, *v = map(int, line.split()[1:])
            require(len(v) == 41 and v[1] == v[2] > 0, "incompatible XT9 record")
            scale = v[2] / 1e6
            # Use the monotonic clock anchor of this request, not wall time.
            tx, head, end = (v[31] + (v[k] - v[32]) / scale for k in (4, 12, 29))
            require(tx <= head <= end, "nonmonotonic request")
            requests[pid].append((tx, head, end, v, lost))
        elif line.startswith(("m2v_xt10run ", "m2v_cmd10 ", "m2v_xt10host ")):
            row = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
            key = row["pid"], row["batch"]
            if line.startswith("m2v_xt10run "):
                spans = runs[key[0]]
                require(not spans or spans[-1]["e"] <= row["b"], "overlapping or reordered runs")
                spans.append(row)
            else:
                table = batches if line.startswith("m2v_cmd10 ") else commits
                require(key not in table, f"ambiguous batch {key}")
                table[key] = row
    return requests, runs, batches, commits, mixed


def events(path):
    pids = {int(t) for t in re.findall(r"pid == (\d+)", path.with_suffix(".ready").read_text())}
    require(pids, f"no monitored decoders in {path.name}")
    rx = re.compile(r"\[(\d+)\]\s+\S+\s+(\d+)\.(\d{6}): sched_(switch|wakeup): (.*)")
    rows = defaultdict(list)
    total, count = None, 0
    for line in path.open():
        if line.startswith("#"):
            if "entries-in-buffer" in line:
                total, written = map(int, re.search(r"(\d+)/(\d+)", line).groups())
                require(total == written, f"overwritten trace {path.name}")
            continue
        if not line.strip():
            continue
        cpu, sec, us, kind, args = rx.search(line).groups()
        t = int(sec) * 1000000 + int(us)
        f = dict(re.findall(r"(\w+)=(\S+)", args))
        count += 1
        if kind == "wakeup":
            rows[int(f["pid"])].append((t, "wake", None))
        else:
            prev, nxt = int(f["prev_pid"]), int(f["next_pid"])
            if prev in pids:
                rows[prev].append((t, "out", f["prev_state"]))
            if nxt in pids:
                rows[nxt].append((t, "in", cpu))
    require(total == count, f"incomplete trace {path.name}")
    for pid, flow in rows.items():
        yield pid, sorted(flow, key=lambda r: r[0])


def ready_time(flow, start, end):
    # Count only complete wake -> switch-in or still-runnable -> switch-in spans.
    i = bisect_right(flow, start, key=lambda v: v[0]) - 1
    ready = 0
    while i + 1 < len(flow) and flow[i][0] < end:
        t0, kind, state = flow[i]
        t1, nxt, _ = flow[i + 1]
        if nxt == "in" and (kind == "wake" or (kind == "out" and state.startswith("R"))):
            ready += min(t1, end) - max(t0, start)
        i += 1
    return ready


def target_samples(path):
    # A GPU timestamp record is rate limited and contains only the four
    # costliest encoders. "cb" here is commit.uid, NOT the reusable wire cb.
    samples, counters = {}, {}
    for line in path.open(errors="replace"):
        if line.startswith("m2v_gpu ") and line.rstrip().endswith(" end=gpu") and line.count("m2v_") == 1:
            v = dict(re.findall(r"(\w+)=(\S+)", line))
            if v.get("members") != "1" or "a0" not in v or not int(v["valid"]):
                continue
            key = int(v["pid"]), int(v["cb"])
            samples[key] = None if key in samples else v
        elif line.startswith("m2v_batch11 ") and line.count("m2v_") == 1:
            match = re.fullmatch(r"m2v_batch11 pid=(\d+) thread=ThreadId\((\d+)\) draws=(\d+) "
                                 r"routes=(\d+) reused=(\d+) slots=(\d+) binds=(\d+)\s*", line)
            if not match:
                continue
            pid, tid, d, p, r, s, b = map(int, match.groups())
            require(p >= r and s >= b, "inconsistent renderer totals")
            counters[pid, tid] = dict(draws=d, routes=p, reused=r, slots=s, binds=b, saved=s-b)
    return samples, {f"{p}/{t}": v for (p, t), v in counters.items()}


def breakdown(rows, batches, commits, samples):
    # Attribute one dominant *logged* run per request, deduplicating batches
    # for totals. A whole commit includes work outside the time overlap.
    out = {}
    for r in rows:
        if not r["longest_is_render"] or not r["overlap_us"]:
            continue
        key = r["pid"], max(r["overlap_us"], key=r["overlap_us"].get)
        if key not in out:
            h, b = commits[key], batches[key]
            row = dict(pid=key[0], batch=key[1], uid=h["uid"], requests=0,
                       run_us=h["run_us"], cpu_us=h["cpu_us"],
                       inputs={k: b[k] for k in "n draw offset pipe tex buf same_draw end bytes".split()})
            v = samples.get((key[0], h["uid"]))
            if v:
                row.update(gpu_ns=int(v["gpu_ns"]), work=int(v["work"]),
                           top=[dict(target=v["a"+str(i)], span=v["e"+str(i)],
                                     shaders=v.get("h"+str(i), "")) for i in range(4)
                                if "a"+str(i) in v and "e"+str(i) in v])
            out[key] = row
        out[key]["requests"] += 1
    return list(out.values())


def analyze(folder):
    requests, runs, batches, commits, mixed = parse_host(folder / "host.log")
    seen, selected = set(), set()
    rows = []
    long = 0
    for path in sorted(folder.glob("xt-*.trace")):
        for pid, flow in events(path):
            for tx, head, resume, v, lost in requests[pid]:
                if tx < flow[0][0] or resume > flow[-1][0]:
                    continue
                key = pid, v[4], v[0]
                require(key not in seen, "overlapping capture windows")
                seen.add(key)
                require(not lost and not v[38], "dropped XT9 history")
                if head - tx < 1e6 / 60:
                    continue
                long += 1
                ready = ready_time(flow, tx, head)
                if head - tx - ready < 1e6 / 60:
                    continue
                spans = runs[pid]
                i = bisect_right(spans, v[4], key=lambda r: r["e"])
                overlap = Counter()
                whole = defaultdict(Counter)
                while i < len(spans) and spans[i]["b"] < v[12]:
                    r = spans[i]
                    batch = pid, r["batch"]
                    require(batch in batches and batch in commits, f"missing commit record {batch}")
                    cmd, submit = batches[batch], commits[batch]
                    require(submit["ok"] and all(cmd[k] == submit[k] for k in ("req", "cb")), f"commit mismatch {batch}")
                    require(cmd["mono_us"] == submit["begin"], f"time mismatch {batch}")
                    selected.add(batch)
                    dt = min(v[12], r["e"]) - max(v[4], r["b"])
                    overlap[r["batch"]] += dt * 1e6 / v[2]
                    if v[4] <= r["b"] and r["e"] <= v[12]:
                        whole[r["batch"]].update(calls=r["calls"], cpu_us=r["cpu"],
                                                  bytes=r["bytes"], runs=1)
                    i += 1
                # XT10 omits short runs. Keep unmatched time visible.
                primary = overlap.most_common(1)[0][0] if overlap else None
                # Report only fully contained render runs, with no interpolated
                # command or CPU counts for runs cut by either request edge.
                commit = commits[pid, primary]["begin"] if primary is not None else None
                rows.append(dict(pid=pid, window=path.stem, req=v[0], queued_bytes=v[6],
                                 tx_us=tx, head_us=head, primary=primary,
                                 commit_us=commit, contained=dict(whole.get(primary, {})),
                                 pre_us=head-tx, ready_us=ready, render_us=v[33]*1e6/v[2],
                                 longest_is_render=v[39] == 0xfffffffe, overlap_us=dict(overlap)))
    require(seen, "no complete plane requests")
    fields = "n bytes draw bind pipe buf tex samp offset same_draw same_bind same_state covered err"
    summary = {}
    for pid in sorted({r["pid"] for r in rows}):
        calls = [r for r in rows if r["pid"] == pid]
        unique = [batches[k] for k in sorted(selected) if k[0] == pid]
        summary[pid] = dict(requests=len(calls), batches=len(unique),
                            unmatched=sum(not r["overlap_us"] for r in calls),
                            render_longest=sum(r["longest_is_render"] for r in calls),
                            pre_us=round(sum(r["pre_us"] for r in calls)),
                            render_us=round(sum(r["render_us"] for r in calls)),
                            matched_run_us=round(sum(sum(r["overlap_us"].values()) for r in calls)),
                            batch_totals={k: sum(cmd[k] for cmd in unique) for k in fields.split()})
    samples, recording = target_samples(folder / "host.log")
    return dict(dominant_batches=breakdown(rows, batches, commits, samples), recording=recording,
                interleaved_lines=mixed, complete=len(seen), over_budget=long, over_without_ready=len(rows),
                decoders=summary, requests=rows)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    print(json.dumps(analyze(args.folder), indent=2))
