#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the optional desktop watcher. Never update a release or a live account."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
SOURCE=HERE.parent/'office-agent.sh'
BASE='b5c27b0f93397651d61ec8fa208642dba39474a15b268d8ce62bfb9db969cfad'


def build(output):
    data=SOURCE.read_bytes()
    if sha256(data).hexdigest()!=BASE:
        raise ValueError('office-agent.sh changed; review office.patch')
    with TemporaryDirectory(dir=output.parent) as temp:
        staged=Path(temp)/SOURCE.name
        staged.write_bytes(data)
        with (HERE/'office.patch').open('rb') as delta:
            subprocess.run(['patch','--batch','--forward','-s','-p1','-F0'],
                           cwd=temp,stdin=delta,check=True)
        subprocess.run(['/bin/sh','-n',staged],cwd=temp,check=True)
        staged.chmod(0o755)
        os.link(staged,output)
        return sha256(staged.read_bytes()).hexdigest()


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output',type=Path)
    print(build(cli.parse_args().output))
