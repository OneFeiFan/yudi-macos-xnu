# SPDX-License-Identifier: MIT
"""Drive the last collection step with stand-ins for every private input.

preboot.py itself is executed. Compilers, the linker and the vendor collection
are replaced, so this proves what they are asked for, not what they produce.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
WIFI = ROOT/'tools/boot-menu/wifi'
PAIR = runpy.run_path(str(WIFI/'native/pair.py'))
real_verify = {'verify': lambda *a, **k: None}
exec('DRIVERS = ("XnuEthernet", "XnuCpuMetal", "XnuDrm")\ndef verify(*a, **k): pass\n', real_verify)
BASE = {'com.apple.kernel', 'org.xnulinux.driver.XnuEthernet'}


class KernelLayout(unittest.TestCase):
    def setUp(self):
        self.kernel = dict(name='__TEXT_EXEC', va=0x3000, size=16, fileoff=0, filesize=16)
        self.kext = dict(name='__TEXT_EXEC', va=0x2ff0, size=16, fileoff=16, filesize=16)
        shared = dict(self.kernel, name='__LINKEDIT', va=0x8000, fileoff=32)
        images = {'com.apple.kernel': [self.kernel, shared], PAIR['NFS'][0]: [self.kext, shared]}
        self.image = SimpleNamespace(entries=images, macho=lambda name: {'segments': images[name]},
                                     data=b'codecpu_time\0...', file_offset=lambda addr, size: addr-0x3000)
        self.sections = {b'__text': (0x3000, b'code'), b'__cstring': (0x3004, b'cpu_time\0')}

    def test_adjacent_code_and_shared_symbols(self):
        PAIR['check_layout'](self.image, self.sections)

    def test_nfs_overlaps_even_if_text_is_intact(self):
        self.kext['va'] += 4
        with self.assertRaisesRegex(ValueError, 'filesystems.nfs .*overlaps kernel .*at va'):
            PAIR['check_layout'](self.image, self.sections)

    def test_aliased_file_offsets(self):
        self.kext['fileoff'] -= 4
        with self.assertRaisesRegex(ValueError, 'overlaps kernel .*at fileoff'):
            PAIR['check_layout'](self.image, self.sections)

    def test_modified_branch_or_literal_without_overlap(self):
        for offset, section in ((0, '__text'), (4, '__cstring')):
            with self.subTest(section=section):
                self.image.data = b'codecpu_time\0...'
                self.image.data = self.image.data[:offset]+b'X'+self.image.data[offset+1:]
                with self.assertRaisesRegex(ValueError, 'differs in '+section):
                    PAIR['check_layout'](self.image, self.sections)


class Pair(unittest.TestCase):
    def run_step(self, nfs, produced=None, turnip=None):
        seen = {'audits': []}
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            d = Path(d)
            folder = d/'linked'
            (folder/'guest').mkdir(parents=True)
            (folder/'guest/kc.bin').write_bytes(b'native collection')
            (folder/'guest/menu.json').write_text('{}')
            (folder/'desktop.lock.json').write_text(json.dumps(dict(
                kc_sha256=sha256(b'native collection').hexdigest(), receipt_sha256=sha256(b'{}').hexdigest())))
            previous = PAIR['linked'](folder)

            def need(ok, message):
                if not ok:
                    raise ValueError(message)

            def pin(path, digest):
                need(sha256(Path(path).read_bytes()).hexdigest() == digest, 'pin '+str(path))

            def compile_wifi(kit, stock, tree, net, pen, network, variant, **options):
                seen['stage'] = (Path(compile_wifi.__globals__['HERE'])/'desktop/stage.py').resolve()
                (network/'test.kc').write_bytes(b'native collection')
                return {'objects': {}}

            (d/'stock').write_bytes(b'native collection')
            spec = ROOT/'source/xnulinux/kexts/XnuDisplay/XnuDisplay.json'
            verify = real_verify['verify']
            fake = dict(ROOT=ROOT, KIT=d, TREE=d, NET=d, STOCK=d/'stock', PEN=d, pin=pin, need=need, WIFI=WIFI,
                        digest=lambda p: sha256(Path(p).read_bytes()).hexdigest(),
                        ROUTE={'RESUME': 'r', 'WLAN': 'com.apple.iokit.IO80211Family', 'kernel_info': lambda k: {'keep': ['com.apple.filesystems.apfs']}},
                        POWER={'guest': lambda *a: (d/'input.o', None)}, KERNEL={'OUT': d/'work', 'ACTIVE': 'active'},
                        specs=lambda *a: ['XnuEthernet.json']+([spec, 'a/XnuCpuMetal.json', 'a/XnuDrm.json'] if turnip else []), VERIFY=verify,
                        PARSER=lambda data: SimpleNamespace(entries=base if data == b'native collection' else json.loads(data)))
            real = runpy.run_path
            base = BASE | ({'org.xnulinux.driver.XnuCpuMetal', 'org.xnulinux.driver.XnuDrm'} if turnip else set())

            def load(path, *args, **kw):
                name = Path(path).as_posix()
                if name.endswith('halt/trace/guest.py'):
                    return fake
                if name.endswith('route-guest.py'):
                    return {'_compile': compile_wifi}
                if name.endswith('audit.py'):
                    return {'check': lambda *a: seen['audits'].append(Path(path).relative_to(WIFI).as_posix())}
                return real(path, *args, **kw)

            def link(command, **options):
                if 'XnuDisplay' in command:
                    self.assertIn(spec.with_suffix('.cpp'), command)
                    self.assertIn('YUDI_NATIVE_SCANOUT=1', command)
                    out = Path(options['cwd'])/'out/x12377/native-kexts/XnuDisplay'
                    out.mkdir(parents=True)
                    obj = out/'XnuDisplay.o'
                    obj.write_bytes(b'compiled display')
                    (out/'objects.json').write_text(json.dumps([str(obj)]))
                    seen['display'] = out/'objects.json'
                    return
                if 'YudiGpu' in command:               # the kext's compiler
                    seen['kext'], out = list(map(str, command)), Path(options['cwd'])/'out/x12377/native-kexts/YudiGpu'
                    out.mkdir(parents=True)
                    (out/'objects.json').write_text('[]')
                    return
                if turnip:
                    display, = [Path(p) for p in command if Path(p).name == 'XnuDisplay.json']
                    self.assertNotEqual(display, spec)
                    self.assertEqual(json.loads(display.read_bytes())['libraries']['org.xnulinux.driver.YudiGpu'], '1.0.0')
                    self.assertEqual(json.loads(display.read_bytes())['objects'], str(seen['display']))
                seen['command'] = list(map(str, command))
                Path(command[5]).write_text(json.dumps(sorted(produced if produced is not None else base | set(command) & set(PAIR['NFS']))))
            environment = dict(os.environ)
            with mock.patch('runpy.run_path', load), mock.patch('subprocess.run', link):
                scope = PAIR['recipe'](previous, nfs, turnip)
                if turnip:
                    seen['names'] = scope['GPU']
                    scope['GPU']['drivers'].__globals__['runpy'] = SimpleNamespace(run_path=lambda p: {'sdk': lambda *a: d/'build-native-kext.py'}
                                                                                    if p.endswith('controller-abi.py') else real(p))

                def kernel(work):
                    (work/'kernel-k27.macho').write_bytes(b'kernel')
                    return work/'kernel-k27.macho', {}, 'control'
                if nfs:
                    scope['layout'] = {'verify': lambda old, new: seen.update(nfs_verified=True)}
                scope['kernel'] = kernel
                scope['check_kernel'] = lambda image, path: seen.update(layout=path.read_bytes())
                try:
                    scope['build'](d/'result')
                finally:
                    os.environ.clear()
                    os.environ.update(environment)
            seen['pair'] = json.loads((d/'result/pair.json').read_text())
            seen['previous'] = previous
            seen['checked'] = verify.__globals__['DRIVERS']
        return seen

    def test_uses_the_native_station(self):
        seen = self.run_step(False)
        self.assertEqual(seen['stage'], WIFI/'native/stage.py')
        self.assertEqual(seen['layout'], b'kernel')
        self.assertEqual(seen['audits'], ['native/audit.py'])
        self.assertEqual(seen['pair']['base_kc'], seen['previous'])
        self.assertFalse(set(PAIR['NFS']) & set(seen['command']))

    def test_nfs_is_optional_and_checked(self):
        seen = self.run_step(True)
        self.assertTrue(seen['nfs_verified'])
        command = seen['command']
        self.assertEqual(Path(command[2]), WIFI/'native/nfs-layout.py')
        for name in PAIR['NFS']:
            self.assertLess(command.index('--keep'), command.index(name))
            self.assertLess(command.index(name), command.index('--native'))
        with self.assertRaisesRegex(ValueError, 'fileset changed'):
            self.run_step(True, produced=BASE)
        with self.assertRaisesRegex(ValueError, 'fileset changed'):
            self.run_step(False, produced=BASE | set(PAIR['NFS']))

    @unittest.skipUnless('TURNIPMETAL' in os.environ, 'set TURNIPMETAL')
    def test_the_gpu_path_takes_two_drivers_places(self):
        prefix = 'org.xnulinux.driver.'
        new = BASE | {prefix+'YudiGpu'}
        seen = self.run_step(False, new, os.environ['TURNIPMETAL'])
        native = [Path(n).name for n in seen['command'][seen['command'].index('--native')+1:]]
        self.assertEqual(native, ['XnuEthernet.json', 'YudiGpu.json', 'XnuDisplay.json'])
        self.assertEqual(seen['pair']['display']['object'], sha256(b'compiled display').hexdigest())
        self.assertIn('YudiGpu/ScanoutProbe.h', seen['pair']['display']['inputs'])
        self.assertIn('XnuDisplay/ScanoutUpdate.h', seen['pair']['display']['inputs'])
        self.assertTrue(seen['pair']['gpu'])
        self.assertIn('YudiGpu', seen['checked'])
        self.assertFalse({'XnuDrm', 'XnuCpuMetal'} & set(seen['checked']))
        self.assertEqual(sum(a.endswith('.cpp') for a in seen['kext']), 12)
        self.assertIn('k27-obj', seen['kext'])
        self.run_step(True, new | set(PAIR['NFS']), os.environ['TURNIPMETAL'])
        with self.assertRaisesRegex(ValueError, 'fileset changed'):
            self.run_step(False, new | {prefix+'XnuDrm'}, os.environ['TURNIPMETAL'])

    @unittest.skipUnless('K27_SOURCE' in os.environ, 'set K27_SOURCE to the tree with the hosted patches')
    def test_the_kernel_gets_its_interrupt(self):
        gpu = runpy.run_path(str(ROOT/'tools/gpu-native/build/collection.py'))
        apply = runpy.run_path(str(ROOT/'source/xnulinux/scripts/apply-hosted-patches.py'))['apply_series']
        with tempfile.TemporaryDirectory() as d:
            (Path(d)/'bsd/kern').mkdir(parents=True)   # compile_delta() leaves its sources in the same place
            (Path(d)/'bsd/kern/kern_exec.c').touch()
            unit = gpu['unit'](Path(os.environ['K27_SOURCE']), Path(d), apply)
            self.assertIn('linux64_set_host_event_handler', (Path(d)/unit).read_text())

    def test_old_recipe_would_have_used_the_old_station(self):
        text = PAIR['PREBOOT'].read_text()
        self.assertIn("queue/segments/stage.py", text)
        self.assertIn("queue/segments/audit.py", text)


if __name__ == '__main__':
    unittest.main()
