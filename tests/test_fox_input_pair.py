# SPDX-License-Identifier: MIT
"""Offline REC pairing. Optional real artifacts must be local, trusted yudi releases."""
from pathlib import Path
import io
import json
import os
import runpy
import subprocess as sp
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT/'tools'
PAIR = runpy.run_path(str(TOOLS/'boot-menu/input-pair.py'))
GATE = runpy.run_path(str(TOOLS/'device-launch/bind-candidate.py'))['REC_INPUT_CHECK']


class Pair(unittest.TestCase):
    def test_ramdisk_names_and_lengths(self):
        def entry(name, data, mode=0o100755):
            name = name.encode()+b'\0'
            fields = (1, mode, 0, 0, 1, 0, len(data), 0, 0, 0, 0, len(name), 0)
            hdr = b'070701'+b''.join(f'{n:08x}'.encode() for n in fields)+name
            return hdr + b'\0'*(-len(hdr)%4) + data + b'\0'*(-len(data)%4)
        files = PAIR['RAM_FILES']
        parts = [entry(name, name.encode()) for name in files]
        trailer = entry('TRAILER!!!', b'')
        stream = b''.join(parts)
        parse = lambda data: PAIR['cpio_files'](io.BytesIO(data))
        self.assertEqual(list(parse(entry('other', b'123') + stream + trailer)), list(files))
        for bad in (stream, stream[:-5], stream+parts[0]+trailer, b''.join(parts[1:])+trailer,
                    entry(files[0], b'abc', 0o120777) + b''.join(parts[1:])+trailer):
            with self.assertRaises(ValueError):
                parse(bad)

    def test_private_commands(self):
        prepare=runpy.run_path(str(TOOLS/'prepare-kit.py'))
        with tempfile.TemporaryDirectory() as d:
            base=Path(d)
            pkg=base/'my build'
            pkg.mkdir()
            sha='2'*64
            name='kit-'+sha[:16]
            config=pkg/'candidate.conf'
            config.write_text(f'revision={name}\nlauncher_sha256={sha}\n')
            archive=pkg/(name+'.tar.gz')
            archive.write_bytes(b'private kit transfer')
            prepare['recovery_commands'](pkg,sha)
            bins=base/'bin'
            bins.mkdir()
            getter=bins/'getprop'
            getter.write_text('''#!/bin/sh
case "$1" in
    init.svc.recovery) echo "$SVC";;
    ro.product.device) echo yudi;;
    twrp.user.0.decrypt) echo "$READY";;
    *) exit 2;;
esac
''')
            shell=bins/'sh'
            shell.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            for p in (getter,shell): p.chmod(0o700)
            def check(*args,ok=True,ready='1',svc='running'):
                p=sp.run(['/bin/sh',pkg/'recovery.sh',*args],text=True,capture_output=True,cwd=d,
                         env=dict(PATH=str(bins)+':/usr/bin:/bin',READY=ready,SVC=svc))
                self.assertEqual(ok,p.returncode==0,p.stderr+p.stdout)
                return p.stdout.splitlines()
            self.assertEqual(check(),['YUDI_REC_TRANSFER_OK '+name])
            check('stage',ok=False,ready='0')
            check('select',ok=False,svc='stopped')
            check('start',ok=False)
            check('select','extra',ok=False)
            self.assertEqual(check('stage'),['./stage-kit.sh',str(pkg.resolve()),sha,PAIR['sha'](archive)])
            self.assertEqual(check('select'),['./select-kit.sh','select',sha])
            archive.unlink()
            check('check',ok=False)
            self.assertEqual(check('restore'),['./select-kit.sh','restore',sha])
            (pkg/'select-kit.sh').write_bytes(b'other release')
            check('restore',ok=False)
            config.write_text('changed\n')
            check('stage',ok=False)

    def test_selection_without_android(self):
        # Tiny local kits isolate the selection logic even without private build inputs.
        with tempfile.TemporaryDirectory() as d:
            tmp=Path(d)
            runtime=tmp/'run'
            runtime.mkdir(mode=0o700)
            env=dict(os.environ, DECRYPTED='1', REC='running')
            body='''getprop() {
    case "$1" in
        init.svc.recovery) echo "$REC";;
        twrp.user.0.decrypt) echo "$DECRYPTED";;
        ro.product.device) echo yudi;;
        *) exit 1;;
    esac
}
''' + (TOOLS/'installer/select-kit.sh').read_text()
            for a,b in (('/data/adb/yudi-macos', runtime),
                        ('/data/adb/modules/yudi.macos.launcher/launch.sh',tmp/'not-installed'),
                        ('/system/bin/yudi-launch.sh',ROOT/'magisk/launch.sh'),
                        ('/sys/module/',str(tmp)+'/modules/'),('/tmp/yudi-recovery-live',tmp/'live'),
                        ('"$(id -u)" = 0','1 = 1'),('0:0:700',f'{os.getuid()}:{os.getgid()}:700'),
                        ('0:0:600:1',f'{os.getuid()}:{os.getgid()}:600:1')):
                body=body.replace(a,str(b))
            def release(version):
                launcher=tmp/'start.sh'
                launcher.write_text('''#!/bin/sh
set -eu
test "$1" = --check
if [ "${2:-}" = recovery ]; then
    test ! -e "$(dirname "$0")/missing-host" || exit 38
    echo YUDI_RECOVERY_READY=1
fi
echo YUDI_RELEASE_VERIFIED
'''+'# '+version+'\n')
                launcher.chmod(0o700)
                digest=PAIR['sha'](launcher)
                folder=runtime/'releases'/('kit-'+digest[:16])
                folder.mkdir(parents=True,mode=0o700)
                launcher.rename(folder/'start.sh')
                for item in ('WORK-DISK','MACOS-BUILD','GRAPHICS','guest/yudi-payload.img','firmware/trustcache.bin'):
                    path=folder/item
                    path.parent.mkdir(exist_ok=True)
                    path.write_text(item)
                return digest,folder
            a,prior=release('daily')
            b,target=release('update')
            cfg=runtime/'active.conf'
            def run(what,sha,ok=True,src=body,review=None,**state):
                before=cfg.read_bytes() if cfg.exists() else None
                result=sp.run(['sh','-s','--',what,sha,*([review] if review else [])],text=True,input=src,capture_output=True,
                              cwd=d,env=dict(env,**state))
                self.assertEqual(ok,result.returncode==0,result.stdout+result.stderr)
                if not ok:
                    self.assertEqual(before,cfg.read_bytes() if cfg.exists() else None)
                self.assertFalse(list(runtime.glob('.selection-*')))
                return result
            run('select',a,False,DECRYPTED='0')
            run('select',a,False,REC='stopped')
            run('select',a)
            saved=cfg.read_bytes()
            for pos in (tmp/'live',tmp/'modules/yudi_scanout',runtime/'.fox-next',runtime/'.upgrade-pending'):
                pos.parent.mkdir(exist_ok=True)
                pos.touch()
                run('select',b,False)
                pos.unlink()
            for rel in ('WORK-DISK','GRAPHICS','MACOS-BUILD','guest/yudi-payload.img','firmware/trustcache.bin'):
                (target/rel).write_text('changed')
                r=run('select',b,False)
                self.assertIn('YUDI_REC_SELECTION_CONFLICT '+rel,r.stderr)
                (target/rel).write_text(rel)
            cut='    mv "$tmp/new" "$active"'
            run('select',b,False,src=body.replace(cut,'    exit 82'))
            record=runtime/('selection-kit-'+b[:16])/'before.conf'
            self.assertEqual(record.read_bytes(),saved)
            record.write_text('different')
            run('select',b,False)
            record.write_bytes(saved)
            run('select',b)
            (prior/'missing-host').touch()
            run('restore',b,False)
            (prior/'missing-host').unlink()
            self.assertEqual(record.read_bytes(),saved)
            # The GUI may not consume a stale preview or silently unset a selection.
            fake = a[:-1]+('a' if a[-1]!='a' else 'b')
            run('restore-reviewed',b,False,review=fake)
            run('restore-reviewed',b,False,review=a,DECRYPTED='0')
            run('restore-reviewed',b,False,review=a,REC='stopped')
            run('restore-reviewed',a,False,review=b)
            for path in (target/'WORK-DISK',prior/'guest/yudi-payload.img'):
                old=path.read_bytes()
                path.write_bytes(b'changed')
                run('restore-reviewed',b,False,review=a)
                path.write_bytes(old)
            record.chmod(0o644)
            run('restore-reviewed',b,False,review=a)
            record.chmod(0o600)
            lock=runtime/'.select.lock'
            import fcntl
            with lock.open('a') as locked:
                fcntl.flock(locked,fcntl.LOCK_EX)
                run('restore-reviewed',b,False,review=a)
            run('restore-reviewed',b,review=a)
            self.assertEqual(cfg.read_bytes(),saved)
            run('restore-reviewed',a,False,review=b)
            run('restore',a)
            self.assertFalse(cfg.exists())

    def test_old_input_object_cannot_pair(self):
        scan=runpy.run_path(str(TOOLS/'boot-menu/wifi/build-scan-kc.py'))
        with tempfile.TemporaryDirectory() as d:
            pen=Path(d)
            obj=pen/'XnuInput.o'
            obj.write_bytes(b'xnulinux Pen\0')
            rec=scan['input_receipt'](obj)
            key=next(k for k in rec['inputs'] if k.endswith('/YudiKeyboardHID.h'))
            rec['inputs'][key]='0'*64
            (pen/'SHA256SUMS').write_bytes(b'kit')
            (pen/'kc.bin').write_bytes(b'input')
            kc=PAIR['sha'](pen/'kc.bin')
            proof=dict(stock='A',baseline='B',kc=kc,kit_manifest=PAIR['sha'](pen/'SHA256SUMS'),
                       pen_descriptor=True,input_build=rec,pen_object=PAIR['sha'](obj))
            (pen/'probe.json').write_text(json.dumps(dict(stage='REC scan only',kc=kc,baseline='B',
                                                          inputs={},objects={})))
            for state in (rec,None):
                proof['input_build']=state
                (pen/'evidence.json').write_text(json.dumps(proof))
                with self.assertRaisesRegex(ValueError,'stale XnuInput'):
                    scan['paired_input'](pen,dict(result_sha256='B',stock_sha256='A'),pen,pen,pen,{},{})

    def test_recovery_preflight(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            expected = d/'REC-INPUT.sha256'
            targets = []
            for name in PAIR['RAM_FILES']:
                path = d/name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('current')
                targets.append(path)
            expected.write_text(''.join(PAIR['sha'](p)+'  '+str(p)+'\n' for p in targets))
            def check(*args, state='running'):
                return sp.run(['sh','-c', 'set -eu\ngetprop() { echo "$SVC"; }\n'+GATE+'echo OK\n',
                               'sh', *args], env=dict(os.environ, SVC=state), cwd=d, capture_output=True)
            self.assertEqual(check('--check',state='stopped').returncode,0)
            self.assertEqual(check('--check','recovery').returncode,0)
            self.assertEqual(check('zero-diag-recovery-1','recovery').returncode,0)
            for args in [(), ('--check','host'), ('abc','observe'), ('--check','recovery','other')]:
                self.assertNotEqual(check(*args).returncode,0)
            self.assertNotEqual(check('abc','recovery',state='stopped').returncode,0)
            for path in targets:
                path.write_text('previous')
                self.assertIn(b'YUDI_REC_INPUT_MISMATCH', check('--check','recovery').stderr)
                self.assertNotEqual(check('abc','recovery').returncode,0)
                path.write_text('current')

    @unittest.skipUnless(os.environ.get('YUDI_REC_COMBINED') and os.environ.get('YUDI_REC_KIT'),
                         'optional local test uses the base kit and a linked bridge')
    def test_bridge_contract(self):
        kit = Path(os.environ['YUDI_REC_KIT']).resolve(strict=True)
        base = Path(os.environ['YUDI_REC_COMBINED']).resolve(strict=True)
        bridge = base/'bridge'
        build = runpy.run_path(str(TOOLS/'boot-menu/build-input-bridge.py'))
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            runtime = Path(tmp)
            build['runtime'](kit, runtime)
            actual = PAIR['check_bridge'](kit, runtime, bridge)
            self.assertEqual(actual, PAIR['sha'](bridge/'display-bridge'))
            bad = runtime/'mismatch'
            bad.mkdir()
            (bad/'display-bridge').write_bytes((bridge/'display-bridge').read_bytes())
            meta = json.loads((bridge/'bridge.json').read_text())
            meta['strong_imports'] += 1
            (bad/'bridge.json').write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, 'bridge ABI receipt'):
                PAIR['check_bridge'](kit, runtime, bad)
            del meta['libs']['lib/libm.so.6']
            (bad/'bridge.json').write_text(json.dumps(meta))
            with self.assertRaisesRegex(ValueError, 'incomplete bridge inputs'):
                PAIR['check_bridge'](kit, runtime, bad)

    @unittest.skipUnless(os.environ.get('YUDI_REC_COMBINED') and os.environ.get('YUDI_REC_PREVIOUS'),
                         'optional local test uses two private kits and a recovery image')
    def test_local_update(self):
        import tarfile
        sys.path.insert(0, str(TOOLS/'installer'))
        self.addCleanup(sys.path.remove, str(TOOLS/'installer'))
        from runtime_update import delta
        base = Path(os.environ['YUDI_REC_COMBINED']).resolve(strict=True)
        before = Path(os.environ['YUDI_REC_PREVIOUS']).resolve(strict=True)
        current = base/'prepared'
        same_image = os.environ.get('YUDI_REC_RENEW_IMAGE')
        image = Path(same_image).resolve(strict=True) if same_image else base/'image'
        image_sha, ram = PAIR['check_image'](image)
        self.assertNotEqual(before,current)
        def package(d):
            text = (d/'candidate.conf').read_text()
            name = text.splitlines()[0].partition('=')[2]
            digest = text.splitlines()[1].partition('=')[2]
            self.assertRegex(digest, r'^[a-f0-9]{64}$')
            self.assertEqual(name, 'kit-'+digest[:16])
            return d/(name+'.tar.gz'), digest
        old,old_sha = package(before)
        new,new_sha = package(current)
        with tempfile.TemporaryDirectory(dir=base) as tmp:
            tmp = Path(tmp)
            runtime = tmp/'run'
            runtime.mkdir(mode=0o700)
            bins = tmp/'bin'
            bins.mkdir()
            env = dict(PATH=str(bins)+':/usr/bin:/bin', CASE=str(tmp), SVC='running')
            def tool(name, script):
                f = bins/name
                f.write_text('#!/bin/sh\nset -eu\n' + script)
                f.chmod(0o700)
            # Keep archives and their launchers byte-identical. Present only
            # the paired ramdisk files to sha256sum in an isolated temporary path.
            tool('sha256sum',r'''if [ "$#" = 2 ] && [ "$1" = -c ] && [ "$2" = REC-INPUT.sha256 ]; then
    sed "s|  /|  $CASE/ram/|" REC-INPUT.sha256 | /usr/bin/sha256sum -c -
else exec /usr/bin/sha256sum "$@"; fi''')
            tool('getprop',r'''case "$1" in
    init.svc.recovery) echo "$SVC";;
    twrp.user.0.decrypt) echo 1;;
    ro.product.device) echo yudi;;
    *) exit 1;;
esac''')
            tool('sh',r'''case "$1" in
    */boot-probe.sh)
        test "$2" = desktop && test "$3" = --check-host || exit 71
        echo hardware-check-requested >>"$CASE/checks"
        exit 0;;
    */start.sh) test "$2" = --check || exit 72;;
esac
exec /bin/sh "$@"''')
            for rel in ram:
                target = tmp/'ram'/rel
                target.parent.mkdir(parents=True,exist_ok=True)
            def mount_snapshot(folder):
                import struct
                with (folder/'recovery.img').open('rb') as f:
                    length = struct.unpack_from('<I',f.read(4096),12)[0]
                    packed = f.read(length)
                with tempfile.TemporaryFile(dir=tmp) as data:
                    sp.run(['lz4','-dc'],input=packed,stdout=data,check=True)
                    data.seek(0)
                    current_files=ram if folder==image else prior_ram
                    for name in (*PAIR['PICK_FILES'],PAIR['OFFER'],*PAIR['FIRST']):
                        (tmp/'ram'/name).unlink(missing_ok=True)
                    for name,content in PAIR['cpio_files'](data,current_files).items():
                        dest=tmp/'ram'/name
                        dest.parent.mkdir(parents=True,exist_ok=True)
                        dest.write_bytes(content)
            prior = os.environ.get('YUDI_REC_PREVIOUS_IMAGE')
            if prior:
                prior = Path(prior).resolve(strict=True)
                # Old and new ZIP digests deliberately differ. Verify the previous
                # image with the supplied original installer, never weaken the new check.
                old_pair = PAIR
                if os.environ.get('YUDI_REC_CHANGE')=='save':
                    older=Path(os.environ['YUDI_REC_PREVIOUS_INSTALLER']).resolve(strict=True)
                    old_pair=runpy.run_path(str(older/'rec/tools/boot-menu/input-pair.py'))
                prior_sha, prior_ram = old_pair['check_image'](prior)
                self.assertNotEqual(prior_sha,image_sha)
                self.assertNotEqual(prior_ram,ram)
                # The file menu alone replaces the recovery executable.
                # Keep selection, host, graphics and original launcher unchanged.
                theme = set(PAIR['THEME'])
                panel = {'system/bin/yudi-native-display'}
                change = os.environ.get('YUDI_REC_CHANGE', 'input')
                changed = {'input':panel, 'guide':theme, 'combined':theme | panel,
                           'approve':{'system/bin/recovery',PAIR['THEME'][0],PAIR['OFFER']},
                           'joint':{'system/bin/recovery',PAIR['THEME'][0]},
                           'rescan':{'system/bin/yudi-recovery.sh'},
                           'switch':{'system/bin/recovery','system/bin/yudi-recovery.sh',PAIR['THEME'][0]},
                           'wake':panel, 'save':set(PAIR['FIRST']),
                           'onboard':set(PAIR['FIRST']) | {'system/bin/recovery',PAIR['THEME'][0]},
                           'files':set(PAIR['PICK_FILES']) | {'system/bin/recovery',PAIR['THEME'][0]}}[change]
                self.assertEqual({k for k in ram.keys()|prior_ram.keys() if prior_ram.get(k)!=ram.get(k)}, changed)
                if change=='files':
                    self.assertEqual(set(ram)-prior_ram.keys(),set(PAIR['PICK_FILES']))
                print('changed ramdisk entries', *sorted(changed))
            else:
                if same_image:
                    self.assertIn(os.environ.get('YUDI_REC_CHANGE'),(None,'power','desktop','capacity','fki-end','fki-tail','fki-extents'))
                else:
                    self.assertNotIn('YUDI_REC_CHANGE', os.environ)
            mount_snapshot(prior or image)
            def script(path):
                s = (TOOLS/path).read_text()
                for x,y in [('/data/adb/yudi-macos',str(runtime)),('/sys/module/xnu',str(tmp/'busy')),
                            ('/data/adb/modules/yudi.macos.launcher/launch.sh',str(tmp/'missing-android-module')),
                            ('/system/bin/yudi-launch.sh',str(image/'kit/device/xiaomi/yudi/recovery/root/system/bin/yudi-launch.sh')),
                            ('/tmp/yudi-recovery-live',str(tmp/'live')),
                            ('/sys/module/yudi_',str(tmp/'module-')),
                            ('"$(id -u)" = 0','1 = 1'),('0:0:700',f'{os.getuid()}:{os.getgid()}:700'),
                            ('0:0:600:1',f'{os.getuid()}:{os.getgid()}:600:1'),
                            ('"$(getprop ro.product.device)" = yudi','1 = 1'),
                            ('"$(uname -r)" = 5.10.272','1 = 1'),
                            ('grep -qw fki_file_sync /proc/kallsyms','true'),('chown -R 0:0 "$tmp"','true')]:
                    s=s.replace(x,y)
                self.assertNotIn('/data/adb/',s)
                return s
            stage = script('device-launch/stage-kit.sh')
            source = TOOLS/'installer/select-kit.sh'
            self.assertEqual((tmp/'ram/system/bin/yudi-select.sh').read_bytes(),source.read_bytes())
            self.assertEqual((current/'select-kit.sh').read_bytes(),source.read_bytes())
            choose = script('installer/select-kit.sh')
            def execute(body,*args,ok=True):
                r = sp.run(['/bin/sh','-s','--',*args],input=body,text=True,env=env,
                           capture_output=True,timeout=120,cwd=tmp)
                self.assertEqual(ok,r.returncode==0,r.stderr[-400:]+r.stdout[-250:])
                return r
            execute(stage,before,old_sha,PAIR['sha'](old))
            execute(choose,'select',old_sha)
            active = runtime/'active.conf'
            original = active.read_bytes()
            self.assertEqual(original,(before/'candidate.conf').read_bytes())
            previous = runtime/'releases'/('kit-'+old_sha[:16])
            hashes={p:h for h,p in (line.split('  ',1) for line in (previous/'sha256.installed').read_text().splitlines())}
            update = tmp/new.name
            count = delta(new,update,hashes)
            self.assertGreater(count,0)
            execute(stage,tmp,new_sha,PAIR['sha'](update),old_sha)
            release=runtime/'releases'/('kit-'+new_sha[:16])
            with tarfile.open(new) as full:
                self.assertEqual(full.extractfile('./sha256.installed').read(),(release/'sha256.installed').read_bytes())
            receipt = json.loads((release/'REC-INPUT.json').read_text())
            self.assertEqual(receipt['recovery_sha256'],image_sha)
            for name,field in [('bin/display-bridge','bridge_sha256'),('firmware/kc.bin','kc_sha256')]:
                self.assertEqual(PAIR['sha'](release/name),receipt[field])
            self.assertEqual((release/'REC-INPUT.sha256').read_text(),''.join(
                ram[name]+'  /'+name+'\n' for name in (*PAIR['RAM_FILES'],*PAIR['PICK_FILES'],PAIR['OFFER'],*PAIR['FIRST']) if name in ram))
            self.assertEqual(active.read_bytes(),original)
            if same_image:
                self.assertFalse(prior)
                prev = json.loads((previous/'REC-INPUT.json').read_text())
                now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                capacity = os.environ.get('YUDI_REC_CHANGE') == 'capacity'
                extra = {'bin/yudi-rec-mem'} if capacity else set()
                self.assertEqual(now.keys(), hashes.keys() | extra)
                changed={k for k in now if hashes.get(k)!=now[k]}
                if capacity:
                    self.assertEqual(receipt,prev)
                    self.assertEqual(changed,extra | {'start-main.sh','boot-probe.sh'})
                    self.assertEqual((release/'bin/yudi-rec-mem').stat().st_mode & 0o777,0o700)
                elif os.environ.get('YUDI_REC_CHANGE') in ('fki-end','fki-tail','fki-extents'):
                    self.assertEqual(changed, {'modules/xnu.ko','REC-INPUT.json','boot-probe.sh'})
                    expected = json.loads((previous/'REC-INPUT.json').read_text())
                    self.assertEqual(expected['wifi']['files']['xnu.ko'], hashes['modules/xnu.ko'])
                    expected['wifi']['files']['xnu.ko'] = now['modules/xnu.ko']
                    self.assertEqual(receipt, expected)
                    self.assertIn(b'YUDI_FKI_END1 stop=', (release/'modules/xnu.ko').read_bytes())
                    variants = ('fki-end', 'fki-tail', 'fki-extents')
                    step = variants.index(os.environ['YUDI_REC_CHANGE'])
                    markers = (b'YUDI_FKI_END1 stop=', b'YUDI_FKI_TAIL1 stop=', b'YUDI_FKI_EXTENTS1 stop=')
                    for folder, level in ((previous, step-1), (release, step)):
                        binary = (folder/'modules/xnu.ko').read_bytes()
                        self.assertEqual(tuple(m in binary for m in markers),
                                         (level >= 0, level == 1, level == 2))
                    self.assertEqual(count, len(hashes)-3)
                elif os.environ.get('YUDI_REC_CHANGE')=='desktop':
                    lock=json.loads((TOOLS/'boot-menu/wifi/desktop/paired.lock.json').read_text())
                    self.assertNotIn('desktop',prev)
                    self.assertEqual(prev['kc_sha256'],lock['parent_kc'])
                    self.assertEqual(receipt,dict(prev,desktop=lock,kc_sha256=lock['kc_sha256']))
                    self.assertEqual(changed,{'firmware/kc.bin','boot-probe.sh','REC-INPUT.json'})
                elif os.environ.get('YUDI_REC_CHANGE')=='power':
                    lock=json.loads((TOOLS/'boot-menu/power-wake/joint.lock.json').read_text())
                    self.assertNotIn('power',prev)
                    self.assertEqual(receipt['power'],lock)
                    for k in ('recovery_sha256','wifi','exchange','protocol'):
                        self.assertEqual(prev[k],receipt[k],k)
                    for key in ('pen_object','input_build','pen_kc'):
                        self.assertEqual(prev[key],receipt['diagnostic'][key])
                    self.assertEqual(prev['kc_sha256'],lock['parent_route'])
                    self.assertEqual(prev['bridge_sha256'],lock['parent_bridge'])
                    self.assertEqual(receipt['kc_sha256'],lock['kc_sha256'])
                    self.assertEqual(receipt['bridge_sha256'],lock['bridge_sha256'])
                    self.assertEqual(changed,{'bin/display-bridge','firmware/kc.bin','REC-INPUT.json','boot-probe.sh'})
                else:
                    self.assertEqual((prev['wifi']['mode'],receipt['wifi']['mode']),('route-v1','route-v2'))
                    for k in ('recovery_sha256','bridge_sha256','pen_object','exchange','diagnostic'):
                        self.assertEqual(prev[k],receipt[k],k)
                    self.assertEqual(changed,{'rec-wifi/wpa_supplicant','rec-wifi/auto.sh','rec-wifi/link.sh',
                                              'rec-wifi/lease.sh','firmware/kc.bin','REC-INPUT.json','boot-probe.sh'})
                expected_probe=(previous/'boot-probe.sh').read_text().replace(prev['kc_sha256'],receipt['kc_sha256'])
                if os.environ.get('YUDI_REC_CHANGE') in ('fki-end','fki-tail','fki-extents'):
                    self.assertEqual(expected_probe.count(hashes['modules/xnu.ko']), 1)
                    expected_probe = expected_probe.replace(hashes['modules/xnu.ko'], now['modules/xnu.ko'])
                if capacity:
                    mem=runpy.run_path(str(TOOLS/'boot-menu/rec-memory.py'))
                    expected_probe=mem['normalize_budget'](expected_probe).replace(mem['FOUR'],mem['ALL']).replace(
                        'phase=insmod\n','phase=insmod\n'+mem['CPU_SELECT'])
                    main,expected_probe=mem['account_hooks']((previous/'start-main.sh').read_text(),expected_probe)
                    self.assertEqual(main,(release/'start-main.sh').read_text())
                self.assertEqual(expected_probe.encode(),(release/'boot-probe.sh').read_bytes())
                print('paired runtime renewal',*sorted(changed))
            if prior:
                prev_receipt = json.loads((previous/'REC-INPUT.json').read_text())
                self.assertEqual(prev_receipt['recovery_sha256'],prior_sha)
                self.assertEqual(prev_receipt['bridge_sha256'],receipt['bridge_sha256'])
                if change=='rescan':
                    switch=PAIR['switch_api']()
                    before_lock,after_lock=switch['profiles']()[:2]
                    desk=runpy.run_path(str(TOOLS/'boot-menu/power-wake/pair.py'))['desktop_lock']
                    self.assertEqual(prev_receipt['switch'],before_lock)
                    self.assertEqual(prev_receipt['desktop'],desk())
                    wifi=prev_receipt['wifi']
                    self.assertEqual(wifi['files']['wpa_supplicant'],before_lock['station'])
                    self.assertEqual(receipt,dict(prev_receipt,recovery_sha256=image_sha,
                                     wifi=dict(wifi,files=dict(wifi['files'],wpa_supplicant=after_lock['station'])),
                                     kc_sha256=after_lock['kc'],desktop=desk(after_lock['kc']),switch=after_lock))
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]},
                                     {switch['WPA'],'firmware/kc.bin','REC-INPUT.json','REC-INPUT.sha256','boot-probe.sh'})
                    self.assertEqual((previous/'boot-probe.sh').read_bytes().replace(before_lock['kc'].encode(),
                                     after_lock['kc'].encode()),(release/'boot-probe.sh').read_bytes())
                    for m in (0,1):
                        for f in (0,1):
                            for r in (0,1):
                                args=((prev_receipt,receipt)[m],(hashes,now)[f],(prior_ram,ram)[r])
                                if m==f==r:
                                    self.assertTrue(switch['binding'](*args))
                                else:
                                    with self.assertRaises(ValueError):
                                        switch['binding'](*args)
                else:
                    self.assertEqual(prev_receipt['kc_sha256'],receipt['kc_sha256'])
                if change=='switch':
                    switch=PAIR['switch_api']()
                    lock=switch['locked']()
                    self.assertNotIn('switch',prev_receipt)
                    self.assertFalse(switch['armed'](prior_ram))
                    self.assertTrue(switch['armed'](ram))
                    self.assertEqual(hashes[switch['WPA']],lock['original_station'])
                    wifi=prev_receipt['wifi']
                    expected=dict(wifi,files=dict(wifi['files'],wpa_supplicant=lock['station']))
                    self.assertEqual(receipt,dict(prev_receipt,recovery_sha256=image_sha,wifi=expected,switch=lock))
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]},
                                     {switch['WPA'],'REC-INPUT.json','REC-INPUT.sha256'})
                    self.assertTrue(switch['binding'](receipt,now,ram))
                    self.assertFalse(switch['binding'](prev_receipt,hashes,prior_ram))
                    for meta,values,parts in ((receipt,now,prior_ram),(prev_receipt,hashes,ram),
                                             (receipt,hashes,ram),(prev_receipt,now,prior_ram)):
                        with self.assertRaises(ValueError):
                            switch['binding'](meta,values,parts)
                    self.assertEqual((release/switch['WPA']).stat().st_mode & 0o777,0o700)
                if change=='save':
                    before_meta=prev_receipt['exchange']
                    after_meta=receipt['exchange']
                    self.assertEqual(receipt,dict(prev_receipt,recovery_sha256=image_sha,exchange=after_meta))
                    self.assertEqual(after_meta['finder'],ram[PAIR['FIRST'][1]])
                    self.assertEqual(before_meta['finder'],prior_ram[PAIR['FIRST'][1]])
                    self.assertEqual(after_meta,dict(before_meta,finder=after_meta['finder'],inputs=after_meta['inputs']))
                    self.assertEqual(after_meta['inputs'],dict(before_meta['inputs'],
                                     **{'build-pick.sh':PAIR['sha'](TOOLS/'boot-menu/files/build-pick.sh')}))
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]}, {'REC-INPUT.json','REC-INPUT.sha256'})
                if change=='onboard':
                    self.assertEqual(set(ram)-prior_ram.keys(),set(PAIR['FIRST']))
                    self.assertEqual(receipt,dict(prev_receipt,recovery_sha256=image_sha))
                if change in ('wake','onboard'):
                    self.assertEqual(receipt['wifi'],prev_receipt['wifi'])
                    self.assertEqual(receipt['exchange'],prev_receipt['exchange'])
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]}, {'REC-INPUT.json','REC-INPUT.sha256'})
                if change=='joint':
                    self.assertEqual(ram[PAIR['OFFER']],prior_ram[PAIR['OFFER']])
                    self.assertEqual(receipt['wifi']['mode'],'route-v2')
                    self.assertEqual(receipt['exchange'],prev_receipt['exchange'])
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]}, {
                        'rec-wifi/wpa_supplicant','REC-INPUT.json','REC-INPUT.sha256'})
                if change=='approve':
                    self.assertEqual(set(ram)-prior_ram.keys(),{PAIR['OFFER']})
                    self.assertEqual(receipt['wifi']['mode'],'route-v2')
                    self.assertEqual(receipt['exchange'],prev_receipt['exchange'])
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]}, {
                        'rec-wifi/auto.sh','rec-wifi/wpa_supplicant','REC-INPUT.json','REC-INPUT.sha256'})
                if change=='files':
                    self.assertNotIn('exchange',prev_receipt)
                    self.assertEqual(receipt['exchange']['schema'],'single-selection-v1')
                    now={p:h for h,p in (row.split('  ',1) for row in (release/'sha256.installed').read_text().splitlines())}
                    self.assertEqual(now.keys(),hashes.keys())
                    self.assertEqual({k for k in now if hashes[k]!=now[k]}, {
                        'rec-wifi/guest.sh','rec-wifi/xnu-net','REC-INPUT.json','REC-INPUT.sha256'})
                self.assertIn('YUDI_REC_INPUT_MISMATCH',execute(choose,'select',new_sha,ok=False).stderr)
                self.assertEqual(active.read_bytes(),original)
                mount_snapshot(image)
                for path in {'files':[PAIR['PICK_FILES'][-1]],'onboard':PAIR['FIRST'],'save':PAIR['FIRST'],
                             'rescan':('system/bin/yudi-recovery.sh',),
                             'switch':('system/bin/yudi-recovery.sh',PAIR['FIRST'][1])}.get(change,()):
                    helper=tmp/'ram'/path
                    helper.rename(tmp/'saved-helper')
                    self.assertIn('YUDI_REC_INPUT_MISMATCH',execute(choose,'select',new_sha,ok=False).stderr)
                    self.assertEqual(active.read_bytes(),original)
                    (tmp/'saved-helper').replace(helper)
            # A mismatched GUI and a busy guest must both leave the old selection intact.
            gui = tmp/'ram/system/bin/recovery'
            gui.rename(tmp/'saved')
            gui.write_bytes(b'previous build')
            self.assertIn('YUDI_REC_INPUT_MISMATCH',execute(choose,'select',new_sha,ok=False).stderr)
            (tmp/'saved').replace(gui)
            self.assertEqual((tmp/'checks').read_text().splitlines(),['hardware-check-requested'])
            (tmp/'busy').mkdir()
            execute(choose,'select',new_sha,ok=False)
            (tmp/'busy').rmdir()
            self.assertEqual(active.read_bytes(),original)
            cut='    mv "$tmp/new" "$active"'
            self.assertEqual(choose.count(cut),1)
            r=execute(choose.replace(cut,'    exit 82'), 'select',new_sha,ok=False)
            self.assertEqual(r.returncode,82)
            self.assertEqual(active.read_bytes(),original)
            execute(choose,'select',new_sha)
            self.assertEqual(active.read_bytes(),(current/'candidate.conf').read_bytes())
            stale = old_sha[:-1]+('1' if old_sha[-1]!='1' else '2')
            execute(choose,'restore-reviewed',new_sha,stale,ok=False)
            self.assertEqual(active.read_bytes(),(current/'candidate.conf').read_bytes())
            if prior:
                mismatch=execute(choose,'restore-reviewed',new_sha,old_sha,ok=False)
                self.assertIn('YUDI_REC_INPUT_MISMATCH',mismatch.stderr)
                self.assertEqual(active.read_bytes(),(current/'candidate.conf').read_bytes())
                mount_snapshot(prior)
                print('Both cross-pair selections refused, old and new ramdisks supplied independently')
            undo = '    mv "$tmp/saved" "$active"'
            self.assertEqual(choose.count(undo),1)
            r=execute(choose.replace(undo,undo+'\n    exit 83'), 'restore-reviewed',new_sha,old_sha,ok=False)
            self.assertEqual(r.returncode,83)
            self.assertEqual(active.read_bytes(),original)
            execute(choose,'restore',new_sha)
            self.assertEqual(active.read_bytes(),original)
            self.assertEqual((tmp/'checks').read_text().splitlines(),['hardware-check-requested']*5)
            self.assertFalse(list(runtime.glob('.selection-*')))
            self.assertFalse((runtime/('selection-kit-'+new_sha[:16])).exists())
            print('reused',count,'delta_bytes',update.stat().st_size,'full_bytes',new.stat().st_size,
                  'mixed/busy/stale confirmation refused, interrupted switch and reviewed restore resumed')


if __name__ == '__main__':
    unittest.main()
