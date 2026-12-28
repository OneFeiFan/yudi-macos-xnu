# SPDX-License-Identifier: MIT
"""Check a portable read-only WIFI-11 receipt with paired private test inputs."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
WIFI = Path('tools/boot-menu/wifi')
INPUT = Path('source/xnulinux/kexts/XnuInput')


def fingerprint(rec):
    return {p.relative_to(rec): hashlib.sha256(p.read_bytes()).digest()
            for p in rec.rglob('*') if p.is_file()}


def reject(msg, verifier, *args):
    try:
        verifier(*args)
    except ValueError as exc:
        if msg not in str(exc):
            raise
    else:
        raise AssertionError('should have rejected '+msg)


def check(kernel, guest, pen):
    scratch = ROOT/'out/rec-wifi-guest'
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        work = Path(directory)
        rec = work/'rec'
        for part, names in ((WIFI, ('route-guest.py','route-guest.lock.json')),
                            (INPUT, ('XnuInput.cpp','XnuInput.json','YudiPenHID.h',
                                     'YudiKeyboardHID.h','YudiPenWire.h'))):
            (rec/part).mkdir(parents=True)
            for name in names:
                shutil.copyfile(ROOT/part/name, rec/part/name)
        before = fingerprint(rec)
        verify = runpy.run_path(str(rec/WIFI/'route-guest.py'))['verify']
        receipt = verify(kernel,guest,pen)
        if receipt['pair']['input_build'] != json.loads((pen/'evidence.json').read_text())['input_build']:
            raise AssertionError('changed paired input build')
        if before != fingerprint(rec):
            raise AssertionError('portable verification wrote to the installer')

        # No key from the untrusted payload can authorize a different KC.
        fake = work/'guest'
        fake.mkdir()
        (fake/'kc.bin').write_bytes(b'unpaired kernel')
        shutil.copyfile(guest/'route.json',fake/'route.json')
        reject('unreviewed routing payload',verify,kernel,fake,pen)
        receipt['kc'] = hashlib.sha256((fake/'kc.bin').read_bytes()).hexdigest()
        (fake/'route.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
        reject('unreviewed routing payload',verify,kernel,fake,pen)
        (fake/'probe.json').write_bytes(b'{}')
        reject('unexpected guest payload',verify,kernel,fake,pen)
        other = work/'other'
        other.mkdir()
        (other/'SHA256SUMS').write_bytes(b'old')
        reject('unexpected kernel recipe manifest',verify,other,guest,pen)
        shutil.copyfile(pen/'evidence.json',other/'evidence.json')
        (other/'XnuInput.o').write_bytes(b'stale')
        reject('unpaired keyboard + pen build',verify,kernel,guest,other)
        (rec/INPUT/'YudiKeyboardHID.h').write_bytes(b'stale header')
        reject('unpaired keyboard + pen build',verify,kernel,guest,pen)
        print('WIFI-11 PASS: portable read-only receipt + 6 rejections, no SDK or projection')


if __name__ == '__main__':
    args = argparse.ArgumentParser(description=__doc__)
    for name in ('kernel','guest','pen'):
        args.add_argument(name,type=Path)
    opts=args.parse_args()
    check(opts.kernel,opts.guest,opts.pen)
