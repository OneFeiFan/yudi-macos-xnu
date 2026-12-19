#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Replay shared-frame and Safari intervals from one local B13 capture."""

import argparse
import bisect
import collections
import csv
import io
import json
import math
from pathlib import Path
import re

NS = 1_000_000_000


def read(path):
    return path.read_text(errors="replace") if path.is_file() else ""


def check(cond, msg):
    if not cond:
        raise ValueError(msg)


def sec(n):
    return n / NS


def stamp(text):
    a, _, b = text.partition(".")
    return int(a) * NS + int((b + "000000000")[:9])


def rank(values, fraction):
    return round(sorted(values)[math.ceil(fraction * len(values)) - 1] / 1e6, 3) if values else None


def scan(host, trace):
    baseline = read(trace / "baseline.log")
    x = re.search(r"^uptime=(\d+(?:\.\d+)?)\b", baseline, re.M)
    samples = [
        (stamp(t), phase)
        for t, phase in re.findall(r'^(\d+\.\d+) phase="([^"]+)"', read(trace / "samples.log"), re.M)
    ]
    check(x or samples, "缺 baseline uptime 和 samples.log，无法确定全段起点")
    a = stamp(x[1]) if x else samples[0][0]
    check(re.fullmatch(r"\d+(?:\.\d+)?", read(trace / "finished").strip()), "缺 finished 时刻")
    b = stamp(read(trace / "finished").strip())
    check(b > a, "采集起止顺序异常")
    records, errors, malformed, seen, history = [], [], [], set(), {}
    with (host / "frames.csv").open(errors="replace", newline="") as f:
        csvrows = csv.reader(f)
        check(
            next(csvrows, None) == ["boottime_ns", "serial", "source", "blit", "upload_total"],
            "frames.csv 列不符",
        )
        for row in csvrows:
            if len(row) != 5 or not row[0].isdigit() or not row[1].isdigit():
                malformed.append(csvrows.line_num)
                continue
            n, s = int(row[0]), int(row[1])
            idx = len(records) + 1
            flag = []
            if row[2:] != ["shared", "1", "0"]:
                flag.append("copy")
            if s in seen:
                flag.append("duplicate")
            if records:
                pn, ps, _ = records[-1]
                if n <= pn:
                    flag.append("timestamp")
                if s < ps:
                    flag.append("reverse")
                if s > ps + 1:
                    flag.append("missing")
            seen.add(s)
            history[s] = idx
            if flag and (a <= n < b or (records and records[-1][0] < b <= n and "missing" in flag)):
                errors.append(
                    dict(
                        line=csvrows.line_num,
                        time=sec(n),
                        serial=s,
                        flags=flag,
                        prior_serial=records[-1][1] if records else None,
                        copy=row[2:],
                        crosses_edge=not (a <= n < b and records and a <= records[-1][0] < b),
                    )
                )
            records.append((n, s, row[2:] == ["shared", "1", "0"]))
    check(records, "空 frames.csv")
    check(
        all(v[0] > u[0] for u, v in zip(records, records[1:])),
        "frames.csv 时刻未递增，不能对齐 Safari，检查源文件",
    )
    checks = []
    bridge_errors = []
    for m in re.finditer(
        r"host_uploads=(\d+) shared_flips=(\d+) presented=(\d+) idle_repeats=(\d+)",
        read(host / "bridge.log"),
    ):
        up, flips, s, idle = map(int, m.groups())
        if s in history:
            n = records[history[s] - 1][0]
            if up or flips - idle != history[s]:
                bridge_errors.append(
                    dict(serial=s, flips=flips, idle=idle, uploads=up, expected=history[s])
                )
            else:
                checks.append((n, s))
    inside = [s for n, s in checks if a <= n < b]
    rows = [r for r in records if a <= r[0] < b]
    check(len(rows) > 1, "全段无足够帧")
    tail = checks[-1][1] if checks else None
    status = dict(
        start_source="baseline.log uptime" if x else "first samples.log",
        end_source="finished",
        first_file_serial=records[0][1],
        last_file_serial=records[-1][1],
        file_rows=len(records),
        file_bad_copy=sum(not r[2] for r in records),
        unplaced_lines=malformed,
        anomalies=errors,
        checkpoint_count=len(inside),
        last_matched_serial=tail,
        bridge_errors=bridge_errors,
        through_capture_last=bool(inside and rows[-1][1] in inside),
        previous_csv_present=records[0][0] <= a,
        next_csv_present=records[-1][0] >= b,
        csv_tail_to_finish_s=round(sec(b - rows[-1][0]), 6),
        source="shared/1/0",
        incident=read(trace / "incident").strip(),
        guest_fault=read(trace / "guest-fault").strip(),
    )
    return a, b, records, samples, status


def interval(rows, a, b):
    selected = [(n, s, ok) for n, s, ok in rows if a <= n < b]
    valid = []
    seen = set()
    for n, s, ok in selected:
        if s not in seen:
            valid.append((n, s))
        seen.add(s)
    adjacent = list(zip(selected, selected[1:]))
    dt = [v[0] - u[0] for u, v in zip(valid, valid[1:])]
    return dict(
        start=sec(a),
        end=sec(b),
        seconds=round(sec(b - a), 6),
        rows=len(selected),
        unique=len(valid),
        fps=round(len(valid) * NS / (b - a), 4),
        first=valid[0][1] if valid else None,
        last=valid[-1][1] if valid else None,
        bad_copy=sum(not q for _, _, q in selected),
        duplicates=len(selected) - len(valid),
        reversed=sum(v[1] < u[1] for u, v in adjacent),
        missing=sum(max(0, v[1] - u[1] - 1) for u, v in adjacent),
        p50=rank(dt, 0.50),
        p95=rank(dt, 0.95),
        maximum=rank(dt, 1),
        gaps_1s=sum(x >= NS for x in dt),
    )


def parse_events(host, run, a, b):
    web = collections.defaultdict(list)
    win = []
    video = collections.defaultdict(list)
    for line in read(host / "host-during.log").splitlines():
        m = re.match(r"^\[\s*(\d+\.\d+)\].*?darwin console:\s+(.*)$", line)
        if not m:
            continue
        t = stamp(m[1])
        msg = m[2].strip()
        if not a <= t < b:
            continue
        page = re.fullmatch(
            r"YD_MET (240|90) (\S+) (\S+) ([\d.]+) (\d+) (\d+) (\S+) (\d+) ([\d.]+) (\S+) (\d+) (\d+)",
            msg,
        )
        if page:
            web[int(page[1])].append(
                dict(
                    ns=t,
                    t=sec(t),
                    event=page[2],
                    status=page[3],
                    elapsed=float(page[4]),
                    page=int(page[5]),
                    gl=int(page[6]),
                    errors=int(page[8]),
                    hidden=float(page[9]),
                    view=page[11] + "x" + page[12],
                )
            )
        geo = re.search(r"WIN_" + re.escape(run) + r"-(\S+) ((?:-?\d+ ){9}-?\d+)$", msg)
        if geo:
            pid, front, count, wid, *_ = map(int, geo[2].split())
            win.append(dict(ns=t, t=sec(t), kind=geo[1], pid=pid, front=front, count=count, window=wid))
        launch = re.search(
            r"/" + re.escape(run) + r"\s+&&\s+/bin/sh runner.sh video-(before|after)\s*$", msg
        )
        if launch:
            video[launch[1]].append((t, "launch", msg))
        done = re.match(r"YUDI_COMBO_PLAYBACK (before|after) YUDI_PLAYBACK_DONE\b", msg)
        if done:
            video[done[1]].append((t, "done", msg))
    return web, win, video


def page_name(p):
    return (
        f"{p['t']:.6f} {p['event']} T+{p['elapsed']} P{p['page']} G{p['gl']} H{p['hidden']}"
        if p
        else "—"
    )


def safari(period, pages, win, movie, rows, phases):
    starts = [p for p in pages if p["event"] == "start" and p["status"] == "running"]
    ends = [p for p in pages if p["event"] == "finish" and p["status"] == "completed"]
    check(len(starts) == len(ends) == 1, f"{period}s 起止不是唯一完成回执")
    start = starts[0]["ns"]
    end = ends[0]["ns"]
    check(end > start and ends[0]["elapsed"] >= period, f"{period}s 页面时长不足")
    pages = sorted((q for q in pages if start <= q["ns"] <= end), key=lambda p: p["ns"])
    markers = [q for q in win if start <= q["ns"] <= end]
    transitions = [q for q in pages if q["event"] == "visibility" and q["status"] == "running"]
    hide = []
    for p, q in zip(transitions, transitions[1:]):
        dh = q["hidden"] - p["hidden"]
        if dh > 0 and abs(dh - sec(q["ns"] - p["ns"])) < 2:
            hide.append((p["ns"], q["ns"]))
    movie = [x for x in movie if start <= x[0] <= end]
    launch = next((t for t, event, _ in movie if event == "launch"), None)
    done = next((t for t, event, _ in movie if event == "done"), None)
    phases = sorted(phases)

    def label(t):
        i = bisect.bisect_right(phases, (t, chr(0x10FFFF)))
        return phases[i - 1][1] if i else "—"

    def overlap(x, y, u, v):
        return max(0, min(y, v) - max(x, u))

    gaps = []
    for (x, i, _), (y, j, _) in zip(rows, rows[1:]):
        if y - x < NS or not overlap(x, y, start, end):
            continue
        before = next((p for p in reversed(pages) if p["ns"] <= x), None)
        after = next((p for p in pages if p["ns"] >= y), None)
        inside = [p for p in pages if x < p["ns"] < y]
        masked = sum(overlap(x, y, u, v) for u, v in hide)
        geos = [
            f"{q['kind']}@{q['t']:.3f}({q['count']})"
            for q in markers
            if x - 3 * NS <= q["ns"] <= y + 3 * NS
        ]
        marks = [f"{label(x)}"] + [
            f"{phase}@{sec(t):.2f}" for t, phase in phases if x < t < y and phase != label(t - 1)
        ]
        in_video = overlap(x, y, launch, launch + 22 * NS) if launch else None
        gaps.append(
            dict(
                seconds=period,
                begin=sec(x),
                end=sec(y),
                serial_from=i,
                serial_to=j,
                delta_ms=round((y - x) / 1e6, 3),
                window_ms=round(overlap(x, y, start, end) / 1e6, 3),
                edge=not (start <= x and y < end),
                start_offset=round(sec(x - start), 4),
                end_offset=round(sec(y - start), 4),
                hidden_ms=round(masked / 1e6, 3) if hide or not transitions else None,
                video_nominal_ms=round(in_video / 1e6, 3) if in_video is not None else None,
                video_notice_ms=round(overlap(x, y, launch, done) / 1e6, 3) if launch and done else None,
                stages=" → ".join(marks),
                near_window=" / ".join(geos) or "—",
                before=page_name(before),
                inside=" / ".join(map(page_name, inside)) or "—",
                after=page_name(after),
            )
        )
    return dict(
        receipt=interval(rows, start, end),
        nominal=interval(rows, start, start + period * NS),
        pages=pages,
        geometry=markers,
        hidden=[(sec(x), sec(y)) for x, y in hide],
        visibility_events=len(transitions),
        movie=movie,
        video_launch=sec(launch) if launch else None,
        video_done=sec(done) if done else None,
        gaps=gaps,
    )


def audit(root, run, periods=(240, 90)):
    host = root / ("yudi-" + run)
    trace = root / "xnu-native-e2e-test/first-fault" / run
    check(host.is_dir() and trace.is_dir(), "未找到 " + run + " 的同名两棵导出目录")
    a, b, rows, phases, status = scan(host, trace)
    web, win, mov = parse_events(host, run, a, b)
    windows = {
        str(k): safari(k, web[k], win, mov["before" if k == 240 else "after"], rows, phases)
        for k in periods
    }
    locks = [
        (kind, stamp(t), int(s))
        for kind, t, s in re.findall(
            r"^(\w+)\s+(\d+\.\d+)\s+\d+,(\d+),", read(host / "lock-times.log"), re.M
        )
    ]
    spans = {"capture": interval(rows, a, b)}
    if locks and "90" in windows:
        point = round(windows["90"]["receipt"]["start"] * NS)
        if a <= locks[0][1] < point < b:
            spans["lock_to_90"] = interval(rows, locks[0][1], point)
    if "240" in windows and "90" in windows:
        check(windows["240"]["receipt"]["end"] < windows["90"]["receipt"]["start"], "时间窗串线")
    spans.update(
        {
            k + "s " + name: window[name]
            for k, window in windows.items()
            for name in ("nominal", "receipt")
        }
    )
    return dict(
        run=run,
        spans=spans,
        checks=status,
        windows=windows,
        lock_snapshots=[(kind, sec(t), s) for kind, t, s in locks],
        unlock_submit=read(host / "unlock-submit.time").strip(),
        unlocked_geometry=read(host / "unlocked.geometry").strip()[:300],
    )


def render(z):
    c = z["checks"]
    rows = [
        "# 全程共享帧与 Safari 长间隔",
        "",
        "基于 "
        + z["run"]
        + "，起点取 "
        + c["start_source"]
        + "，终点取 finished。包含锁屏、静置、视频和窗口最小化，未删任何空档。",
        "",
        "| 区间 | uptime 起止 s | 时长 s | 记录 / 唯一序号 | 显示桥新帧率 FPS | 首末序号 | shared/1/0 异常 | 重复 / 逆序 / 缺序 | P50 / P95 / 最大 ms | ≥1s |",
        "|---|---|---:|---:|---:|---|---:|---:|---:|---:|",
    ]
    for title, v in z["spans"].items():
        rows.append(
            f"| {title} | {v['start']:.6f}–{v['end']:.6f} | {v['seconds']:.6f} | {v['rows']} / {v['unique']} | {v['fps']} | {v['first']}–{v['last']} | {v['bad_copy']} | {v['duplicates']} / {v['reversed']} / {v['missing']} | {v['p50']} / {v['p95']} / {v['maximum']} | {v['gaps_1s']} |"
        )
    rows += [
        "",
        f"桥接计数核对 {c['checkpoint_count']} 个采集内时点，末个匹配序号 {c['last_matched_serial']}，采集末帧已匹配 {c['through_capture_last']}。全文件 {c['file_rows']} 行，桥计数不符 {len(c['bridge_errors'])} 处，无法定位时刻的坏行 {len(c['unplaced_lines'])} 行。末次新帧到 finished 相差 {c['csv_tail_to_finish_s']} 秒。",
        "",
        "采集全段不含首尾无对应帧的时间差分位，分母保留首尾时长。nominal 为页面开始至标称秒数，receipt 至结束回执。lock_to_90 为锁屏准备至下一段页面开始，包含唤醒和恢复等待。桥提交帧未证明面板显示次数。",
    ]
    if c["incident"] or c["guest_fault"]:
        rows += ["", "存在首故障标志，本表不可用于认定连续验收通过。"]
    for x in c["anomalies"][:20]:
        rows += [
            "",
            f"- t={x['time']:.6f}，序号 {x['prior_serial']} → {x['serial']}，{', '.join(x['flags'])}，{x['copy']}，跨采集边界 {x['crosses_edge']}。",
        ]
    if z["lock_snapshots"]:
        rows += [
            "",
            "锁屏记录的 CSV 尾部序号可能滞后，以下取各截图标签的记录值。",
            "",
            "，".join(f"{k}@{t:.2f} #{s}" for k, t, s in z["lock_snapshots"]) + "。",
        ]
    rows += [
        "",
        "## 所有与 Safari 回执窗口重叠的 ≥1 秒连续间隔",
        "",
        "P 为页面累计帧，G 为 WebGL 累计帧，H 为页面累计隐藏秒数。T+ 来自页面计时。两侧列是最近外部页面回执，区间内回执单列。跨界行包含窗外部分，不能把整行归给 Safari。几何证据取空档前后各 3 秒，括号内为窗口数量。",
        "",
        "视频起点取对应 runner.sh video 命令回显。22 秒为标称片长，实际播放起点和终点未逐帧对齐。DONE 为批量回执时刻。隐藏重叠只采用成对 visibility 回执和累计隐藏秒数核对，未确认时只保留阶段、几何与回执证据。",
    ]
    for k, d in z["windows"].items():
        rows += [
            "",
            f"### {k} 秒",
            "",
            f"隐藏区间 {d['hidden'] or '未识别'}，visibility 行数 {d['visibility_events']}。视频命令 {d['video_launch'] or '缺失'} s，DONE 回显 {d['video_done'] or '缺失'} s。",
            "",
        ]
        if not d["gaps"]:
            rows += ["无相邻提交间隔达到 1 秒。"]
        for item in d["gaps"]:
            typ = "跨边界" if item["edge"] else "窗内"
            rows.append(
                f"- {item['begin']:.6f}–{item['end']:.6f} s，序号 {item['serial_from']} → {item['serial_to']}，完整 {item['delta_ms']} ms，{typ}交集 {item['window_ms']} ms。"
            )
            rows.append(f"  - 阶段 {item['stages']}。几何 {item['near_window']}。")
            rows.append(
                f"  - 与隐藏 / 标称视频 / 视频命令至 DONE 重叠 {item['hidden_ms']} / {item['video_nominal_ms']} / {item['video_notice_ms']} ms。"
            )
            rows.append(f"  - 前 {item['before']}，期间 {item['inside']}，后 {item['after']}。")
    return "\n".join(rows) + "\n"


def validate_export(root, run, session):
    check(re.fullmatch(r"combo-ring-[A-Za-z0-9_.-]+", run), "Invalid combo run name")
    for folder, prefix, expected in (
        (root, "yudi-combo-ring-", "yudi-" + run),
        (root / "xnu-native-e2e-test/first-fault", "combo-ring-", run),
    ):
        names = {p.name for p in folder.glob(prefix + "*") if p.is_dir()}
        check(names == {expected}, f"Expected one matching run {expected}, got {sorted(names)}")
    baseline = root / "xnu-native-e2e-test/first-fault" / run / "baseline.log"
    sessions = re.findall(r"^session=(\S+)", read(baseline), re.M)
    check(len(sessions) == 1 and Path(sessions[0]).name == session, "Session mismatch in baseline.log")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("evidence", type=Path, help="Folder with the session and first-fault exports")
    p.add_argument("--run", required=True, help="combo-ring-... run ID")
    p.add_argument("--session", required=True, help="Expected boot session name")
    p.add_argument("--output", type=Path, required=True, help="New directory for local reports")
    args = p.parse_args()
    validate_export(args.evidence, args.run, args.session)
    result = audit(args.evidence, args.run)
    out = args.output
    fields = (
        "seconds begin end serial_from serial_to delta_ms window_ms edge start_offset end_offset "
        "hidden_ms video_nominal_ms video_notice_ms stages near_window before inside after"
    ).split()
    csvout = io.StringIO()
    writer = csv.DictWriter(csvout, fieldnames=fields)
    writer.writeheader()
    for window in result["windows"].values():
        writer.writerows(window["gaps"])
    out.mkdir(parents=True, exist_ok=False)
    (out / "frame-gaps.csv").write_text(csvout.getvalue(), encoding="utf-8-sig")
    (out / "frame-gaps.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    (out / "frame-gaps.md").write_text(render(result), encoding="utf8")
    print(out / "frame-gaps.md")
    checks = result["checks"]
    if not checks["through_capture_last"] or any(
        checks[k] for k in ("anomalies", "unplaced_lines", "bridge_errors", "incident", "guest_fault")
    ):
        raise SystemExit("Review the frame-gaps.json checks before using the reported intervals.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError) as error:
        raise SystemExit(str(error))
