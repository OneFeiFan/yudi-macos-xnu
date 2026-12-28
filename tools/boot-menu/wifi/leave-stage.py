#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a clean disposable WIFI-8 overlay. Never edit the active probe."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
W=HERE.relative_to(ROOT)
BASE={
    'scan-host.h':'827d39921eff51628510e910b63d38f7b8302f13623d6ef6fc602ce2914b8238',
    'scan-run.inc':'dc1f34c396ddac2bf2019796c514216363cf80f087d83fd928d6b83f695458eb',
    'scan-guest.cpp':'bcb36d4ac9f48c10e26688f1fedba4f3a6b12f3478794d02afc4634a79e482d8',
    'skywalk-workloop.inc':'ccf8115ec00e6515b1d86e846a5092805a78d9b0aecb272594e5dd122f60fea1',
    'station-probe.cpp':'ae22542dc18217200dc69694f07c3551f39a24a6e945e16fe2ad189cc43ec1c1',
    'controller-abi.py':'fd8aa7066326c6ff00a5730b30092bbe265d79a96634b5f84b293288ed4080cd',
}

def stage(output):
    output=Path(output).resolve()
    if (ROOT/'out').resolve()!=ROOT/'out' or ROOT/'out' not in output.parents:
        raise ValueError('use a new output directory under out/')
    for name,sha in BASE.items():
        if hashlib.sha256((HERE/name).read_bytes()).hexdigest()!=sha:
            raise ValueError('unreviewed input '+name)
    output.mkdir(parents=True, exist_ok=False)
    files=[x for x in HERE.iterdir() if x.suffix in
           {'.py','.h','.c','.cpp','.inc','.patch'} and x.is_file()]
    files+=list((ROOT/'tests').glob('fox_wifi_*.inc'))
    files+=[ROOT/'tests/fox_wifi_lifecycle.cpp']
    files+=list((ROOT/'source/xnulinux/xnu-patches/include').glob('*.h'))
    files+=[ROOT/'source/xnulinux/kexts/XnuEthernet'/name
            for name in ('XnuEthernet.cpp','XnuEthernet.json')]
    for p in files:
        dst=output/p.relative_to(ROOT)
        dst.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(p,dst)
    subprocess.run(['patch','-p1','--batch','--fuzz=0','--forward','--no-backup-if-mismatch',
                    '-i',HERE/'leave.patch'],cwd=output,check=True)
    return output/W

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('output', type=Path)
    print(stage(p.parse_args().output))
