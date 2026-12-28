#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Account for a paired yudi desktop session and generate its optional REC budget."""
import argparse
import json
from pathlib import Path
import re
import struct
import tarfile

M = 1 << 20
UNIT, CHUNK = 64, 512
BUDGET = Path(__file__).resolve().parents[1] / "device-launch/fki-budget.sh"


def one(pattern, text):
    hits = re.findall(pattern, text, re.MULTILINE)
    if len(hits) != 1:
        raise ValueError(f"Expected one session record matching {pattern}")
    return hits[0]


def kc_span(kc):
    # Match macho_load in source/xnulinux/xnu-ko/macho.c. A file length is
    # not a VM span. Skip __PAGEZERO and count only top-level LC_SEGMENT_64.
    magic, arch, sub, kind, count, size, _, _ = struct.unpack("<8I", kc.read(32))
    if (magic, arch, sub & 0xffffff, kind) != (0xfeedfacf, 0x100000c, 2, 12):
        raise ValueError("Expected arm64e fileset")
    if not 8 * count <= size <= 16 * M:
        raise ValueError("Invalid load command size")
    data = kc.read(size)
    pos, lo, hi = 0, 1 << 64, 0
    for _ in range(count):
        kind, length = struct.unpack_from("<2I", data, pos)
        if length < 8 or length % 8 or pos + length > len(data):
            raise ValueError("Invalid load command")
        if kind == 0x19:
            if length < 72:
                raise ValueError("Truncated segment")
            name, va, span = struct.unpack_from("<16sQQ", data, pos + 8)
            if span and name.rstrip(b"\0") != b"__PAGEZERO":
                lo, hi = min(lo, va), max(hi, va + span)
        pos += length
    if pos != size or not 0xffffffe000000000 <= lo < hi < (1 << 64):
        raise ValueError("Unsupported guest image layout")
    return lo % (2 * M), hi - lo


def boot_size(archive):
    # Read metadata directly. No archive path is written or executed.
    names = {"boot-probe.sh", "firmware/kc.bin", "firmware/trustcache.bin", "GRAPHICS"}
    seen = set()
    with tarfile.open(archive, "r|gz") as tar:
        for item in tar:
            name = item.name.removeprefix("./")
            if name not in names:
                continue
            if not item.isfile() or name in seen or item.size <= 0:
                raise ValueError(f"Invalid kit member {name}")
            seen.add(name)
            if name == "firmware/kc.bin":
                offset, image = kc_span(tar.extractfile(item))
            elif name == "firmware/trustcache.bin":
                tc = item.size
            elif name == "GRAPHICS":
                if tar.extractfile(item).read(8).strip() != b"b13":
                    raise ValueError("Expected B13 profile")
            else:
                probe = tar.extractfile(item).read(M).decode()
                insmod = one(r"^exec insmod .*", probe.replace("\\\n", " "))
                if (item.size > M or BUDGET.read_text() not in probe or
                        any(x not in insmod.split() for x in
                            ("mode=3", "image=kc.bin", "trustcache=trustcache.bin", "fb_direct=1")) or
                        re.search(r"\b(?:ramdisk|fb_width|fb_height)=", probe)):
                    raise ValueError("Unexpected budget or boot profile")
    if seen != names:
        raise ValueError(f"Incomplete kit: {sorted(names - seen)}")
    return boot_bytes(offset, image, tc)


def boot_bytes(offset, image, tc):
    # xnu_main.c: image offset + image + fixed data + BOOT_EXTRA, direct
    # 1280x800 (already 16 KiB aligned), no initrd, one sequence page.
    return offset + image + 0x60000 + ((tc + 8 + 16383) & -16384) + 1280*800*4 + 16384


def desktop_adjustment(root, probe):
    """Use only the finally paired firmware, after any KC overlays."""
    insmod = one(r"^exec insmod .*", probe.replace("\\\n", " "))
    if (not {"cpu_first=4", "cpus=4", "mode=3", "fb_direct=1", "image=kc.bin",
             "trustcache=trustcache.bin"}.issubset(insmod.split()) or
            re.search(r"\b(?:ramdisk|fb_width|fb_height)=", probe)):
        raise ValueError("Unexpected four-core REC boot layout")
    host = (root / "bin/xm2v-hostcall").read_bytes()
    if b"YUDI_M2V_TUNE\0" not in host or b"m2v_coop pid=" not in host:
        raise ValueError("Host lacks cooperative scheduling")
    with (root / "firmware/kc.bin").open("rb") as kc:
        boot = boot_bytes(*kc_span(kc), (root / "firmware/trustcache.bin").stat().st_size)
    if not 0 < boot <= 256 * M:
        raise ValueError("REC bootstrap outside supported size")
    # Mirror proposed_ram(..., margin=256). Never increase the enforced host
    # guard or promise the allocator it can consume cache instead of free RAM.
    return f"""if [ "$1" = desktop ]; then
    rec_goal=$(( (free_kb / 1024 - host_guard - 256) / 256 * 256 ))
    if [ "$rec_goal" -gt 16384 ]; then rec_goal=16384; fi
    rec_ram=$((rec_goal - {boot // (UNIT * M) * UNIT}))
    if [ "$rec_ram" -gt "$ram" ] && [ "$rec_ram" -le 15872 ]; then ram=$rec_ram; fi
    echo "FKI_REC boot_bytes={boot} margin_mb=256 ram_mb=$ram"
fi
"""


def proposed_ram(free_kb, guard, current, boot, margin=UNIT):
    """An opt-in estimate only. Prefer complete runs, allow one 256 MiB tail."""
    if not 0 < boot <= 256 * M:
        return current
    if margin < UNIT or margin % UNIT:
        raise ValueError("Additional launch margin must be a positive multiple of 64 MiB")
    # Keep the same host guard plus a separate margin for the rest of launch.
    # Invert the loader's truncation of target + boot, NOT ceil(boot).
    room = free_kb // 1024 - guard - margin
    goal = min(room, 16384) // 256 * 256
    target = goal - (boot // (UNIT * M)) * UNIT
    if target <= current or target > 15872:
        return current
    return target


def account(log, boot, propose=False, budget_only=False, margin=UNIT):
    values = one(r"^FKI_BUDGET total_kb=(\d+) free_kb=(\d+) host_guard_mb=(\d+) "
                 r"ram_min_mb=(\d+) ram_mb=(\d+)$", log)
    total, free, guard, minimum, current = map(int, values)
    limit = free // 1024 - guard - CHUNK
    expected = min(15872, limit // UNIT * UNIT)
    if expected == minimum:
        expected += UNIT
    if not (0 < free <= total and minimum == 3072 and limit >= minimum and
            0 < boot <= 448 * M and current == expected and
            guard == max(1024, (total+524287)//524288 * UNIT)):
        raise ValueError("Not a standard desktop budget")
    if "FKI_REC " in log:
        measured, request = map(int, one(r"^FKI_REC boot_bytes=(\d+) margin_mb=256 ram_mb=(\d+)$", log))
        if measured != boot or request != proposed_ram(free, guard, current, boot, margin=256):
            raise ValueError("Inconsistent REC request")
        current = request
    goal = current + boot // (UNIT * M) * UNIT
    room = free/1024 - guard
    result = dict(nonfree_mib=(total-free)/1024, host_guard_mib=guard,
                  free_mib=free/1024, room_mib=room, bootstrap_bytes=boot,
                  boot_cushion_mib=CHUNK-boot/M, launcher_adjustment_mib=room-CHUNK-current,
                  loader_rounding_mib=current+boot/M-goal, request_mib=current,
                  goal_mib=goal)
    if budget_only:
        launch = int(one(r"^BOOT_INSMOD [^\n]*\bram_mb=(\d+)\b", log))
        if launch != current or re.search(r"xnu: FKI (?:runs|owned) ", log):
            raise ValueError("Need a matching insmod record without FKI receipts")
        result.update(runs=None, owned_mib=None, unexplained_tail_mib=None)
    else:
        n = int(one(r"xnu: FKI runs (0x[0-9a-fA-F]+)$", log), 16)
        owned = int(one(r"xnu: FKI owned (0x[0-9a-fA-F]+)$", log), 16)
        if not (1 <= n <= 64 and n*UNIT*M <= owned <= n*CHUNK*M and
                owned % (UNIT*M) == 0 and minimum*M + boot <= owned <= goal*M):
            raise ValueError("Inconsistent FKI receipts")
        result.update(runs=n, owned_mib=owned//M, unexplained_tail_mib=goal-owned//M)
    if propose:
        target = proposed_ram(free, guard, current, boot, margin)
        extra = target - current
        result["offline_only"] = dict(additional_margin_mib=margin, increased=bool(extra),
                                      request_mib=target, goal_mib=goal+extra,
                                      improvement_over_goal_mib=extra,
                                      projected_over_guard_mib=room-goal-extra)
    return result


def guest_receipt(result, log):
    """Attach a same-boot guest readback, never infer run count from RAM."""
    tag, size = one(r"darwin console: ([A-Za-z0-9]+)_RAM_BYTES (\d+)$", log)
    cpu_tag, cpus = one(r"darwin console: ([A-Za-z0-9]+)_CPU (\d+)$", log)
    size = int(size)
    if (cpu_tag != tag or cpus != "4" or size % (UNIT*M) or size < 3072*M + result["bootstrap_bytes"]
            or size > result["goal_mib"]*M or result["owned_mib"] not in (None, size//M)):
        raise ValueError("Inconsistent guest receipt")
    result.update(guest_mib=size//M, guest_cpus=int(cpus),
                  goal_minus_guest_mib=result["goal_mib"]-size//M)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("log", type=Path, help="One actual session with FKI budget, runs and owned")
    p.add_argument("kit", type=Path, help="Matching B13 runtime kit-*.tar.gz")
    p.add_argument("--guest", type=Path, help="Optional same-boot console RAM_BYTES and CPU log")
    p.add_argument("--budget-only", action="store_true",
                   help="For a boot log with BOOT_INSMOD but no FKI receipts. Report ownership as unknown.")
    p.add_argument("--propose", action="store_true", help="Also print a what-if target, no changes")
    p.add_argument("--margin-mib", type=int, help="Extra launch margin in multiples of 64 MiB (default 64)")
    args = p.parse_args()
    if args.margin_mib is not None and not args.propose:
        p.error("--margin-mib requires --propose")
    try:
        margin = UNIT if args.margin_mib is None else args.margin_mib
        report = account(args.log.read_text(), boot_size(args.kit), args.propose, args.budget_only, margin)
        if args.guest:
            guest_receipt(report, args.guest.read_text())
        print(json.dumps(report, indent=2))
    except (OSError, ValueError, tarfile.TarError, struct.error) as error:
        p.error(str(error))


if __name__ == "__main__":
    main()
