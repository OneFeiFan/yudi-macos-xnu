# SPDX-License-Identifier: MIT
"""Build and run only the synthetic, offline power test."""
from pathlib import Path
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]


def test_power():
    out=ROOT/'out/rec-power-wake'
    out.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        d=Path(tmp)
        for h in ('IOKit/pwr_mgt/IOPMPowerSource.h','kern/clock.h','mach/mach_time.h'):
            (d/h).parent.mkdir(parents=True)
            (d/h).touch()
        (d/'supply/battery').mkdir(parents=True)
        (d/'supply/usb').mkdir()
        exe=d/'power'
        subprocess.run(['g++','-std=c++20','-Wall','-Wextra','-Werror','-Wno-missing-field-initializers',
                        '-I',d,'-I',ROOT/'tools/boot-menu/power-wake','-I',ROOT/'source/graphics/display-bridge',
                        ROOT/'tests/test_fox_power_wake.cpp','-o',exe],cwd=d,check=True)
        subprocess.run([exe],cwd=d,check=True,timeout=10)


if __name__=='__main__':
    test_power()
