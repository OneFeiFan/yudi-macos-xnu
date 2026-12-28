# SPDX-License-Identifier: MIT
"""Overlay the opt-in WPA producer on an isolated WIFI-14 projection only."""
import hashlib
from pathlib import Path
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[4]
BASE={
    'scan-run.inc':'ce5595595ba788dca959e4d7a37d5ae5c2e0920de53eec00bbcf2926765459b0',
    'leave-radio.inc':'43c9b87b3d0926f6e00f9cc4617916bf0e32715c769f179ccaca5112adb943e0',
    'supervisor.inc':'8c07dc538e0addf094300dcf0c5cbf7b9de514031aede29084f373e680ba4d5b',
}


def apply(folder):
    folder=Path(folder).resolve()
    if ROOT/'out' not in folder.parents:
        raise ValueError('use an isolated WIFI-14 projection in out/')
    for f,digest in BASE.items():
        p=folder/f
        if p.is_symlink() or hashlib.sha256(p.read_bytes()).hexdigest()!=digest:
            raise ValueError('unexpected WIFI-14 input '+f)
    target=folder/'scan-run.inc'
    subprocess.run(['patch','-s','--batch','--forward','--fuzz=0','-p1','-i',HERE/'permit.patch'],
                   cwd=folder,check=True)
    body=target.read_text()
    mark='#include "permit.inc"'
    if body.count(mark)!=1:
        raise ValueError('missing permit hook')
    target.write_text(body.replace(mark,(HERE/'permit.inc').read_text().rstrip()))
    return folder
