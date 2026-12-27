"""Local-only tests of the Actions installer and the Android selection transaction."""
import gzip
import io
import importlib.util
import zipfile
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT/'tools/installer'
sys.path.insert(0, str(SCRIPTS))
import kernel_release
import yudi


class Installer(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def test_download_checks_digest_traversal_and_files(self):
        spec = importlib.util.spec_from_file_location('getter', ROOT/'tools/get-yudi-kit.py')
        getter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(getter)
        archive = self.root/'input.zip'
        with zipfile.ZipFile(archive, 'w') as z:
            z.writestr('yudi.py', b'script')
            z.writestr('REVISIONS.json', b'{}')
            z.writestr('SHA256SUMS', hashlib.sha256(b'script').hexdigest()+'  ./yudi.py\n')
        with self.assertRaisesRegex(ValueError, 'digest|SHA-256'):
            getter.extract(archive, self.root/'bad', 'wrong')
        getter.extract(archive, self.root/'ok', 'sha256:' + yudi.sha(archive))
        self.assertEqual((self.root/'ok/yudi.py').read_bytes(), b'script')
        with zipfile.ZipFile(archive, 'a') as z:
            z.writestr('../outside', 'unexpected')
        with self.assertRaisesRegex(ValueError, 'Unsafe'):
            getter.extract(archive, self.root/'bad', 'sha256:' + yudi.sha(archive))
        self.assertFalse((self.root/'outside').exists())

    def test_select_exact_kit_profile(self):
        spec = importlib.util.spec_from_file_location('getter', ROOT/'tools/get-yudi-kit.py')
        getter = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(getter)
        profiles = [('b13', 'fki-loans-v1'), ('b13', 'fki-extents-v1'), ('b13', 'contiguous'),
                    ('legacy', 'contiguous')]
        runs = [dict(id=i, event='workflow_dispatch',
                     display_title='Yudi install kit · ' + g + (' · ' + m if i < 3 else ''))
                for i, (g, m) in enumerate(profiles, 1)]
        for idx, (graphics, memory) in enumerate(profiles, 1):
            out = self.root/str(idx)
            archive = self.root/f'{idx}.zip'
            files = {'yudi.py': b'fixture', 'REVISIONS.json': b'{"installer":"r"}',
                     'guest/release/MANIFEST.json': json.dumps({'graphics':graphics}).encode(),
                     'kernel/kernel.json': json.dumps({'memory_profile':memory} if idx < 3 else {}).encode()}
            with zipfile.ZipFile(archive, 'w') as z:
                for name, data in files.items():
                    z.writestr(name, data)
                z.writestr('SHA256SUMS', ''.join(hashlib.sha256(data).hexdigest()+'  ./'+name+'\n'
                                               for name, data in files.items()))

            def api(repo, path, *, out=None):
                if path.startswith('workflows/'):
                    return json.dumps({'workflow_runs':runs})
                if path == f'runs/{idx}':
                    return json.dumps(dict(runs[idx-1], conclusion='success', head_branch='main',
                        path='.github/workflows/install-kit.yml', head_repository={'full_name':repo},
                        head_sha='r', html_url='fixture'))
                if path == f'runs/{idx}/artifacts?per_page=100':
                    name = 'yudi-install-kit' + ('-' + memory if idx < 3 else '')
                    return json.dumps({'artifacts':[dict(name=name, expired=False, id=idx,
                         size_in_bytes=archive.stat().st_size, digest='sha256:' + yudi.sha(archive))]})
                self.assertEqual(path, f'artifacts/{idx}/zip')
                out.write(archive.read_bytes())

            args = ['getter', '--output', str(out), '--graphics', graphics]
            if idx < 3:
                args += ['--memory-profile', memory]
            with patch.object(getter, 'api', api), patch.object(getter.shutil, 'which', return_value='gh'), \
                    patch.object(getter.os, 'umask'), patch.object(sys, 'argv', args):
                getter.main()
            self.assertTrue((out/'kernel/kernel.json').is_file())

    def test_check_guest_pair_before_disk_io(self):
        kit = self.root/'guest/release'
        kit.mkdir(parents=True)
        (kit/'MANIFEST.json').write_text(json.dumps({'guest_code_directories': [{'sha256': 'current'}]}))
        (self.root/'trustcache.bin').write_bytes(b'fixture')
        doc = {'trustcache_sha256': yudi.sha(self.root/'trustcache.bin'), 'binaries': [{'sha256': 'old'}]}
        manifest = self.root/'trustcache-manifest.json'
        with patch.object(yudi, 'KIT', self.root):
            manifest.write_text(json.dumps(doc))
            with self.assertRaisesRegex(ValueError, 'does not match'):
                yudi.verify_firmware(self.root)
            doc['binaries'][0]['sha256'] = 'current'
            manifest.write_text(json.dumps(doc))
            yudi.verify_firmware(self.root)

    def test_companion_is_portable_without_private_keys_and_checked_on_import(self):
        src = self.root/'private'
        src.mkdir()
        (src/'kc.bin').write_bytes(b'kernel')
        (src/'keystore.bin').write_bytes(b'never copy this')
        (src/'trustcache.bin').write_bytes(b'existing input')
        (src/'trustcache-manifest.json').write_text(json.dumps({
            'trustcache_sha256': yudi.sha(src/'trustcache.bin'), 'binaries': [{'sha256': 'approved'}]}))
        bundle = self.root/'kit'
        (bundle/'guest/release').mkdir(parents=True)
        (bundle/'kernel').mkdir()
        (bundle/'kernel/kernel.json').write_text(json.dumps({'result_sha256': yudi.sha(src/'kc.bin')}))
        meta = bundle/'guest/release/MANIFEST.json'
        meta.write_text(json.dumps({'guest_code_directories': [{'sha256': 'approved'}],
                                    'hostdisk_payload_sha256': 'abc'}))
        disk = self.root/'mac.img.zst'
        sidecar = yudi.companion(disk)
        with patch.object(yudi, 'KIT', bundle):
            yudi.pack_inputs(src, sidecar, 'a'*64)
            with zipfile.ZipFile(sidecar) as f:
                self.assertEqual(set(f.namelist()), set(yudi.INPUT_FILES) | {'inputs.json'})
            dest, digest = yudi.resolve_inputs(None, disk, self.root/'clean', None)
            self.assertEqual(digest, 'a'*64)
            self.assertEqual((dest/'kc.bin').read_bytes(), b'kernel')
            with self.assertRaisesRegex(ValueError, 'Conflicting'):
                yudi.resolve_inputs(None, disk, self.root/'clean', 'b'*64)
            meta.write_text(json.dumps({'hostdisk_payload_sha256': 'different'}))
            with self.assertRaisesRegex(ValueError, 'different guest'):
                yudi.resolve_inputs(None, disk, self.root/'clean', None)

    def test_cli_sign_and_saved_status_are_independent_of_disk_argument(self):
        with patch.object(yudi, 'run'), patch.object(yudi, 'sign') as sign, \
                patch('sys.argv', ['yudi.py', 'sign', '--state', str(self.root)]), \
                patch.object(yudi.os, 'umask'):
            yudi.main()
            sign.assert_called_once_with(self.root)

    def test_dns_uses_active_network_only(self):
        dev = Mock()
        dev.shell.return_value = ('Active default network: 102\nnetwork{100} DnsAddresses: [ /192.0.2.3 ]\n'
                                  'network{102} DnsAddresses: [ /::1, /127.0.0.1, /192.168.1.1 ]')
        self.assertEqual(yudi.android_dns(dev), '192.168.1.1')
        dev.shell.return_value = 'Active default network: 101\nnetwork{100} DnsAddresses: [ /192.0.2.3 ]'
        with self.assertRaisesRegex(ValueError, 'No usable IPv4'):
            yudi.android_dns(dev)

    def test_local_archive_mismatch_and_resume(self):
        src = self.root/'backup.gz'
        src.write_bytes(gzip.compress(b'raw'))
        with self.assertRaisesRegex(ValueError, 'Wrong uncompressed'):
            yudi.disk_source(src, self.root, '0'*64)
        self.assertFalse(list(self.root.glob('*.img')))
        result, digest = yudi.disk_source(src, self.root)
        self.assertEqual(result.read_bytes(), b'raw')
        with patch('gzip.open', side_effect=AssertionError('unnecessary restore')):
            self.assertEqual(yudi.disk_source(src, self.root), (result, digest))
        result.write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'changed'):
            yudi.disk_source(src, self.root)

    def test_ambiguous_device_stops(self):
        with patch.object(yudi, 'run', return_value=SimpleNamespace(stdout='a\tdevice\nb\tdevice\n')), \
                patch.object(yudi.shutil, 'which', return_value='adb'):
            with self.assertRaisesRegex(ValueError, 'one authorized'):
                yudi.Device(None)

    def test_select_one_yudi_from_multiple_adb_targets(self):
        entries = 'a device product:other device:other\nb device model:tablet device:yudi\n'
        with patch.dict(os.environ, ADB='adb'), patch.object(yudi, 'run') as run:
            run.return_value.stdout = entries
            self.assertEqual(yudi.Device(None).serial, 'b')
            run.return_value.stdout += 'c device device:yudi\n'
            with self.assertRaisesRegex(ValueError, 'one authorized'):
                yudi.Device(None)
            run.return_value.stdout = 'a device device:other'
            with self.assertRaisesRegex(ValueError, 'one authorized'):
                yudi.Device(None)

    def test_wrong_device_never_uses_root(self):
        with patch.dict(os.environ, ADB='adb'):
            dev = yudi.Device('test')
        dev.shell = Mock(return_value='other')
        with self.assertRaisesRegex(ValueError, 'Wrong tablet'):
            dev.preflight()
        dev.shell.assert_called_once_with('getprop ro.product.device')

    def test_direct_heap_required_for_start_but_not_recovery(self):
        with patch.dict(os.environ, ADB='adb'):
            dev = yudi.Device('test')
        with tempfile.TemporaryDirectory() as tmp, patch.object(yudi, 'KIT', Path(tmp)):
            meta = Path(tmp)/'guest/release/MANIFEST.json'
            meta.parent.mkdir(parents=True)
            meta.write_text('{"graphics":"b13"}')
            kernel = Path(tmp)/'kernel/kernel.json'
            kernel.parent.mkdir()
            kernel.write_text('{}')
            common = ['yudi', '5.10.272', '0']
            tail = ['', '', '', 'package:' + yudi.LEGACY]
            dev.shell = Mock(side_effect=common + ['missing'])
            with self.assertRaisesRegex(ValueError, 'dma_heap/system'):
                dev.preflight(graphics=True)
            dev.shell = Mock(side_effect=common + ['ok'] + tail)
            self.assertEqual(dev.preflight(graphics=True), yudi.LEGACY)
            dev.shell = Mock(side_effect=common + tail)
            self.assertEqual(dev.preflight(), yudi.LEGACY)
            meta.write_text('{"graphics":"legacy"}')
            dev.shell = Mock(side_effect=common + tail)
            self.assertEqual(dev.preflight(graphics=True), yudi.LEGACY)

    def test_split_preflight_before_disk_or_upgrade(self):
        with patch.dict(os.environ, ADB='adb'), patch.object(yudi, 'KIT', self.root):
            dev = yudi.Device('test')
            for file, value in [('guest/release/MANIFEST.json', '{"graphics":"b13"}'),
                                ('kernel/kernel.json', '{"memory_profile":"fki-loans-v1"}')]:
                meta = self.root/file
                meta.parent.mkdir(parents=True)
                meta.write_text(value)
            (self.root/'device-launch').symlink_to(ROOT/'tools/device-launch')
            for install, fn in [(True, 'yudi_fki_budget install'), (False, 'yudi_fki_host')]:
                dev.shell = Mock(side_effect=['yudi', '5.10.272', '0', 'ok', ValueError('fixed carve')])
                with self.assertRaisesRegex(ValueError, 'fixed carve'):
                    dev.preflight(install=install, graphics=True)
                command, root, data = dev.shell.call_args.args
                self.assertEqual((command, root), ('sh -s', True))
                self.assertEqual(data.decode().splitlines()[-1], fn + ' /proc /sys/module/fki/parameters')
                subprocess.run(['sh', '-n'], input=data, check=True)
            # A blocked candidate cannot disable inspection or rollback.
            dev.shell = Mock(side_effect=['yudi', '5.10.272', '0', '', '', '', 'package:' + yudi.LEGACY])
            self.assertEqual(dev.preflight(), yudi.LEGACY)

    def test_preflight_guards_and_reuses_existing_app(self):
        with patch.dict(os.environ, ADB='adb'):
            dev = yudi.Device('test')
        dev.shell = Mock(side_effect=['yudi', '5.10.272', '0', '', '', '', '', 'package:' + yudi.LEGACY])
        self.assertEqual(dev.preflight(True), yudi.LEGACY)
        self.assertIn('fki_file_sync', dev.shell.call_args_list[3].args[0])
        self.assertIn(yudi.IDLE, dev.shell.call_args_list[-2].args)

    def test_two_apps_use_the_surface_owner_and_remember_the_bound_package(self):
        with patch.dict(os.environ, ADB='adb'):
            dev = yudi.Device('test')
        both = 'package:' + yudi.APP + '\npackage:' + yudi.LEGACY
        answers = ['yudi', '5.10.272', '0', '', '', '', both]
        for owner in (yudi.LEGACY, yudi.APP):
            layer = 'SurfaceView[' + owner + '/com.anland.consumer.MainActivity]'
            dev.shell = Mock(side_effect=answers + [layer])
            self.assertEqual(dev.preflight(), owner)
            dev.shell = Mock(side_effect=answers)
            self.assertEqual(dev.preflight(preferred=owner), owner)
        dev.shell = Mock(side_effect=answers + [''])
        self.assertEqual(dev.preflight(), yudi.LEGACY)
        dev.shell = Mock(side_effect=answers + ['SurfaceView['+yudi.APP+'/a] SurfaceView['+yudi.LEGACY+'/a]'])
        with self.assertRaisesRegex(ValueError, 'Both Anland'):
            dev.preflight()

    def test_frame_evidence_requires_both_sources(self):
        frame = '17995221526572,1,shared,1,0'
        line = 'source=shared snapshot=0 gpu_blits=3 host_uploads=0 shared_flips=3 presented=3'
        self.assertTrue(yudi.shared(frame, line))
        self.assertFalse(yudi.shared(frame, line.replace('presented=3', 'presented=0')))
        self.assertFalse(yudi.shared(frame, line.replace('snapshot=0', 'snapshot=1')))
        self.assertFalse(yudi.shared(frame[:-1] + '1', line))
        self.assertFalse(yudi.shared(frame.replace('shared', 'raw'), line))

    def test_button_selection_is_read_only_and_compares_the_full_digest(self):
        record = {'launcher': 'a'*64}
        live = 'kit-' + 'a'*16
        cfg = self.root/'active.conf'
        dev = Mock()
        def shell(cmd, root):
            self.assertTrue(root)
            return subprocess.check_output(['sh', '-ec', cmd], text=True).strip()
        dev.shell.side_effect = shell
        def check(expected):
            with patch('sys.stdout', new_callable=io.StringIO) as out:
                yudi.report_selection(dev, record)
            self.assertIn('YUDI_SELECTION ' + expected + ' live=' + live, out.getvalue())
            self.assertEqual('select --confirmed-desktop' in out.getvalue(), expected in ('unset', 'different'))
        with patch.object(yudi, 'ROOT', str(self.root)):
            check('unset')
            self.assertFalse(cfg.exists())
            for rev, digest, expected in [('ports-legacy', 'b'*64, 'different'),
                                          (live, 'a'*63+'b', 'unknown'),
                                          (live, 'a'*64, 'match')]:
                original = f'revision={rev}\nlauncher_sha256={digest}\n'
                cfg.write_text(original)
                check(expected)
                self.assertEqual(cfg.read_text(), original)
            cfg.write_text('revision=broken\n')
            check('unknown')
            (self.root/'.upgrade-pending').mkdir()
            check('pending')
        dev.helper.assert_not_called()

    def test_shared_frame_is_bound_to_live_session_before_reporting_selection(self):
        frame = '42,3,shared,1,0\nsource=shared snapshot=0 host_uploads=0 presented=3'
        record = dict(launcher='a'*64, tag='zero-diag-installer-'+'b'*16,
                      dir='/data/local/tmp/yudi-kit-'+'c'*20)
        dev = Mock()
        with patch.object(yudi, 'report_selection') as selection, patch('sys.stdout', new_callable=io.StringIO) as out:
            dev.shell.side_effect = [frame, subprocess.CalledProcessError(1, 'stale session')]
            with self.assertRaises(subprocess.CalledProcessError):
                yudi.status(dev, record)
            selection.assert_not_called()
            self.assertNotIn('YUDI_SHARED_FRAME', out.getvalue())
            check = dev.shell.call_args.args[0]
            self.assertIn(yudi.target(record)+'/firmware', check)
            self.assertIn(record['tag']+'.insmod.starttime', check)
            self.assertIn(yudi.target(record)+'/modules/xnu.ko', check)
            dev.shell.side_effect = [frame, '']
            yudi.status(dev, record)
            selection.assert_called_once_with(dev, record)
            selection.reset_mock()
            dev.shell.side_effect = [frame, '']
            yudi.status(dev, dict(record, upgrade=True))
            selection.assert_not_called()

    def test_resume_after_lost_ack_discards_only_unconfirmed_tail(self):
        dev = Mock()
        raw = self.root/'source'
        raw.write_bytes(b'abcdefghijklmnopq')
        folder = self.root/'new'
        folder.mkdir(mode=0o700)
        remote = '/data/local/tmp/yudi-kit-'+'a'*20
        part = folder/'work.img.partial'
        path = self.root/'session'
        record = dict(dir=remote, bytes=17, stage='copy')
        def shell(command):
            subprocess.run(['sh', '-c', command.replace(remote, str(folder))], check=True)
            if part.exists() and part.stat().st_size == 16:
                raise ConnectionError('lost acknowledgement')
        dev.shell.side_effect = shell
        dev.push.side_effect = lambda file, dest: (folder/'chunk.gz').write_bytes(file.read_bytes())
        with patch.object(yudi, 'CHUNK', 8):
            with self.assertRaises(ConnectionError):
                yudi.upload_disk(dev, record, path, raw)
            self.assertEqual(json.loads(path.read_text())['confirmed'], 8)
            self.assertEqual(part.read_bytes(), b'abcdefghijklmnop')
            dev.shell.side_effect = lambda cmd: subprocess.run(['sh', '-c', cmd.replace(remote, str(folder))], check=True)
            dev.push.reset_mock()
            yudi.upload_disk(dev, json.loads(path.read_text()), path, raw)
            self.assertEqual(dev.push.call_count, 2)
            self.assertEqual(raw.read_bytes(), part.read_bytes())
            self.assertFalse((folder/'work.img').exists())
            part.write_bytes(b'short')
            with self.assertRaises(subprocess.CalledProcessError):
                yudi.upload_disk(dev, dict(record, confirmed=8), path, raw)
            self.assertEqual(part.read_bytes(), b'short')

    def test_no_android_32bit_comparison_at_large_offsets(self):
        dev = Mock()
        path = self.root/'session'
        raw = self.root/'source'
        for offset in ((2 << 30)-yudi.CHUNK, 49_928_994_816):
            offset -= offset % yudi.CHUNK
            with raw.open('wb') as f:
                f.truncate(offset + yudi.CHUNK)
            record = dict(dir='/data/local/tmp/yudi-kit-'+'a'*20,
                          bytes=offset+yudi.CHUNK, confirmed=offset, stage='copy')
            yudi.upload_disk(dev, record, path, raw)
            cmd = dev.shell.call_args.args[0]
            self.assertNotRegex(cmd, r' -(ge|gt|le|lt|eq|ne) ')
            self.assertIn(f'n+0 >= {offset} && n+0 <= {offset+yudi.CHUNK}', cmd)
            self.assertEqual(json.loads(path.read_text())['confirmed'], offset+yudi.CHUNK)

    def test_reuse_pins_live_disk_and_never_installs_guest(self):
        dev = Mock(serial='only-yudi')
        fw = self.root/'fw'
        fw.mkdir()
        for name in ('kc.bin', 'trustcache.bin', 'trustcache-manifest.json'):
            (fw/name).write_bytes(b'item')
        guest = '/data/local/tmp/yudi-example/work-disk.img'
        uuid = 'aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee'
        payload = guest + '.yudi/yudi-payload.img'
        old = yudi.ROOT + '/releases/kit-' + 'b'*16 + '/firmware'
        live = '\n'.join([guest, uuid, uuid, uuid, payload, '0', old])
        expected = '1 123 50000000000\n' + 'hash  payload\n' + (yudi.sha(fw/'kc.bin') + '  file\n')*3
        dev.shell.side_effect = [live, expected, '1 123 50000000000', '']
        (self.root/'SHA256SUMS').write_bytes(b'sums')
        state = self.root/'reuse'
        state.mkdir()
        def bind(*args, live):
            self.assertIsNone(args[0])
            self.assertEqual(live['uuids'], [uuid]*3)
            self.assertEqual(args[2:4], (guest, 123))
            args[5].mkdir()
            (args[5]/('kit-'+'c'*16+'.tar.gz')).write_bytes(b'only archive')
            return 'c'*64
        with patch.object(yudi, 'KIT', self.root), patch.object(yudi, 'pairing', return_value={'payload': 'hash'}), \
                patch.object(yudi, 'bind', side_effect=bind), patch.object(yudi, 'stage_archive') as stage, \
                patch.object(yudi, 'copy_disk', side_effect=AssertionError('attempted transfer')):
            yudi.reuse(dev, yudi.APP, state, fw, SimpleNamespace(network_dns=None))
            stage.assert_called_once()
            record = json.loads((state/'session.json').read_text())
            self.assertEqual(record['stage'], 'reused')
            self.assertEqual(yudi.work_disk(record), guest)
            with self.assertRaisesRegex(ValueError, 'Never reinstall'):
                yudi.finish(dev, state/'session.json', record, False)
            dev.helper.assert_not_called()
            dev.shell.side_effect = [live, expected.replace('hash ', 'wrong ')]
            with self.assertRaisesRegex(ValueError, 'changed'):
                yudi.running_disk(dev, fw)
            for bad in (guest.replace('yudi-example', '..'), '/data/local/tmp/xnu/mac2.img'):
                with self.assertRaises(ValueError):
                    yudi.work_disk({'reuse': bad})

    def test_cache_hint_does_not_change_disk_hash(self):
        raw = self.root/'small'
        raw.write_bytes(b'test')
        with patch.object(yudi.os, 'posix_fadvise', side_effect=OSError) as hint, \
                patch.object(yudi.os, 'fstat', return_value=SimpleNamespace(st_size=1 << 30)):
            self.assertEqual(yudi.sha(raw), hashlib.sha256(b'test').hexdigest())
            hint.assert_called_once()

    def test_copy_never_selects_an_existing_disk(self):
        dev = Mock()
        record = {'dir': '/data/local/tmp/xnu', 'stage': 'copy'}
        with self.assertRaisesRegex(ValueError, 'work directory'):
            yudi.copy_disk(dev, record, self.root/'session', None)
        dev.shell.assert_not_called()
        record.update(dir='/data/local/tmp/yudi-kit-' + 'a'*20, raw='correct')
        dev.shell.side_effect = ['', '', '', 'wrong partial']
        with self.assertRaisesRegex(ValueError, 'SHA-256'):
            yudi.copy_disk(dev, record, self.root/'session', None)
        self.assertEqual(record['stage'], 'copy')
        self.assertFalse(any('mv ' in c.args[0] for c in dev.shell.call_args_list))

    def test_install_and_do_not_replay_or_change_default(self):
        dev = Mock(serial='abc')
        state = self.root/'state'
        state.mkdir()
        raw = self.root/'mac.img'
        raw.write_bytes(b'not overwritten')
        (self.root/'SHA256SUMS').write_text('fixture')
        (self.root/'trustcache.bin').write_bytes(b'firmware')
        args = SimpleNamespace(no_start=True, network_dns=None)
        def bind(*params):
            out = params[5]
            out.mkdir()
            (out/('kit-'+'a'*16+'.tar.gz')).write_text('local archive')
            return 'a'*64
        def shell(cmd, *a):
            if cmd.startswith('df '): return '90000000'
            if cmd.startswith('sha256sum '): return 'digest copy'
            if cmd.startswith('stat -c %i'): return '99'
            if 'stat -c "%h' in cmd: return f'1 99 {raw.stat().st_size}'
            if '--check' in cmd: return 'YUDI_RELEASE_VERIFIED'
            return ''
        dev.shell.side_effect = shell
        dev.helper.side_effect = ['YUDI_KIT_STAGED ' + yudi.ROOT+'/releases/kit-'+'a'*16,
                                  'YUDI_GUEST_INSTALLED ' + 'b'*32]
        with patch.object(yudi, 'bind', side_effect=bind), patch.object(yudi, 'KIT', self.root):
            args.action = 'stage'
            yudi.install(dev, yudi.LEGACY, state, raw, 'digest', self.root, args)
            self.assertEqual(dev.helper.call_count, 1)
            self.assertEqual(json.loads((state/'session.json').read_text())['stage'], 'staged')
            args.action = 'install'
            for _ in range(2):
                yudi.install(dev, yudi.LEGACY, state, raw, 'digest', self.root, args)
            self.assertEqual(dev.push.call_count, 2)
            self.assertEqual(dev.helper.call_count, 2)
            self.assertEqual(raw.read_bytes(), b'not overwritten')
            self.assertFalse(any('active.conf' in c.args[0] for c in dev.shell.call_args_list))
            self.assertEqual(json.loads((state/'session.json').read_text())['stage'], 'installed')
            with self.assertRaisesRegex(ValueError, 'different inputs'):
                yudi.install(dev, yudi.LEGACY, state, raw, 'other', self.root, args)

    def test_external_kernel_release_excludes_unusable_boot(self):
        old = {'tag_name': kernel_release.OLD, 'assets': []}
        with self.assertRaisesRegex(ValueError, 'fki_file_sync'):
            kernel_release.choose([old], None)
        image = b'ANDROID!' + b'x'*10
        digest = hashlib.sha256(image).hexdigest()
        latest = {'tag_name': 'yudi-fki-5.10.272-pre.2', 'prerelease': True, 'assets': [
            {'name': 'SHA256SUMS'}, {'name': 'boot.img', 'size': len(image), 'digest': 'sha256:' + digest}]}
        def fetch(url, limit, output=None):
            if output is not None:
                output.write_bytes(image)
                return
            return (digest + '  boot.img\n').encode() if url.endswith('SHA256SUMS') else json.dumps([latest, old]).encode()
        with patch.object(kernel_release, 'read', side_effect=fetch):
            out = kernel_release.download(self.root)
            self.assertEqual(out.read_bytes(), image)
            out.write_bytes(b'ANDROID!' + b'y'*10)
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                kernel_release.download(self.root)

    def test_launcher_update_requires_an_intact_known_module(self):
        kit = self.root/'components'
        kit.mkdir()
        with zipfile.ZipFile(kit/'yudi-macos-magisk.zip', 'w') as z:
            for name in yudi.MODULE_FILES:
                z.write(ROOT/'magisk'/name, name)
        # SHA-256 values from the 0.2.0-alpha.1 release, in MODULE_FILES order.
        previous = [
            '0e669f052a80d28fa22dbe0d51a149c64cba6cce4ad90efa3d095d718a48a572',
            '0f8e772b6daa1e821506e0e0fa70d1c3f40445024e15bcc2b8c55f1c1e37c416',
            '51cfd5b8f3cba61478579e9c3a953ecaa281b29fd9bcf4fd2eb9c1ce10703037',
            'eadc206e956a3ab54d6d91679c871292f9e8dd2b131f18e51c86d7e0c4fa98ee',
            '0f3e362ed5c154853b9df238247d9b2006408d644f1b9218570034ffe684deb4',
            '24f4185f94e075f634c0c2ba782f0f03b9c052447e3be4c0e61b626411422409',
            '66391473ec2b482841d7404f874c3ef8c4ee60ff2e54d3a445ec0463bb298a6e',
            '6973341fc77a3b69cdff0cc816676a6d70d3c977046a6901bc880645ec9c42f5',
        ]
        def installed(rows):
            dev = Mock()
            dev.shell.side_effect = ['yes', '\n'.join(rows), 'kernelsu', '', 'installed']
            return dev
        current = [yudi.sha(ROOT/'magisk'/n) for n in yudi.MODULE_FILES]
        with patch.object(yudi, 'KIT', self.root), patch('sys.stdout', new_callable=io.StringIO):
            dev = installed(previous)
            with self.assertRaisesRegex(ValueError, 'module-update'):
                yudi.add_module(dev)
            dev.push.assert_not_called()
            dev = installed(previous)
            yudi.add_module(dev, update=True)
            dev.push.assert_called_once()
            self.assertIn('ksud module install', dev.shell.call_args.args[0])
            dev = installed(current)
            yudi.add_module(dev, update=True)
            dev.push.assert_not_called()
            for i in range(len(previous)):
                edited = previous.copy()
                edited[i] = 'f'*64
                dev = installed(edited)
                with self.assertRaisesRegex(ValueError, 'Unrecognized module'):
                    yudi.add_module(dev, update=True)
                dev.push.assert_not_called()

    def test_button_skips_direct_context_and_requires_group_readback(self):
        # Exercise the real launch gate with a harmless payload and fake cgroup files.
        r = self.root
        release = r/'releases'/'fixture'
        release.mkdir(mode=0o700, parents=True)
        launcher = release/'start.sh'
        launcher.write_text('echo launched\n')
        launcher.chmod(0o600)
        cfg = r/'active.conf'
        cfg.write_text(f'revision=fixture\nlauncher_sha256={yudi.sha(launcher)}\n')
        cfg.chmod(0o600)
        script = (ROOT/'magisk/launch.sh').read_text()
        script = script.replace('/data/adb/yudi-macos', str(r)).replace('/sys/module/xnu', str(r/'busy'))
        script = script.replace('[ "$owner" = 0 ]', f'[ "$owner" = {os.getuid()} ]')
        script = script.replace('/system/bin/sh', '/bin/sh').replace('/system/bin/setsid', '/bin/false')
        script = script.replace('/proc/$$/cgroup', str(r/'groups'))
        script = script.replace('/dev/cpuset/tasks', str(r/'cpuset')).replace('/dev/cpuctl/system/tasks', str(r/'cpu'))
        self.assertNotIn('/dev/cpu', script)
        def start(groups):
            (r/'groups').write_text(groups)
            return subprocess.run(['sh','-s','--','--start',str(r)], input=script, text=True, capture_output=True)
        result = start('3:cpu,cpuacct:/system\n2:cpuset:/\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('launched', result.stdout)
        self.assertFalse((r/'cpuset').exists())
        self.assertFalse((r/'cpu').exists())
        result = start('3:cpu,cpuacct:/top-app\n2:cpuset:/top-app/other\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('launched', result.stdout)
        self.assertIn('did not take effect', result.stderr)
        self.assertEqual((r/'cpuset').read_text(), (r/'cpu').read_text())
        self.assertTrue((r/'cpu').read_text().strip().isdigit())

    def test_magisk_switch_restore_and_reject_tamper(self):
        r = self.root/'runtime'
        r.mkdir(mode=0o700)
        script = (SCRIPTS/'select-kit.sh').read_text()
        script = script.replace('/data/adb/yudi-macos', str(r)).replace(yudi.MODULE, str(ROOT/'magisk/launch.sh'))
        script = script.replace('/sys/module/xnu', str(r/'busy')).replace('"$(id -u)" = 0', '1 = 1')
        script = script.replace('0:0:700', f'{os.getuid()}:{os.getgid()}:700')
        def launch(mode, digest, ok=True):
            p = subprocess.run(['sh','-s','--',mode,digest], input=script, text=True, capture_output=True)
            self.assertEqual(p.returncode == 0, ok, p.stderr + p.stdout)
        def release(n):
            code = f'#!/bin/sh\ntest "$1" = --check\n# {n}\n'
            digest = hashlib.sha256(code.encode()).hexdigest()
            folder = r/'releases'/('kit-' + digest[:16])
            folder.mkdir(parents=True, mode=0o700)
            start = folder/'start.sh'
            start.write_text(code)
            start.chmod(0o700)
            return digest, start
        first, old = release(1)
        second, new = release(2)
        config = r/'active.conf'
        launch('select', first)
        original = config.read_bytes()
        launch('select', second)
        self.assertIn(second, config.read_text())
        launch('restore', second)
        self.assertEqual(config.read_bytes(), original)
        new.write_text('exit 1')
        launch('select', second, ok=False)
        self.assertEqual(config.read_bytes(), original)
        launch('restore', first)
        self.assertFalse(config.exists())


if __name__ == '__main__':
    unittest.main()
