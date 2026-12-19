#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pair KGSL submissions by context lifetime, timestamp and FIFO."""

import re
from collections import Counter, defaultdict, deque

EVENT = re.compile(r"\[(\d+)\]\s+\S+\s+(\d+\.\d+):\s+(\w+):\s*(.*)")
FIELD = re.compile(r"\b(ctx|ts|rb_id|recovery|result)=([^,\s]+)")
SCOPE = ("safari240", "safari90")


def pairs(trace):
    generation, closed = Counter(), set()
    pending = defaultdict(deque)
    submits, orphans, events, faults, changes = [], [], [], [], []
    first, last = None, None
    bad = Counter()
    total = written = None
    for line in trace:
        if line.startswith("#"):
            counts = re.search(r"entries-in-buffer/entries-written:\s*(\d+)/(\d+)", line)
            if counts:
                total, written = map(int, counts.groups())
            if "LOST" in line:
                bad["lost_marker"] += 1
            continue
        m = EVENT.search(line)
        if not m:
            if line.strip():
                bad["unparsed_line"] += 1
            continue
        cpu, t, event, fields = m.groups()
        t = float(t)
        if last is not None and t < last:
            bad["clock_regression"] += 1
        first = t if first is None else first
        last = t
        events.append((t, event))
        if "fault" in event or "recovery" in event or event == "mark_victim":
            faults.append((t, event))
        if not event.startswith(("kgsl_context_", "adreno_cmdbatch_", "kgsl_issueibcmds")):
            continue
        values = dict(FIELD.findall(fields))
        if event == "kgsl_issueibcmds":
            if values.get("result") not in (None, "0"):
                faults.append((t, "issue_nonzero"))
            continue
        if "ctx" not in values or not values["ctx"].isdigit():
            bad["bad_ctx"] += 1
            continue
        c = int(values["ctx"])
        if event == "kgsl_context_create":
            generation[c] += 1
            closed.discard(c)
            changes.append((t, "create", c, generation[c]))
            continue
        if event == "kgsl_context_destroy":
            changes.append((t, "destroy", c, generation[c]))
            closed.add(c)
            continue
        if event not in ("adreno_cmdbatch_submitted", "adreno_cmdbatch_retired"):
            continue
        if not values.get("ts", "").isdigit():
            bad["bad_ts"] += 1
            continue
        if c in closed:
            # Lost create or late event: never match against the destroyed generation.
            generation[c] += 1
            closed.remove(c)
            bad["implicit_generation"] += 1
        ts = int(values["ts"])
        key = (c, generation[c], ts, values.get("rb_id"))
        if event.endswith("submitted"):
            record = dict(
                ctx=c,
                generation=generation[c],
                ts=ts,
                rb=key[3],
                cpu=int(cpu),
                task=line.split()[0],
                start_s=t,
                retired_s=None,
            )
            submits.append(record)
            pending[key].append(record)
        else:
            if values.get("recovery") not in (None, "none"):
                faults.append((t, "retire_recovery"))
            q = pending.get(key)
            if not q or q[0]["start_s"] > t:
                orphans.append(t)
                continue
            q.popleft()["retired_s"] = t
            if not q:
                del pending[key]
    return dict(
        first=first,
        last=last,
        visible=total,
        written=written,
        submits=submits,
        orphans=orphans,
        lifecycle=changes,
        faults=faults,
        events=events,
        anomalies=dict(bad),
    )


def segment(state, a, b):
    rows = [r for r in state["submits"] if a <= r["start_s"] < b]
    done = [r for r in rows if r["retired_s"] is not None]
    missing = [r for r in rows if r["retired_s"] is None]
    worst = max(done, key=lambda r: r["retired_s"] - r["start_s"], default=None)
    return dict(
        start_s=a,
        end_s=b,
        submitted=len(rows),
        retired=len(done),
        retired_after_window=sum(r["retired_s"] >= b for r in done),
        unpaired=len(missing),
        unpaired_ctx=dict(Counter(r["ctx"] for r in missing)),
        unpaired_first_last_s=[missing[0]["start_s"], missing[-1]["start_s"]] if missing else [],
        orphan_retire_events=sum(a <= t < b for t in state["orphans"]),
        max_retire_ms=round((worst["retired_s"] - worst["start_s"]) * 1000, 3) if worst else None,
        worst=worst,
        faults=dict(Counter(e for t, e in state["faults"] if a <= t < b)),
    )


def coverage(path, state):
    info = path / "percpu.log"
    counters = {}
    if info.is_file():
        for section in re.split(r"(?m)^.*?/per_cpu/cpu(?=\d+$)", info.read_text(errors="replace"))[1:]:
            cpu = section.splitlines()[0].strip()
            counters[cpu] = {
                k: float(v) if "." in v else int(v)
                for k, v in re.findall(
                    r"(?m)^(overrun|commit overrun|oldest event ts|dropped events):\s*([\d.]+)", section
                )
            }
    overrun = sum(x.get("overrun", 0) for x in counters.values())
    clipped = {c: x for c, x in counters.items() if x.get("overrun")}
    gaps = []
    if not counters or any(
        not {"overrun", "commit overrun", "dropped events"} <= set(x) for x in counters.values()
    ):
        gaps.append("per_cpu_counter_missing")
    if any(x.get("commit overrun") or x.get("dropped events") for x in counters.values()):
        gaps.append("dropped_event_or_commit_overrun")
    if state["visible"] is None or state["written"] - state["visible"] != overrun:
        gaps.append("unaccounted_overwrite_or_missing_trace_header")
    if state["anomalies"]:
        gaps.append("malformed_or_out_of_order_trace")
    if any("oldest event ts" not in x for x in clipped.values()):
        gaps.append("overwritten_start_unknown")
    if state["first"] is None:
        raise ValueError("No usable KGSL events in " + str(path))
    safe = max([state["first"]] + [x.get("oldest event ts", 0) for x in clipped.values()])
    return dict(
        visible_entries=state["visible"],
        written_entries=state["written"],
        overwritten=overrun,
        first_event_s=state["first"],
        last_event_s=state["last"],
        overlap_from_s=safe,
        affected_cpus=clipped,
        gaps=gaps,
        anomalies=state["anomalies"],
    )


def measure(path, windows):
    with (path / "kgsl.trace").open(errors="replace") as f:
        data = pairs(f)
    cov = coverage(path, data)
    out = dict(
        trace=str(path / "kgsl.trace"), coverage=cov, context_lifetimes=data["lifecycle"], windows={}
    )
    for name, a, b in windows:
        x = max(a, cov["overlap_from_s"])
        y = min(b, cov["last_event_s"])
        observed = segment(data, a, b)
        overlap = segment(data, x, y) if x < y else None
        complete = not cov["gaps"] and x == a and y == b
        out["windows"][name] = dict(
            observed=observed,
            full_trace_span=complete,
            all_submissions_verified=bool(
                complete
                and observed["submitted"]
                and not observed["unpaired"]
                and not observed["orphan_retire_events"]
                and not observed["faults"]
            ),
            common_trace_interval=overlap,
            event_counts=dict(Counter(e for t, e in data["events"] if a <= t < b)),
        )
    return out
