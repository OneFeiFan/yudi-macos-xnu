#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Score a single B13 run using only the selected export and optional baseline."""

import argparse
import bisect
import collections
import csv
import json
import math
import re
import tempfile
from pathlib import Path
import frame_gaps
import kgsl_audit
import metrics
import window


def delivered(folder, w):
    """measure-display.py semantics. One line per successful new bridge submission."""
    with (folder / "frames.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    idx = {int(r["serial"]): i for i, r in enumerate(rows, 1)}
    require(
        len(idx) == len(rows) > 0 and list(idx) == sorted(idx),
        f"{folder}: duplicate or reversed bridge serial",
    )
    require(
        all((r["source"], r["blit"], r["upload_total"]) == ("shared", "1", "0") for r in rows),
        f"{folder}: bridge copy mismatch",
    )
    checkpoints = []
    for up, sh, serial, idle in re.findall(
        r"host_uploads=(\d+) shared_flips=(\d+) presented=(\d+) idle_repeats=(\d+)",
        (folder / "bridge.log").read_text(),
    ):
        s = int(serial)
        if s in idx:
            require(
                int(up) == 0 and int(sh) - int(idle) == idx[s], f"{folder}: bridge count disagrees at {s}"
            )
            checkpoints.append((s, int(sh), int(idle)))
    require(
        checkpoints and checkpoints[-1][0] == int(rows[-1]["serial"]),
        f"{folder}: no bridge checkpoint through final row",
    )
    pts = [
        (int(r["boottime_ns"]) * 1e-9, int(r["serial"]))
        for r in rows
        if w["start_s"] <= int(r["boottime_ns"]) * 1e-9 < w["end_s"]
    ]
    require(
        w["frame_log_spans_window"] and len(pts) == w["frames"]["observed_new_frames"] > 1,
        "window rows disagree",
    )
    valid = sum(pts[0][1] <= s <= pts[-1][1] for s, _, _ in checkpoints)
    require(valid > 0, f"{folder}: no bridge checkpoint in window")
    dt = sorted(1000 * (b - a) for (a, _), (b, _) in zip(pts, pts[1:]))
    require(dt[0] > 0, "non-monotonic bridge timestamps")

    def q(p):
        return round(dt[math.ceil(p * len(dt)) - 1], 1)

    gaps = [(a, b) for a, b in zip(idx, list(idx)[1:]) if b > a + 1]
    ingaps = [(i, j, round(1000 * (b - a), 3)) for (a, i), (b, j) in zip(pts, pts[1:]) if j > i + 1]
    require(sum(j - i - 1 for i, j, _ in ingaps) == w["frames"]["missing_serials"], "source gap mismatch")
    return dict(
        checked=len(checkpoints),
        inside=valid,
        flips=checkpoints[-1][1],
        idle=checkpoints[-1][2],
        n=len(rows),
        gaps=gaps,
        ingaps=ingaps,
        serial=checkpoints[-1][0],
        new=len(pts),
        fps=round(len(pts) / w["duration_s"], 3),
        p50=q(0.5),
        p95=q(0.95),
        max_ms=q(1),
    )


def fmt(x):
    if x is None:
        return "—"
    if isinstance(x, bool):
        return "是" if x else "否"
    if isinstance(x, (list, tuple)):
        return " / ".join(map(fmt, x)) if x else "无"
    return str(x)


def path(x, name):
    for key in name.split("."):
        x = x.get(key) if isinstance(x, dict) else None
    return x


def require(test, msg):
    if not test:
        raise ValueError(msg)


def txt(p):
    return p.read_text(errors="replace") if p.is_file() else ""


def write(name, obj):
    path = output / name
    body = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2) + "\n"
    with tempfile.NamedTemporaryFile("w", encoding="utf8", dir=output, delete=False) as stream:
        stream.write(body)
    Path(stream.name).replace(path)


def flatten(data):
    if isinstance(data, dict):
        return {str(k): flatten(v) for k, v in data.items()}
    if isinstance(data, (tuple, list)):
        return [flatten(v) for v in data]
    return data


def pct(a, b):
    return round(100 * a / b, 2) if b else None


def events(trace, host):
    """Every timeout is a warning, including outside the nominal Safari windows."""
    phases = []
    for m in re.finditer(r'^(\d+\.\d+) phase="([^"]+)"', txt(trace / "samples.log"), re.M):
        phases.append((float(m[1]), m[2]))
    frames = []
    with (host / "frames.csv").open() as f:
        for row in csv.DictReader(f):
            frames.append((int(row["boottime_ns"]) / 1e9, int(row["serial"])))
    records = []
    counts = collections.Counter()
    for line in txt(trace / "guest-events.log").splitlines():
        m = re.search(r"guest_console_printk=(\d+\.\d+) .*?guest_process=(\S+) guest_event=(\w+)", line)
        if not m:
            continue
        t, proc, kind = float(m[1]), m[2], m[3]
        counts[kind] += 1
        if not kind.endswith("_timeout"):
            continue
        j = bisect.bisect_right(phases, (t, chr(0x10FFFF)))
        k = bisect.bisect_right(frames, (t, math.inf))
        records.append(
            dict(
                time=t,
                phase=phases[j - 1][1] if j else None,
                process=proc,
                kind=kind,
                previous=frames[k - 1] if k else None,
                next=frames[k] if k < len(frames) else None,
                next_new_ms=round((frames[k][0] - t) * 1000, 2) if k < len(frames) else None,
            )
        )
    return dict(events=dict(counts), warnings=records, source=trace.name)


def add_details(row, host, ev):
    a, b = row["start_s"], row["end_s"]
    points = []
    with (host / "frames.csv").open() as f:
        for r in csv.DictReader(f):
            t = int(r["boottime_ns"])
            if a <= t / 1e9 < b:
                points.append(t)
    d = row["delivered"]
    require(len(points) == d["new"] > 1, "bridge interval mismatch")
    intervals = [y - x for x, y in zip(points, points[1:])]
    d["within_60_pct"] = pct(sum(ms * 60 <= 10**9 for ms in intervals), len(intervals))
    d["over_1s"] = sum(x > 10**9 for x in intervals)
    row["warning_count"] = sum(a <= x["time"] < row["page"]["uptime"] for x in ev["warnings"])
    row["page_fps"] = round(row["page"]["page_frames"] / row["page"]["elapsed_s"], 3)
    return flatten(row)


# Only positive evidence from two samples in one period and one process lifetime.
# No inferred zero at attach/start, no merged counters across PID reuse.
RENDER = re.compile(
    r"renderer started client=(\d+) pid=(\d+)\b|"
    r"m2v_render pid=(\d+) mono_us=(\d+) runs=(\d+) calls=(\d+)(?=\s|$)"
)


def series(host):
    render = []
    epochs = collections.Counter()
    for m in RENDER.finditer(host):
        if m[1]:
            epochs[m[2]] += 1
        else:
            render.append((int(m[4]) / 1e6, m[3] + "#" + str(epochs[m[3]]), int(m[5]), int(m[6])))
    expected = host.count("m2v_render pid=")
    issues = []
    if len(render) != expected:
        issues.append(f"m2v_render 解析 {len(render)}/{expected}，有交叉或残行")
    return dict(rust=render, issues=issues)


def delta(rows, a, b, names):
    blocks = []
    last = {}
    resets = accepted = 0
    for t, pid, *values in rows:
        if not a <= t < b:
            continue
        accepted += 1
        z = last.get(pid)
        if z and (z["end_s"] > t or any(x < y for x, y in zip(values, z["end"]))):
            resets += 1
            z = None
        if z is None:
            z = {"id": pid, "start_s": t, "begin": values, "samples": 0}
            last[pid] = z
            blocks.append(z)
        z.update(end_s=t, end=values, samples=z["samples"] + 1)
    total = collections.Counter()
    for z in blocks:
        if z["samples"] < 2:
            continue
        z["diff"] = {k: x - y for k, x, y in zip(names, z["end"], z["begin"])}
        total.update(z["diff"])
    complete = [z for z in blocks if "diff" in z]
    return dict(
        samples=accepted,
        resets=resets,
        segments=blocks,
        paired=len(complete),
        first_s=min((z["start_s"] for z in complete), default=None),
        last_s=max((z["end_s"] for z in complete), default=None),
        **{k: total[k] if complete else None for k in names},
    )


def counters(raw, a, b):
    rust = delta(raw["rust"], a, b, ("runs", "calls"))
    if rust["paired"]:
        rust["avoided"] = rust["calls"] - rust["runs"]
        rust["calls_per_run"] = round(rust["calls"] / rust["runs"], 3) if rust["runs"] else None
        if rust["avoided"] < 0:
            raise ValueError("render calls < runs")
    return dict(start_s=a, end_s=b, rust=rust)


def map_ledger(raw, windows):
    """Numeric m2v_sync nearest preceding marker, matching the A5/A6 convention."""
    pattern = re.compile(
        r"m2v_sync pid=\d+ mono_us=(\d+)|m2v_map client=(\d+) token=(\d+) bytes=(27672576|27688960) heap=(\w+) ranges=\d+ alias=(\d+)|hostcall seq=(\d+) client=(\d+) op=(\d+) arg0=(\d+) arg1=\d+ status=(-?\d+) reply=(-?\d+)/(\d+) errno=(\d+)"
    )
    ledger = {}
    active = {}
    failures = []
    seen = set()
    reused = set()
    sync = None
    for m in pattern.finditer(raw):
        if m[1]:
            sync = int(m[1]) / 1e6
        elif m[2]:
            key = (m[2], m[3])
            if m[3] in seen:
                reused.add(m[3])
            seen.add(m[3])
            item = dict(
                client=m[2], token=m[3], size=int(m[4]), heap=m[5], alias=m[6], time=sync, released=False
            )
            ledger[len(ledger)] = active[key] = item
        elif m[11] != "0" or m[12] != m[13] or m[14] != "0":
            failures.append(m[0])
        elif m[9] == "5":
            entry = active.pop((m[8], m[10]), None)
            if entry is not None:
                entry.update(released=True, release_seq=m[7], release_time=sync)
    imports = dict(re.findall(r"backing token=(\d+) kind=Some\((\w+)\)", raw))
    for v in ledger.values():
        v["imported"] = v["token"] not in reused and imports.get(v["token"]) == "ImportedAsDmaBuf"

    def summarize(rows):
        return dict(
            maps=len(rows),
            aliased=sum(x["heap"] == "system" and x["alias"] == "1" for x in rows),
            released=sum(x["released"] for x in rows),
            unreleased=sum(not x["released"] for x in rows),
            imported=sum(x["imported"] for x in rows),
            errors=len(failures),
        )

    result = {}
    for name, a, b in windows:
        rows = [r for r in ledger.values() if r["time"] and a < r["time"] < b]
        result[name] = dict(
            summarize([x for x in rows if x["size"] == 27672576]), both_sizes=summarize(rows)
        )
    return dict(
        windows=result,
        reused_tokens=sorted(reused),
        records=list(ledger.values()),
        errors=failures,
        malformed_hostcalls=raw.count("hostcall seq=") - sum(bool(m[7]) for m in pattern.finditer(raw)),
    )


def capture(root, run):
    tag = run.removeprefix("combo-ring-")
    host = root / ("yudi-" + run)
    trace = root / "xnu-native-e2e-test/first-fault" / run
    require(host.is_dir() and trace.is_dir(), f"未找到解包目录 {root} 下的 {run} 两棵证据树")
    require(txt(trace / "finished").strip(), "尚无 finished，先等归档完成")
    files = {}
    for k in metrics.KEYS + metrics.OPTIONAL:
        p = (host / k) if (host / k).is_file() else (trace / k)
        if p.is_file():
            files[k] = txt(p)
    meta = metrics.summarize(files)
    write("metrics.json", meta)
    issues = []
    checks = {}
    for k in [
        "incident",
        "guest-fault",
        "ring-fault.log",
        "scanout-fault.log",
        "flip-fault.log",
        "telemetry-loss.log",
    ]:
        if txt(trace / k).strip():
            issues.append(k + " " + txt(trace / k).strip()[:150])
    if meta["missing_files"] or meta["ignored_rows"]:
        issues.append("原始采样缺失或有坏行，见 metrics.json")
    info = events(trace, host)
    if meta["host"].get("drain_failure_counts") and any(meta["host"]["drain_failure_counts"]):
        issues.append("存在非零 drain failures，核对 host-start.bytes 与本次时间段")
    data = series(files["host.log"])
    issues += data["issues"]
    try:
        win = window.report(root, run)
    except (AssertionError, ValueError, KeyError, OSError, StopIteration) as exc:
        win = {"error": str(exc) or type(exc).__name__}
        issues.append("窗口样本完整性待核对")
    snapshots = win.get("host_cumulative_snapshots", [])
    if len(snapshots) >= 2:
        first, last = snapshots[0], snapshots[-1]
        keys = ["offers", "granted", "misses"]
        if all(u[k] <= v[k] for k in keys for u, v in zip(snapshots, snapshots[1:])):
            win["deltas"] = {k: last[k] - first[k] for k in keys}
            win["last_pinned"] = last["pinned"]
        else:
            issues.append("window handoff 计数回退")
    if not win.get("guest_binary"):
        issues.append("缺 Y10_INSTALLED 插件安装见证")
    elif not win.get("loaded_path_observed"):
        issues.append("插件加载路径未确认，需另核当前启动加载证据")
    if not win.get("sample_records"):
        issues.append("缺 WindowServer 窗口交接样本")
    elif not win.get("process_matches"):
        issues.append("窗口样本 PID 与插件安装见证不符")
    if len(snapshots) < 2:
        issues.append("映射层窗口交接不足两个累计快照")
    write("windows.json", win)
    check_start = re.search(
        r"^(\d+(?:\.\d+)?) note .*?\banchor guest_epoch_s=", files.get("guest-events.log", ""), re.M
    )
    capture_start = float(check_start[1]) if check_start else meta["capture"]["start_s"]
    if not check_start:
        issues.append("无 anchor，整轮仅取使用量采样区间")
    capture_end = float(txt(trace / "finished").strip())
    whole = counters(data, capture_start, capture_end)
    write("samples.json", dict(all=whole, series=data, warning_log=info))
    if not whole["rust"]["paired"]:
        issues.append("Rust 缺同代首末计数点")
    elif not whole["rust"]["calls"]:
        issues.append("整轮 Rust 采样未见定长命令增长")
    if (trace / "incident").exists() or (trace / "guest-fault").exists():
        write("incomplete.json", dict(run=run, issues=issues, events=info["events"]))
        raise ValueError(
            "已锁存首故障，不能按完整通过计分。见 metrics.json、samples.json 与 incomplete.json"
        )
    periods = []
    for sec in (240, 90):
        key = "safari" + str(sec)
        w = meta.get(key)
        require(
            w and w.get("start_exact") and w.get("page"),
            f"{sec} 秒缺精确开始或结束回执。核对 host-during.log 的 YD_MET 与 run{sec}.log，不拼接或估算",
        )
        a, b = w["start_s"], w["page"]["uptime"]
        require(
            capture_start <= a < b <= capture_end and (not periods or periods[-1][2] < a),
            f"{key} 顺序或采集边界不符",
        )
        periods.append((key, a, b))
    gpu = kgsl_audit.measure(trace, periods + [("capture", capture_start, capture_end)])
    write("kgsl.json", gpu)
    ledger = map_ledger(files["host.log"], periods)
    write("maps.json", ledger)
    if ledger["reused_tokens"] or ledger["malformed_hostcalls"]:
        issues.append("映射重复 token 或 hostcall 残行，核对 maps.json")
    for name in [
        "prelock.png",
        "lock3.png",
        "lock9.png",
        "wake.png",
        "wake2.png",
        "unlocked.png",
        "unlock-submit.time",
        "unlocked.geometry",
        "video-before.png",
        "video-after.png",
    ]:
        checks[name] = (host / name).is_file() and (host / name).stat().st_size > 0
    if not all(checks.values()):
        issues.append("缺少文件 " + "、".join(k for k, v in checks.items() if not v))
    data_rows = {}
    for name, a, b in periods:
        sec = int(name[6:])
        w = meta[name]
        p = w["page"]
        v = w.get("video") or {}
        delivery = {}
        try:
            delivery = delivered(host, w)
        except (ValueError, KeyError, AssertionError, TypeError, OSError) as exc:
            issues.append(f"{sec}s 桥端无法完整交叉核对，{exc}")
        page_ok = (
            w.get("target_invalid") is False
            and p["status"] == "completed"
            and p["errors"] == 0
            and p["webgl"] == "ready"
            and p["elapsed_s"] >= sec
            and p["page_frames"] > 0
            and p["webgl_frames"] > 0
            and (sec != 240 or bool(w["restore_advanced"]))
        )
        video_ok = bool(
            v.get("completion_count") == 1
            and v.get("witnessed_4k_x420_two_planes")
            and v.get("x420_frames")
            and v["x420_frames"] == v["observed_frames"]
            and "ok=1 reason=ended" in (v.get("receipt") or "")
            and "duration=22.000" in v["receipt"]
            and a <= v["done_s"] < b
            and v["label"] == ("before" if sec == 240 else "after")
        )
        frame_ok = bool(
            delivery
            and w.get("frame_log_spans_window")
            and w["frames"].get("all_recorded_shared_one_blit_zero_upload")
        )
        row = dict(
            w,
            id=run,
            page_ok=page_ok,
            video_ok=video_ok,
            frame_ok=frame_ok,
            delivered=delivery,
            kgsl=gpu["windows"][name],
            coverage=gpu["coverage"],
            maps=ledger["windows"][name],
            pools=meta["pools"],
            telemetry=counters(data, a, b),
        )
        if delivery:
            row = add_details(row, host, info)
        for ok, thing in [
            (page_ok, "页面或恢复"),
            (video_ok, "x420 回执"),
            (frame_ok, "共享单拷贝"),
            (row["kgsl"]["all_submissions_verified"], "KGSL 覆盖或配对"),
            (row["telemetry"]["rust"]["paired"], "Rust 首末采样"),
        ]:
            if not ok:
                issues.append(f"{sec}s {thing}待核对")
        data_rows["B13-" + str(sec)] = row
    return dict(
        rows=data_rows,
        runs={tag: info},
        issues=issues,
        checks=checks,
        all=whole,
        window=win,
        lock=txt(host / "lock-times.log"),
        coverage=gpu["coverage"],
        capture_gpu=gpu["windows"]["capture"],
        pool=meta["pools"],
        capture_dma=meta["capture"]["dma"],
        full_errors=len(ledger["errors"]),
    )


def value(row, keys):
    return " / ".join(fmt(path(row, k)) for k in keys.split()).replace("|", "／")


def report(now, baseline):
    h = ["# B13 组合验收", "", "本轮数据来自同一启动会话。显示桥的交付率与物理面板刷新率分别统计。", ""]
    rows = now["rows"]
    h += ["## 证据核对", ""]
    h.extend(
        ["- " + x for x in now["issues"]]
        or ["自动检查未列出缺口。仍需人工复核截图、实际交互和本轮产物加载。"]
    )
    for sec in (240, 90):
        runs = [rows["B13-" + str(sec)]]
        labels = ["本轮"]
        if baseline:
            runs.insert(0, baseline["rows"]["B13-" + str(sec)])
            labels.insert(0, "对照")
        h += [
            "",
            f"## Safari {sec} 秒",
            "",
            "| 指标 | " + " | ".join(labels) + " |",
            "|---|" + "---:|" * len(labels),
        ]
        for title, keys in [
            ("开始 / 完成回执 s", "start_s page.uptime"),
            ("页面有效 / 恢复推进", "page_ok restore_advanced"),
            ("视口 / 隐藏 s / 视口变更", "page.viewport page.hidden_s window_changes"),
            ("页面帧 / WebGL 帧 / 错误", "page.page_frames page.webgl_frames page.errors"),
            ("页面时长 s / 页面 fps", "page.elapsed_s page_fps"),
            ("桥提交新帧 / fps", "delivered.new delivered.fps"),
            ("提交间隔 P50 / P95 / 最大 ms", "delivered.p50 delivered.p95 delivered.max_ms"),
            ("≤16.67 ms 占比 % / 超过 1 s 次数", "delivered.within_60_pct delivered.over_1s"),
            ("首末序号 / 桥计数核对点", "frames.first_serial frames.last_serial delivered.inside"),
            (
                "重复 / 缺序 / 逆序 / 拷贝异常",
                "frames.duplicate_rows frames.missing_serials frames.reversed_serials frames.bad_copy_rows",
            ),
            ("桥计数核对与共享单拷贝", "frame_ok"),
            ("4K 双平面 22 s / 观察帧 / x420", "video_ok video.observed_frames video.x420_frames"),
            ("CPU 样本 / 时长 s / 整机 %", "cpu.samples cpu.duration_s cpu.android_pct"),
            ("宿主 / 桥 / Anland %", "cpu.host_family_pct cpu.bridge_pct cpu.anland_pct"),
            ("四 vCPU 总和 / 覆盖 %", "vcpu.four_vcpu_pct vcpu.window_coverage_pct"),
            ("宿主 RSS 合计峰值 / 最低可用 MiB", "cpu.host_rss_sum_peak_mib cpu.min_available_mib"),
            ("DMA 起 / 峰 / 末 MiB", "dma.begin_mib dma.peak_mib dma.end_mib"),
            ("DMA 峰值阶段 / 对象数", "dma.peak_phase dma.count_at_peak"),
            ("DMA 末五次中位 / 自峰回落 MiB", "dma.last5_median_mib dma.peak_minus_last5_mib"),
            ("大映射 / system alias / 导入", "maps.maps maps.aliased maps.imported"),
            ("已解除 / 窗末后仍未核销", "maps.released maps.unreleased"),
            (
                "全日志 hostcall 错误 / 池预算拒绝 / 页组拒绝",
                "maps.errors pools.rejected_budget.max pools.rejected_page_group.max",
            ),
            ("窗内普通超时", "warning_count"),
            ("KGSL 充分覆盖 / 全部核销", "kgsl.full_trace_span kgsl.all_submissions_verified"),
            (
                "提交 / 退役 / 其中窗后退役",
                "kgsl.observed.submitted kgsl.observed.retired kgsl.observed.retired_after_window",
            ),
            (
                "未配对 / 孤立退役 / 最慢退役 ms",
                "kgsl.observed.unpaired kgsl.observed.orphan_retire_events kgsl.observed.max_retire_ms",
            ),
            ("KGSL 异常", "kgsl.observed.faults"),
        ]:
            h.append("| " + title + " | " + " | ".join(value(w, keys) for w in runs) + " |")
        if runs[-1].get("delivered"):
            for label, ref in zip(labels, runs[:-1]):
                changes = []
                for k, metric in [
                    ("page.page_frames", "页面"),
                    ("page.webgl_frames", "WebGL"),
                    ("delivered.new", "桥新帧"),
                    ("delivered.p95", "P95"),
                    ("cpu.host_family_pct", "宿主 CPU"),
                    ("vcpu.four_vcpu_pct", "vCPU"),
                ]:
                    x, y = path(ref, k), path(runs[-1], k)
                    if x and y is not None:
                        changes.append(f"{metric} {(y / x - 1) * 100:+.2f}%")
                h += ["", f"B13 相对 {label}，" + "，".join(changes) + "。"]
    whole = now["all"]
    w = now["window"]
    parts = [rows["B13-240"]["telemetry"], rows["B13-90"]["telemetry"], whole]
    h += ["", "## B13 直接路径计数", "", "| 指标 | 240 秒 | 90 秒 | 采集全段 |", "|---|---:|---:|---:|"]
    for title, keys in [
        ("回执窗口 s", "start_s end_s"),
        ("Rust 样本 / 有效段 / 重置", "rust.samples rust.paired rust.resets"),
        ("各 PID 可配对采样的最早 / 最晚 s", "rust.first_s rust.last_s"),
        ("定长命令 / 批入口 / 少跨 ABI 次数", "rust.calls rust.runs rust.avoided"),
        ("命令数每批", "rust.calls_per_run"),
    ]:
        h.append("| " + title + " | " + " | ".join(value(r, keys) for r in parts) + " |")
    counts = w.get("sample_receipt_windows", {})
    h += [
        "",
        f"WindowServer 在 240 秒 / 90 秒 / 其他时段的样本各为 {counts.get('safari240', 0)} / {counts.get('safari90', 0)} / {counts.get('other', 0)} 条。"
        if w.get("sample_records")
        else "缺少可定位的窗口样本。",
    ]
    h += [
        "",
        f"WindowServer 样本 {value(w, 'sample_records')} 条，见证活跃字节 {value(w, 'witness_only_active_bytes')}。映射层 offer / grant / miss 差分为 {value(w, 'deltas.offers deltas.granted deltas.misses')}，末次 pinned 为 {value(w, 'last_pinned')}。加载路径见证 / PID 一致为 {value(w, 'loaded_path_observed process_matches')}。",
        "",
        f"整轮 KGSL 可用范围 {value(now, 'coverage.overlap_from_s coverage.last_event_s')} s，覆写 {value(now, 'coverage.overwritten')} 条，缺口 {value(now, 'coverage.gaps')}，有效事件内异常 {value(now, 'capture_gpu.observed.faults')}。",
        "",
        f"整轮 DMA 起 / 峰 / 末 / 距峰回落为 {value(now, 'capture_dma.begin_mib capture_dma.peak_mib capture_dma.end_mib capture_dma.peak_minus_last5_mib')} MiB。",
        "",
        "## 普通告警",
        "",
        "| 采集 | uptime s | 最近采样阶段 | 进程 | 事件 | 后续新帧序号 / 间隔 ms |",
        "|---|---:|---|---|---|---|",
    ]
    for name, run in now["runs"].items():
        for x in run["warnings"]:
            next_id = x["next"][1] if x.get("next") else None
            h.append(
                f"| {name} | {x['time']} | {fmt(x['phase'])} | {x['process']} | {x['kind']} | {fmt(next_id)} / {fmt(x['next_new_ms'])} |"
            )
        h += [f"| {name} 合计 | | | | {len(run['warnings'])} | |"]
    h += [
        "",
        "## 统计口径与人工边界",
        "",
        "- 桥帧、CPU 和 DMA 按标称窗口。页面按完成回执，映射、KGSL 和直接路径按开始至实际完成。页面计数、桥成功提交、面板显示是不同阶段。隐藏和恢复会拉长最大间隔，不补缺序。",
        "- 进程和四 vCPU 以单核为 100%，整机以全机为 100%。RSS 含共享页，DMA 峰值减末五次中位只能说明总量回落。大映射限 27,672,576 字节，按最近 m2v_sync 近似定位，按 client 和 token 核销至日志末，双尺寸另见 maps.json。",
        "- Rust 只计同 PID 同一代首末有效计数点之间的增量，对单采样、重置和未覆盖头尾不外推。仅替代定长命令的 C ABI 调用，不能据此推算节省时间。",
        "- 窗口样本仅证明只读别名建立和代次核对，字节数只含抽样行。映射层增量取 host-start.bytes 之后首末累计快照，可能含停采后的活动。不能从授予次数推算成功绘制。见 samples.json 和 windows.json。",
        "- 全程帧序、单拷贝和长间隔（含锁屏和最小化）见同目录 frame-gaps.md，另用 frame_gaps.py 生成。",
        "- 警告阶段取最近此前 samples.log，下一帧只证明后续提交。请复核视口、锁屏静置、唤醒、解锁后的实际交互、画面和产物匹配。全量时间线与故障证据优先。",
        "",
    ]
    if not now["capture_gpu"]["full_trace_span"]:
        h.append("整轮统计只覆盖已记录的 KGSL 事件，事件时间范围未覆盖采集全部起止边界。")
    return "\n".join(h)


def main():
    global output
    if not __debug__:
        raise SystemExit("Run without -O to preserve evidence checks")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("evidence", type=Path)
    p.add_argument("--run", required=True)
    p.add_argument("--session", required=True)
    p.add_argument("--output", type=Path, required=True)
    p.add_argument("--baseline", type=Path, help="Prior B13 score.json")
    args = p.parse_args()
    frame_gaps.validate_export(args.evidence, args.run, args.session)
    output = args.output
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    baseline = json.loads(args.baseline.read_text())["current"] if args.baseline else None
    current = capture(args.evidence, args.run)
    full = frame_gaps.audit(args.evidence, args.run)
    write("frame-gaps.json", full)
    write("frame-gaps.md", frame_gaps.render(full))
    checks = full["checks"]
    if not checks["through_capture_last"] or any(
        checks[k] for k in ("anomalies", "bridge_errors", "unplaced_lines", "incident", "guest_fault")
    ):
        current["issues"].append("全程帧记录不完整或异常，检查 frame-gaps.json")
    observed = current["capture_gpu"]["observed"]
    if (
        observed["unpaired"]
        or observed["faults"]
        or observed["orphan_retire_events"]
        or current["coverage"]["gaps"]
    ):
        current["issues"].append("KGSL 有未配对事件、故障或采集中断")
    if not current["capture_gpu"]["full_trace_span"]:
        print("Coverage ends at last observed KGSL event. Check the unobserved tail separately.")
    write("score.json", dict(current=current))
    write("report.md", report(current, baseline))
    print(output / "report.md")
    for k, w in current["rows"].items():
        print(
            k,
            value(
                w,
                "page.page_frames page.webgl_frames video.x420_frames delivered.new delivered.fps delivered.p50 delivered.p95",
            ),
        )
    for msg in current["issues"]:
        print("CHECK", msg)
    if current["issues"]:
        raise SystemExit(2)


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, AssertionError, KeyError) as exc:
        raise SystemExit("未完成计分，" + str(exc))
