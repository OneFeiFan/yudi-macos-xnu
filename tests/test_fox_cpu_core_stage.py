# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic full kits exercise the binding, never run a launcher or insmod."""
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import runpy
import tarfile
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
STAGE = runpy.run_path(str(ROOT/'tools/boot-menu/cpu-core/staged.py'))


def h(data):
    return sha256(data).hexdigest()


def kit(tuned=True):
    cfg = '''    install|restore) single=-s ;;
    desktop) single= ;;
set -- "ram_mb=$ram"
'''
    cfg += '''rec_cpus=4
rec_first=4
if [ -z "$single" ]; then
    rec_cpus=8
    rec_first=0
fi
''' if tuned else ''
    args = 'cpus="$rec_cpus" cpu_first="$rec_first" park_secondaries=0' if tuned else 'cpus=4 cpu_first=4'
    files = {'modules/xnu.ko':b'overlay','firmware/kc.bin':b'desktop'}
    for k,v in files.items():
        cfg += 'test "$(sha256sum "$here/'+k+'" | cut -d \' \' -f1)" = '+h(v)+" || fail 'checksum'\n"
    cfg += 'exec insmod "$here/modules/xnu.ko" '+args+' "$@" image=kc.bin demo=1\n'
    files['boot-probe.sh'] = cfg.encode()
    files['start-main.sh'] = b'repair=$here\nlaunch insmod "$base.boot.log" sh "$repair/boot-probe.sh" desktop\n'
    return files


def pack(root,files,substitute=None,extra=None):
    manifest = ''.join(h(data)+'  '+name+'\n' for name,data in files.items()).encode()
    files['sha256.installed'] = manifest
    files['start.sh'] = ('test "$(sha256sum sha256.installed | cut -d \' \' -f1)" = '+h(manifest)+
                         '\nsha256sum -c sha256.installed >/dev/null\n'
                         'exec /system/bin/sh "$here/start-main.sh" "$@"\n').encode()
    launch = h(files['start.sh'])
    rev = 'kit-'+launch[:16]
    (root/'candidate.conf').write_text(f'revision={rev}\nlauncher_sha256={launch}\n')
    with tarfile.open(root/(rev+'.tar.gz'),'w:gz') as archive:
        for name,body in list(files.items())+(extra or []):
            item = tarfile.TarInfo('./'+name)
            body = (substitute or {}).get(name,body)
            item.size = len(body)
            archive.addfile(item,BytesIO(body))


class CoreStage(unittest.TestCase):
    def stage(self,files,cpus=8,**kwargs):
        folder = ROOT/'out/rec-cpu-core/staged'
        folder.mkdir(parents=True,exist_ok=True)
        with TemporaryDirectory(dir=folder) as t:
            root = Path(t)
            pack(root,files,**kwargs)
            record = STAGE['read'](root,root,dict(cpus=cpus,cpu_first=8-cpus),lambda p:h(p.read_bytes()))
            self.assertEqual((root/'xnu.ko').read_bytes(),b'overlay')
            self.assertEqual((root/'kc.bin').read_bytes(),b'desktop')
            return record

    def test_control_and_experimental(self):
        for n in (4,8):
            r = self.stage(kit(n==8),n)
            self.assertEqual(r['desktop'],[n,8-n])
            self.assertEqual(r['install_restore'],[4,4])
            self.assertEqual(r['module'],h(b'overlay'))

    def test_mismatched_desktop_and_extra_parameter(self):
        with self.assertRaisesRegex(ValueError,'packed desktop'):
            self.stage(kit(False))
        files = kit()
        files['boot-probe.sh'] = files['boot-probe.sh'].replace(b'set -- ',b'set -- cpus=4 ')
        with self.assertRaisesRegex(ValueError,'arguments'):
            self.stage(files)

    def test_stale_module_or_kc(self):
        for name in ('modules/xnu.ko','firmware/kc.bin'):
            with self.assertRaisesRegex(ValueError,'manifest differ'):
                self.stage(kit(),substitute={name:b'base'})
            files = kit()
            files[name] = b'base'
            with self.assertRaisesRegex(ValueError,'probe mismatch'):
                self.stage(files)

    def test_missing_identity_or_incomplete_archive(self):
        with self.assertRaisesRegex(ValueError,'wrong launcher'):
            self.stage(kit(),substitute={'start.sh':b'wrong'})
        for name in ('modules/xnu.ko','COPY-FROM','../xnu.ko','unlisted'):
            with self.assertRaises(ValueError):
                self.stage(kit(),extra=[(name,b'wrong')])


if __name__=='__main__':
    unittest.main()
