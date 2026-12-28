#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use the channel build with one additional station method and the original KC audits."""
from pathlib import Path
from types import FunctionType
import argparse
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'channels/link.py'))


def inputs():
    return {**BASE['inputs'](), **{'address/'+n: BASE['sha'](HERE/n)
            for n in ('link.py','stage.py','station.inc','audit.py')}}


link = FunctionType(BASE['link'].__code__, dict(BASE, HERE=HERE, CARD=BASE, inputs=inputs,
    PREVIOUS_KC='e53478e28bbe6921b26a94f275a0a41b357beb9840a12b009a4f8717562285e5',
    PREVIOUS_MENU='fb5458f7781ef6d1c6c954191f902bd5017bad16022a14756174f7935cab00f1'))


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','control','app','previous','output'):
        cli.add_argument(name,type=Path)
    args = cli.parse_args()
    BASE['need'](not args.output.is_symlink(),'symlinked output')
    link(**{k:v.resolve() for k,v in vars(args).items()})
