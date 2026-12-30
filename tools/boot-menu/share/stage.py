#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add the shared folder's address to the deployed guest network program.

Sources only. Build them like build-pick.sh does, with the same station. The
result keeps the file exchange, both DHCP leases and the Wi-Fi hand-over.
"""
import argparse
from pathlib import Path
import runpy
import subprocess

HERE = Path(__file__).resolve().parent
PICK = HERE.parent/'files'


def stage(output):
    runpy.run_path(str(PICK/'pick-stage.py'))['stage'](output)
    subprocess.run(['patch', '-s', '--batch', '--fuzz=0', '--no-backup-if-mismatch', '-p1', '-i', HERE/'xnu-net.patch'],
                   cwd=output, check=True)
    (output/'share-net.h').write_bytes((HERE/'share-net.h').read_bytes())
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='new directory')
    stage(parser.parse_args().output.absolute())
