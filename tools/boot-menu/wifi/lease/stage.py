#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the managed station in isolation. Never alter existing runtime inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
W=HERE.parent
ROOT=W.parents[2]


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def stage(output):
    folder=runpy.run_path(str(W/'route-stage.py'))['stage'](output)
    for script in ('auto.sh','link.sh'):
        shutil.copyfile(W/script,folder/script)
    for name,expected in json.loads((HERE/'base.json').read_text()).items():
        if sha(folder/name)!=expected:
            raise ValueError('unexpected input '+name)
    shutil.copyfile(HERE/'supervisor.inc',folder/'supervisor.inc')
    shutil.copyfile(HERE/'hook.sh',folder/'lease.sh')
    subprocess.run(['patch','-s','--batch','--forward','--fuzz=0','-p1',
                    '-i',HERE/'lease.patch'],cwd=folder,check=True)
    for n in ('auto.sh','link.sh','lease.sh'):
        (folder/n).chmod(0o755)
        subprocess.run(['sh','-n',folder/n],check=True)
    return folder


def compile_station(work,station,folder):
    original=station/'wpa/wpa_supplicant'
    check=runpy.run_path(str(W/'leave-pair.py'))['check_input']
    for f in ('scan.c','scan.h','scan-abi.h','scan-run.inc'):
        check(original/'yudi'/f,W/f)
    check(original/'.config',W/'wpa.config')
    target=work/'wpa/wpa_supplicant'
    shutil.copytree(station/'wpa',target.parent,ignore=shutil.ignore_patterns('main.o','*.d'))
    for name in ('scan-run.inc','scan.c','scan.h','leave-slot.h','leave-radio.inc',
                 'leave-producer.inc','supervisor.inc'):
        shutil.copyfile(folder/name,target/'yudi'/name)
    inc=station/'sys/usr/include'
    lib=station/'sys/usr/lib/aarch64-linux-gnu'
    env=dict(os.environ,PKG_CONFIG_LIBDIR=str(lib/'pkgconfig'),PKG_CONFIG_SYSROOT_DIR=str(station/'sys'),
             CFLAGS=f'-O2 -fPIE -fstack-protector-strong -D_FORTIFY_SOURCE=2 -I{inc}/aarch64-linux-gnu -I{inc} -I{inc}/libnl3',
             LDFLAGS=f'-L{station}/link -Wl,-rpath-link,{station}/network -L{lib} -Wl,-rpath-link,{lib} -Wl,-z,now,-z,relro -pie')
    subprocess.run(['make','-j1','-C',target,'CC=aarch64-linux-gnu-gcc','wpa_supplicant'],env=env,check=True)
    elf=target/'wpa_supplicant'
    imports=subprocess.check_output(['aarch64-linux-gnu-readelf','-hsW',elf],text=True)
    if not all(name in imports for name in ('AArch64','yw_lease_release','eventfd_write','prctl','waitpid')):
        raise ValueError('missing supervision code')
    return elf,env


def build(work,station):
    folder=stage(work/'tree')
    elf,_=compile_station(work,station,folder)
    return dict(architecture='AArch64',sha256=sha(elf),deployed=False,
                projected={f:sha(folder/f) for f in ('auto.sh','link.sh','lease.sh','scan-run.inc',
                            'scan.c','scan.h','leave-producer.inc','supervisor.inc')})


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('station',type=Path)
    p.add_argument('receipt',type=Path)
    a=p.parse_args()
    dest=a.receipt.resolve()
    if ROOT/'out' not in dest.parents or dest.exists():
        p.error('choose a new file under out/')
    dest.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        report=build(Path(d),a.station.resolve())
        with dest.open('x') as output:
            print(json.dumps(report,indent=2),file=output)
