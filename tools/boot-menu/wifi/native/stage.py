#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the native Wi-Fi join over the deployed guest and REC sources.

A click in the macOS menu connects directly. The REC pre-approval, the one-shot
ticket and the confirmation application are removed, not bypassed. Produces
sources only: kernel collection, xnu.ko and wpa_supplicant are built from them
with the existing recipes. No device access.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess

HERE = Path(__file__).resolve().parent
WIFI = HERE.parent
ROOT = HERE.parents[3]
MARKS = {'guest': ('YudiWirelessPending', 'YudiWirelessDecision', 'yd_ticket'), 'rec': ('allow-once', 'yudi-optin', 'yw_author')}
RETIRED = {'guest': ('decision.h', 'decision.inc', 'menu.inc', 'menu-open.inc'), 'rec': ('permit.inc', 'yudi-approve.hpp')}


def apply(folder, name):
    subprocess.run(['patch', '--batch', '--forward', '--fuzz=0', '-s', '-p1', '-i', HERE/name],
                   cwd=folder, check=True)


def finish(folder, side):
    for name in ('channel.patch', 'steady.patch', side+'.patch'):
        apply(folder, name)
    for name in RETIRED[side]:
        (folder/name).unlink(missing_ok=True)
    text = {p.name: p.read_text(errors='replace') for p in folder.iterdir() if p.suffix in ('.h', '.inc', '.c', '.cpp', '.sh')}
    left = [n for n, t in text.items() for w in MARKS[side] if w in t]
    if left:
        raise ValueError(f'approval code remains in {sorted(set(left))}')
    return folder


def guest(output):
    """Station driver and scan client for the hosted kernel collection."""
    folder = finish(runpy.run_path(str(WIFI/'queue/segments/stage.py'))['stage'](output), 'guest')
    apply(folder, 'datapath.patch')
    apply(folder, 'quality-guest.patch')
    return folder


stage = guest  # the name that the shared link recipe imports


def rec(output):
    """wpa_supplicant module, link.sh and lease.sh. The slot headers also belong to xnu.ko."""
    folder = runpy.run_path(str(WIFI/'workday/stage.py'))['stage'](output)
    (folder/'lease.sh').write_bytes(
        runpy.run_path(str(WIFI/'lease/portable.py'))['project']((WIFI/'lease/hook.sh').read_bytes()))
    (folder/'native.inc').write_bytes((HERE/'native.inc').read_bytes())
    finish(folder, 'rec')
    apply(folder, 'quality-rec.patch')
    return folder


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('side', choices=('guest', 'rec'))
    parser.add_argument('output', type=Path, help='new directory under out/')
    args = parser.parse_args()
    folder = globals()[args.side](args.output.absolute())
    for p in sorted(folder.iterdir()):
        if p.is_file():
            print(sha256(p.read_bytes()).hexdigest(), '', p.name)
