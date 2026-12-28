#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use production paths with deterministic clocks, no network or hardware."""
import argparse
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
BRIDGE=ROOT/'source/graphics/display-bridge'
POWER=ROOT/'tools/boot-menu/power-wake'
OUT=ROOT/'out/rec-workday-power-1228'
HERE=POWER/'workday'
NAMES=('idle','suspend_during_read','undrained','short_write','aged_out','notice_expired')


def guest_replay(t):
    # Reuse only the IOKit substitutes from the established guest harness.
    prefix=(ROOT/'tests/test_fox_power_wake.cpp').read_text().split('static void put(',1)[0]
    assert prefix.rstrip().endswith('#include "guest.h"')
    prefix=prefix.replace('#include "host.h"','')
    for f in ('IOKit/pwr_mgt/IOPMPowerSource.h','kern/clock.h','mach/mach_time.h'):
        (t/f).parent.mkdir(exist_ok=True,parents=True)
        (t/f).touch()
    (t/'guest.cpp').write_text(prefix+(ROOT/'tests/test_rec_workday_power_guest.cpp').read_text())
    binary=t/'guest'
    subprocess.run(['c++','-std=c++17','-Wall','-Wextra','-Werror','-O2','-pthread',
                    '-I',t,'-I',POWER,'-I',BRIDGE,t/'guest.cpp','-o',binary],check=True,cwd=t)
    return binary


def run(candidate):
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as folder:
        t=Path(folder)
        for attr,value in {'battery/capacity':40,'battery/status':'Discharging','battery/present':1,
                           'battery/charge_now':2000000,'battery/charge_full':5000000,
                           'usb/online':0}.items():
            item=t/'supply'/attr
            item.parent.mkdir(exist_ok=True,parents=True)
            item.write_text(str(value)+'\n')
        host=(POWER/'host.h').read_text()
        if candidate:
            host=runpy.run_path(str(HERE/'stage.py'))['project']()
        assert host.count('/sys/class/power_supply/')==1
        (t/'host.h').write_text(host.replace('/sys/class/power_supply/','supply/'))
        (t/'wire.h').write_bytes((POWER/'wire.h').read_bytes())
        cc=['-std=gnu11','-O2','-pthread','-Wall','-Wextra','-Werror','-I',t,'-I',BRIDGE]
        binary=t/'replay'
        subprocess.run(['cc',*cc,ROOT/'tests/test_rec_workday_power.c','-o',binary],check=True,cwd=t)
        guest=guest_replay(t) if candidate else None
        for index,name in enumerate(NAMES):
            line=subprocess.check_output([binary,str(index),name],cwd=t,timeout=5,text=True)
            print(line,end='',flush=True)
            v=dict(pair.split('=') for pair in line.split()[1:])
            expected_delay=1000 if candidate and index==1 else 15000
            assert int(v['next_ms'])==expected_delay
            if index==1:
                assert int(v['recovered_ms'])==expected_delay
            markers=int(index==1 or (candidate and 1<index<5))
            assert int(v['wake_markers'])==markers
            if guest:
                subprocess.run([guest,name,str(markers)],cwd=t,check=True,timeout=5)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--baseline',action='store_true')
    run(not parser.parse_args().baseline)
