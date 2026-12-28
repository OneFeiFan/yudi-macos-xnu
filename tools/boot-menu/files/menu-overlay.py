#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Compose file selection with the reviewed first-use and idle-MTP menu."""
from pathlib import Path
import os
import runpy
import subprocess
import sys
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
BOARD = runpy.run_path(str(HERE.parent/'prepare.py'))
EXTRA = ('pages.cpp', 'text.cpp', 'fileselector.cpp', 'pick.hpp')


def overlay(fox, menu):
    xml = menu/BOARD['FILES'][1]
    BOARD['check_first_use'](ET.fromstring(xml.read_bytes()),True)
    # The normal menu build does not copy these two unmodified files.
    for name in ('gui/text.cpp','gui/fileselector.cpp'):
        data = subprocess.check_output(['git','-C',fox,'show',BOARD['FOX']+':'+name])
        if data != (fox/name).read_bytes():
            raise ValueError('unexpected recovery source '+name)
        with (menu/name).open('xb') as f:
            f.write(data)
    patch = menu/'file-menu.patch'
    runpy.run_path(str(HERE/'pick-ui.py'))['patch'](menu,patch)
    subprocess.run(['git','apply','--no-index','--whitespace=nowarn',patch.absolute()],
                   env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(menu.parent.absolute())),
                   cwd=menu,check=True)
    page = ET.fromstring(xml.read_bytes())
    for name in ('check_restore','check_status'):
        BOARD[name](page)
    BOARD['check_first_use'](page,True)
    if not page.findall(".//page[@name='yudi_pick_review']/slider/action[@function='yudiHost']"):
        raise ValueError('no local confirmation')


if __name__=='__main__':
    overlay(*(Path(f).resolve(strict=True) for f in sys.argv[1:]))
