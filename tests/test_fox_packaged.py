# SPDX-License-Identifier: MIT
"""Verify the Actions installation kit, not just the development layout."""
from pathlib import Path
import os
import runpy
import hashlib
import json
import shutil
import tempfile
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
PACK = runpy.run_path(str(ROOT/'tools/boot-menu/package-pair.py'))


class Download(unittest.TestCase):
    def test_power_bound_to_network(self):
        wlan = runpy.run_path(str(ROOT/'tools/boot-menu/rec-wlan.py'))
        power = runpy.run_path(str(wlan['HERE']/'power-wake/pair.py'))
        lock = power['locked']()
        route = json.loads((wlan['WIFI']/'route-guest.lock.json').read_text())['wifi15']
        self.assertEqual(route['kc_sha256'],lock['parent_route'])
        files = {k:hashlib.sha256(k.encode()).hexdigest() for k in wlan['FILES']}
        table = {v:files[k] for k,v in wlan['FILES'].items()}
        table.update({power['KC']:lock['kc_sha256'],power['BRIDGE']:lock['bridge_sha256']})
        valid = dict(kc_sha256=lock['kc_sha256'],bridge_sha256=lock['bridge_sha256'],power=lock,
                     pen_object=lock['power_object'],diagnostic=dict(pen_object=lock['parent_pen']),
                     input_build=dict(object=lock['power_object'],source=lock['input_source']),
                     wifi=dict(mode='route-v2',guest=route['receipt_sha256'],files=files))
        check = wlan['check_binding']
        self.assertEqual(check(valid,table),'route-v2')
        for name in ('wifi','power','input_build','diagnostic','pen_object','kc_sha256','bridge_sha256'):
            with self.subTest(missing=name), self.assertRaises(ValueError):
                check({k:v for k,v in valid.items() if k!=name},table)
        for key in (power['KC'],power['BRIDGE']):
            with self.subTest(stale=key), self.assertRaises(ValueError):
                check(valid,table|{key:'0'*64})
        for bad in (dict(valid,wifi=dict(valid['wifi'],guest='0'*64)),
                    dict(valid,power=dict(lock,parent_route='0'*64)),
                    dict(valid,input_build=dict(valid['input_build'],source='0'*64)),
                    dict(valid,pen_object=lock['parent_pen'])):
            with self.assertRaises(ValueError):
                check(bad,table)

    def test_desktop_pair_required(self):
        api = runpy.run_path(str(ROOT/'tools/boot-menu/power-wake/pair.py'))
        p, d = api['locked'](), api['desktop_lock']()
        self.assertEqual(p['kc_sha256'],d['parent_kc'])
        table = {api['KC']:d['kc_sha256'],api['BRIDGE']:p['bridge_sha256']}
        ok = dict(power=p, desktop=d, wifi={}, kc_sha256=d['kc_sha256'],
                  bridge_sha256=p['bridge_sha256'], pen_object=p['power_object'],
                  diagnostic=dict(pen_object=p['parent_pen']),
                  input_build=dict(object=p['power_object'],source=p['input_source']))
        self.assertEqual(api['binding'](ok,table),p['parent_route'])
        for key in ('desktop','power','wifi'):
            with self.subTest(missing=key),self.assertRaises(ValueError):
                api['binding']({k:v for k,v in ok.items() if k!=key},table)
        for bad in (dict(ok,desktop=dict(d,executable='0'*64)),dict(ok,kc_sha256=p['kc_sha256'])):
            with self.assertRaises(ValueError):
                api['binding'](bad,table)
        with self.assertRaises(ValueError):
            api['binding'](ok,{api['KC']:p['kc_sha256'],api['BRIDGE']:p['bridge_sha256']})

    @unittest.skipUnless(os.getenv('YUDI_DESKTOP_BUILD'),'requires a local desktop and KC candidate')
    def test_desktop_candidate(self):
        root = Path(os.environ['YUDI_DESKTOP_BUILD']).resolve(strict=True)
        api = runpy.run_path(str(root/'installer/rec/tools/boot-menu/power-wake/pair.py'))
        check = api['desktop_pair']
        lock = check(root/'network',root/'ui')
        self.assertEqual(lock['schema'],'desktop-power-v1')
        with tempfile.TemporaryDirectory(dir=root) as t:
            dest = Path(t)
            client = dest/'ui'
            shutil.copytree(root/'ui',client)
            for name in ('build.json','ui.json','YudiWiFiConfirm.app/Contents/Info.plist',
                         'YudiWiFiConfirm.app/Contents/MacOS/YudiWiFiConfirm'):
                f = client/name
                data = f.read_bytes()
                f.write_bytes(data+b'!')
                with self.subTest(damaged=name),self.assertRaises(ValueError):
                    check(root/'network',client)
                f.write_bytes(data)
            broken = dest/'bad'
            broken.mkdir()
            (broken/'desktop.json').write_bytes((root/'network/desktop.json').read_bytes())
            (broken/'kc.bin').write_bytes(b'old')
            with self.assertRaises(ValueError):
                check(broken,client)

    def test_route_binding(self):
        wlan = runpy.run_path(str(ROOT/'tools/boot-menu/rec-wlan.py'))
        versions = json.loads((wlan['WIFI']/'route-guest.lock.json').read_text())
        lock = versions['wifi15']
        files = {k:hashlib.sha256(k.encode()).hexdigest() for k in wlan['FILES']}
        table = {v:files[k] for k,v in wlan['FILES'].items()}
        valid = dict(kc_sha256=lock['kc_sha256'],wifi=dict(
            mode='route-v2',guest=lock['receipt_sha256'],files=files))
        check = wlan['check_binding']
        self.assertEqual(check(valid,table),'route-v2')
        self.assertEqual(check(dict(kc_sha256='1'*64),table),'diagnostic')
        for name in table:
            with self.subTest(missing=name), self.assertRaises(ValueError):
                check(valid,{k:v for k,v in table.items() if k!=name})
            with self.subTest(name=name), self.assertRaises(ValueError):
                check(valid,table | {name:'1'*64})
        for broken in (dict(kc_sha256=lock['kc_sha256']),dict(valid,wifi=None),
                       dict(kc_sha256=versions['kc_sha256']),dict(valid,kc_sha256=versions['kc_sha256']),
                       dict(valid,wifi=dict(valid['wifi'],mode='route-v1')),
                       dict(valid,kc_sha256='1'*64),dict(valid,scan_kc='1'*64)):
            with self.assertRaises(ValueError):
                check(broken,table)

    @unittest.skipUnless(os.getenv('YUDI_REC_WLAN') and os.getenv('YUDI_REC_PREVIOUS'),
                         'requires an actual paired diagnostic and route candidate')
    def test_wlan_delta(self):
        import tarfile
        def read(env):
            folder=Path(os.environ[env])
            (path,)=folder.glob('kit-*.tar.gz')
            with tarfile.open(path) as a:
                meta=json.load(a.extractfile('./REC-INPUT.json'))
                lines=a.extractfile('./sha256.installed').read().decode().splitlines()
                files={p:s for s,p in (line.split('  ',1) for line in lines)}
                script=a.extractfile('./boot-probe.sh').read().decode()
                return meta,files,script
        a,x,probe=read('YUDI_REC_PREVIOUS')
        b,y,after=read('YUDI_REC_WLAN')
        self.assertEqual(x.keys(),y.keys())
        changes={p for p in x if x[p]!=y[p]}
        self.assertEqual(changes,{'REC-INPUT.json','boot-probe.sh','firmware/kc.bin','modules/xnu.ko',
                                  'rec-wifi/wpa_supplicant','rec-wifi/xnu-net',
                                  'rec-wifi/lease.sh','rec-wifi/auto.sh','rec-wifi/link.sh'})
        for name in ('firmware/kc.bin','modules/xnu.ko'):
            self.assertEqual(probe.count(x[name]),1)
            probe=probe.replace(x[name],y[name])
        self.assertEqual(probe,after)
        self.assertEqual(b['diagnostic']['kc'],a['kc_sha256'])
        for k in ('pen_kc','pen_object','protocol','input_build','bridge_sha256','recovery_sha256'):
            self.assertEqual(a[k],b[k])
        wlan=runpy.run_path(str(ROOT/'tools/boot-menu/rec-wlan.py'))
        self.assertEqual(wlan['check_binding'](b,y),'route-v2')
        print('WLAN changed only the KC, six host files, receipt and two embedded hashes')

    def controls(self, kit, output):
        digest = '9'*64
        rev = 'kit-'+digest[:16]
        (output/'candidate.conf').write_text(f'revision={rev}\nlauncher_sha256={digest}\n')
        (output/(rev+'.tar.gz')).write_bytes(b'transfer')
        builder = runpy.run_path(str(kit/'prepare.py'))
        builder['recovery_commands'](output,digest)
        for name, src in (('stage-kit.sh','device-launch'),('select-kit.sh','installer')):
            self.assertEqual((output/name).read_bytes(),(ROOT/'tools'/src/name).read_bytes())

    def test_download_without_checkout(self):
        with tempfile.TemporaryDirectory() as d:
            base = Path(d)
            kit = base/'download'
            kit.mkdir()
            for name, source in (('prepare.py','prepare-kit.py'),('select-kit.sh','installer/select-kit.sh'),
                                 ('stage-kit.sh','device-launch/stage-kit.sh')):
                shutil.copyfile(ROOT/'tools'/source,kit/name)
            PACK['pack'](kit/'rec')
            self.controls(kit,base)
            with self.assertRaises(ValueError):
                PACK['pack'](kit/'rec')
            recipe = runpy.run_path(str(kit/'rec/tools/boot-menu/input-pair.py'))
            self.assertEqual(recipe['ROOT'],kit/'rec')
            for path in (kit/'rec').rglob('*'):
                self.assertFalse(path.is_symlink())
                self.assertNotIn(path.suffix,('.img','.log','.ko','.bin','.ipsw','.pem'))
            self.assertFalse((kit/'rec/out').exists())

    def test_conflicting_radio_inputs(self):
        for more in (['--check'], ['--core-only'], ['--recovery-wifi','wifi'],
                     ['--network-dns','auto'], ['--rec-scan-pair','kernel','modules']):
            result = subprocess.run([sys.executable, '-B', ROOT/'tools/prepare-kit.py',
                                     '--rec-guest','probe', *more], capture_output=True)
            self.assertNotEqual(0, result.returncode)
            self.assertIn(b'Use --rec-guest only', result.stderr)

    @unittest.skipUnless(os.environ.get('YUDI_INSTALLER_DIR'), 'requires actual assembled installer')
    def test_actions_artifact(self):
        kit = Path(os.environ['YUDI_INSTALLER_DIR']).resolve()
        rev = runpy.run_path(str(kit/'prepare.py'))['verify'](kit)
        self.assertEqual(rev,(kit/'SOURCE-REVISION').read_text().strip())
        if json.loads((kit/'kernel/kernel.json').read_text()).get('memory_profile')!='fki-loans-v1':
            self.assertFalse((kit/'rec').exists())
            self.assertFalse((kit/'rec-radio').exists())
            self.assertFalse((kit/'rec-wlan').exists())
            return
        with tempfile.TemporaryDirectory() as d:
            tmp = Path(d)
            self.controls(kit,tmp)
            PACK['pack'](tmp/'expected')
            def contents(base):
                return {str(p.relative_to(base)):hashlib.sha256(p.read_bytes()).hexdigest()
                        for p in base.rglob('*') if p.is_file()}
            self.assertEqual(contents(tmp/'expected'),contents(kit/'rec'))
            wlan = runpy.run_path(str(kit/'rec/tools/boot-menu/rec-wlan.py'))
            first = runpy.run_path(str(kit/'rec/tools/boot-menu/files/onboard/kit.py'))
            if os.getenv('GITHUB_ACTIONS')=='true' or (kit/'rec-onboard').exists():
                receipt = first['verify'](kit)
                self.assertEqual(receipt['schema'],'finder-once-v1')
                local = tmp/'first'
                for part in ('rec-files','rec-onboard'):
                    shutil.copytree(kit/part,local/part)
                for name in ('rec-files/Yudi-Exchange.zip','rec-onboard/yudi-file-first'):
                    target = local/name
                    original = target.read_bytes()
                    target.write_bytes(original+b'!')
                    with self.subTest(damaged=name), self.assertRaises(ValueError):
                        first['verify'](local)
                    target.write_bytes(original)
            route = tmp/'rec-wlan'
            shutil.copytree(kit/'rec-wlan',route)
            proof = wlan['verify'](route,kit)
            for item in (*wlan['FILES'],wlan['OFFER'],'route-host.json'):
                with self.subTest(wlan=item):
                    target = route/item
                    saved = target.read_bytes()
                    if item == wlan['OFFER']:
                        target.write_bytes(b'wrong scanner')
                    elif item == 'route-host.json':
                        target.write_text(json.dumps(dict(proof,radio='0'*64)))
                    else:
                        src = 'modules' if item=='xnu.ko' else 'station/run'
                        shutil.copyfile(kit/'rec-radio'/src/item,target)
                    with self.assertRaises(ValueError):
                        wlan['verify'](route,kit)
                    target.write_bytes(saved)
            # Falsely listing a diagnostic executable as a new build is not a valid route.
            shutil.copyfile(kit/'rec-radio/station/run/xnu-net',route/'xnu-net')
            (route/'route-host.json').write_text(json.dumps(wlan['record'](route,kit)))
            with self.assertRaisesRegex(ValueError,'invalid route member'):
                wlan['verify'](route,kit)
            first = runpy.run_path(str(ROOT/'tools/boot-menu/locale/pack.py'))
            self.assertEqual((kit/'Yudi-Start.zip').read_bytes(), first['build']())
            radio = runpy.run_path(str(kit/'rec/tools/boot-menu/rec-radio.py'))
            packed = tmp/'rec-radio'
            shutil.copytree(kit/'rec-radio', packed)
            radio['verify'](packed, kit)
            for rel in ['modules/xnu.ko','station/run/wpa_supplicant','station/licenses/wpa',
                        'station/RUN.sha256','station/run/auto.sh']:
                with self.subTest(path=rel):
                    f = packed/rel
                    data = f.read_bytes()
                    f.write_bytes(data+b'changed')
                    with self.assertRaises(ValueError):
                        radio['verify'](packed,kit)
                    f.write_bytes(data)
            proof = packed/'modules/host.json'
            prior = json.loads(proof.read_text())
            for key in ('original', 'exports', 'modules', 'fki'):
                mixed = json.loads(json.dumps(prior))
                mixed['base'][key] = '0'*len(mixed['base'][key])
                proof.write_text(json.dumps(mixed))
                with self.assertRaisesRegex(ValueError, 'revision or build inputs'):
                    radio['verify'](packed,kit)
            shutil.copyfile(kit/'rec-radio/modules/host.json',proof)
            extra = packed/'station/run/wpa.conf'
            extra.write_text('test fixture')
            with self.assertRaisesRegex(ValueError, 'file set'):
                radio['verify'](packed,kit)
            extra.unlink()
            f = packed/'station/run/xnu-net'
            f.unlink()
            with self.assertRaisesRegex(ValueError, 'file set'):
                radio['verify'](packed,kit)
            f.symlink_to(kit/'rec-radio/station/run/xnu-net')
            with self.assertRaisesRegex(ValueError, 'linked'):
                radio['verify'](packed,kit)


if __name__ == '__main__':
    unittest.main()
