# SPDX-License-Identifier: MIT
"""Check the selected guests and negative cases without accessing the network."""
import argparse
from pathlib import Path
import runpy
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[1]
W = Path('tools/boot-menu/wifi')
I = Path('source/xnulinux/kexts/XnuInput')


def check(kernel, legacy, resumed, pen):
    desktop = runpy.run_path(str(ROOT/W/'route-guest.py'))
    sha, read, encoded = desktop['sha'], desktop['read'], desktop['encoded']
    scratch = ROOT/'out/rec-wifi-return'
    scratch.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as directory:
        temporary = Path(directory)
        portable = temporary/'rec'
        for parent,names in ((W, ('route-guest.py','route-guest.lock.json')),
                             (I, ('YudiPenHID.h','YudiKeyboardHID.h','YudiPenWire.h',
                                  'XnuInput.cpp','XnuInput.json'))):
            (portable/parent).mkdir(parents=True)
            for name in names:
                shutil.copyfile(ROOT/parent/name, portable/parent/name)

        def view():
            return {str(p.relative_to(portable)):sha(p) for p in portable.rglob('*') if p.is_file()}

        before = view()
        api = runpy.run_path(str(portable/W/'route-guest.py'))
        verify = api['verify']
        old = verify(kernel,legacy,pen)
        new = verify(kernel,resumed,pen,variant='wifi15')
        for name in ('abi','drivers','baseline','stock','kit_manifest','pen_object','pair',
                     'prelink_count','slot_checks','unchanged_from_pen'):
            if old[name] != new[name]:
                raise AssertionError('unexpected change in '+name)
        for policy,record in [('wifi11',old),('wifi15',new)]:
            if record['inputs'] != desktop['_sources'](policy):
                raise AssertionError('build inputs differ: '+policy)
        extra = set(new['inputs']) - set(old['inputs'])
        if extra != {str(W/'resume'/n) for n in ('resume-match.inc','resume-match.h','stage.py',
                                                 'resume-match.patch','resume-ethernet.patch')}:
            raise AssertionError('unexpected source changes')
        changed = {k for k in new['objects'] if old['objects'][k] != new['objects'][k]}
        if changed != {'XnuEthernet.o','controller-probe.o'}:
            raise AssertionError('unexpected object changes')
        print('ACCEPT wifi11 (default) + wifi15 (explicit) arm64e, portable set')
        print('SOURCES',len(new['inputs']),'OBJECTS',len(new['objects']),'CHANGED',sorted(changed))

        def reject(what,reason,fn,*args):
            try:
                fn(*args)
            except ValueError as exc:
                if reason not in str(exc):
                    raise
                print('REJECT',what)
                return
            raise AssertionError('accepted '+what)

        wrong='unreviewed routing payload'
        reject('unknown choice','unknown routing variant',verify,kernel,resumed,pen,'auto')
        reject('wifi15 without opt-in',wrong,verify,kernel,resumed,pen)
        reject('wifi11 as wifi15',wrong,verify,kernel,legacy,pen,'wifi15')
        mixed=temporary/'mixed'
        mixed.mkdir()
        for binary,receipt,policy in ((legacy,resumed,'wifi15'), (resumed,legacy,'wifi11')):
            shutil.copyfile(binary/'kc.bin',mixed/'kc.bin')
            shutil.copyfile(receipt/'route.json',mixed/'route.json')
            reject('mixed binary and '+policy+' receipt',wrong,verify,kernel,mixed,pen,policy)
        altered = dict(new,stage=old['stage'])
        (mixed/'route.json').write_bytes(encoded(altered))
        reject('receipt renamed to legacy',wrong,verify,kernel,mixed,pen,'wifi15')
        if before!=view():
            raise AssertionError('portable verification changed files')
        path = portable/W/'route-guest.lock.json'
        lock = read(path)
        policy = lock.pop('wifi15')
        path.write_bytes(encoded(lock))
        reject('missing explicit lock','mixed routing lock',verify,kernel,resumed,pen,'wifi15')
        lock['wifi15'] = dict(policy,kc_sha256=lock['kc_sha256'])
        path.write_bytes(encoded(lock))
        reject('aliased KC lock','mixed routing lock',verify,kernel,resumed,pen,'wifi15')
        lock['wifi15'] = dict(policy,sources_sha256='0'*64)
        path.write_bytes(encoded(lock))
        reject('changed source fingerprint','unreviewed resume sources',verify,kernel,resumed,pen,'wifi15')
        reject('legacy input manifest','unreviewed resume sources',api['_identity'],'wifi15',old['inputs'],policy)
        print('WIFI-15 PASS: explicit version, unchanged pen and keyboard, no SDK at verification')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for key in ('kernel','legacy','resumed','pen'):
        parser.add_argument(key,type=Path)
    check(**vars(parser.parse_args()))
