#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Seal the projected desktop and ramdisk-only wireless address policy together."""
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
from types import FunctionType

HERE = Path(__file__).resolve().parent
PRIOR = runpy.run_path(str(HERE.parent/'channels/package.py'))
PIN = '9b8bd86938ac77af8d481c6bb22c41574f8f69f553a5fbc635dc08fdeca6696b'


def install_radio(kit):
    # Use prepare's final, private staging copy. The verified base radio and
    # pre-existing installer remain byte-identical. Re-seal before packaging.
    path = kit/'prepare.py'
    before = path.read_text()
    hook = '        paired = runtime_files(runtime,'
    radio = HERE.parent.parent/'radio.sh'
    old = radio.read_bytes()
    if (sha256(old).hexdigest() != 'bfd23c389e45083b7aa9addee831f6fc6ffcfe068781c61dc746664484b6c52a'
            or before.count(hook) != 1):
        raise ValueError('review radio inputs')
    blob = project(old)
    snippet = f"""        if switch:
            if sha(runtime/'firmware/kc.bin') != '{KC}':
                raise ValueError('private station kit mismatch')
            radio = runtime/'rec-wifi/radio.sh'
            if sha(radio) != '{sha256(old).hexdigest()}':
                raise ValueError('changed cold radio script')
            radio.write_bytes({blob!r})
            if sha(radio) != '{sha256(blob).hexdigest()}':
                raise ValueError('unmatched privacy profile')
"""
    path.write_text(before.replace(hook, snippet + hook))


def project(data):
    hook = b'if test -d /sys/class/net/wlan0; then echo YUDI_WIFI_RADIO_READY; exit 0; fi'
    if data.count(hook) != 1:
        raise ValueError('changed firmware handoff')
    return data.replace(hook, b'if test -d /sys/class/net/wlan0; then\n' +
                        (HERE/'privacy.sh').read_bytes() + b'echo YUDI_WIFI_RADIO_READY; exit 0; fi')


KC = '61eb1de1f5909acaa78815417fd62737b2002c482ce5db3b1b1bb79c77e9b78b'


def build(cache, menu, guest, output):
    # Reuse the address-independent, pinned installer builder. Hook its
    # binder immediately before the final inventory is generated.
    original = PRIOR['runpy'].run_path
    class Recipes:
        @staticmethod
        def run_path(name):
            recipe = original(name)
            if Path(name).resolve() != (HERE.parent/'bsd/package.py').resolve():
                return recipe
            inventory = recipe['P']['inventory']
            def include(kit):
                install_radio(kit)
                return inventory(kit)
            return dict(recipe, P=dict(recipe['P'], inventory=include))
    FunctionType(PRIOR['build'].__code__,dict(PRIOR, HERE=HERE, PIN=PIN, runpy=Recipes))(
        cache,menu,guest,output)


if __name__ == '__main__':
    os.umask(0o077)
    if len(sys.argv)!=5 or Path(sys.argv[4]).is_symlink():
        raise SystemExit('usage: package.py cache menu linked new-output')
    build(*(Path(p).resolve() for p in sys.argv[1:]))
