#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Exercise installed REC-WLAN checks against real kit bytes, no extraction/install."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import tarfile
import tempfile

REL = Path('tools/boot-menu')
ROOT = Path(__file__).resolve().parents[1]


def sha(stream):
    h=hashlib.sha256()
    for block in iter(lambda: stream.read(1024*1024),b''):
        h.update(block)
    return h.hexdigest()


def rejected(check, receipt, hashes):
    try:
        check(receipt,hashes)
    except ValueError as failure:
        assert 'power' in str(failure)
    else:
        raise AssertionError('accepted mixed bridge identity')


def main(kit, archive, delta):
    original = runpy.run_path(str(kit/'rec'/REL/'rec-wlan.py'))
    selected = {'firmware/kc.bin','bin/display-bridge',*original['FILES'].values()}
    receipt = None
    hashes = {}
    with tarfile.open(archive,'r|gz') as src:
        for item in src:
            key=item.name.removeprefix('./')
            if key not in selected and key!='REC-INPUT.json':
                continue
            assert item.isfile() and key not in hashes
            with src.extractfile(item) as f:
                if key=='REC-INPUT.json':
                    assert receipt is None and item.size<512*1024
                    receipt=json.load(f)
                else:
                    hashes[key]=sha(f)
    assert set(hashes)==selected and receipt and original['check_binding'](receipt,hashes)=='route-v2'
    with tempfile.TemporaryDirectory(dir=ROOT/'out/rec-workday-power-1228') as work:
        rec=Path(work)/'rec'
        shutil.copytree(kit/'rec',rec)
        for f in ('joint.lock.json','host.h'):
            shutil.copyfile(delta/'rec'/REL/'power-wake'/f, rec/REL/'power-wake'/f)
        check=runpy.run_path(str(rec/REL/'rec-wlan.py'))['check_binding']
        lock=json.loads((rec/REL/'power-wake/joint.lock.json').read_text())
        with (delta/'power/display-bridge').open('rb') as f:
            bridge=sha(f)
        assert bridge==lock['bridge_sha256']
        projected=dict(receipt,power=lock,bridge_sha256=bridge)
        actual={**hashes,'bin/display-bridge':bridge}
        assert check(projected,actual)=='route-v2'
        rejected(check,projected,hashes)
        rejected(check,receipt,actual)
        rejected(original['check_binding'],projected,actual)
        print('route-v2 desktop_kc='+actual['firmware/kc.bin']+' bridge='+bridge+
              ' mixed_rejections=3 input_sources_changed=0')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for arg in ('kit','archive','delta'):
        p.add_argument(arg,type=Path)
    main(**vars(p.parse_args()))
