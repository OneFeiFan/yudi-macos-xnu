"""No real disk, firmware, ADB, signing credentials, network, or root."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT/'tools/installer'
sys.path.insert(0, str(SCRIPTS))
import updates
import runtime_update as u
import yudi


class Updates(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.record=dict(launcher='a'*64,previous_sha='b'*64,
                         previous=yudi.ROOT+'/releases/kit-'+'b'*16,
                         reuse='/data/local/tmp/yudi-example/work.img',
                         dir='/data/local/tmp/yudi-kit-'+'a'*20,upgrade=True,
                         stage='upgrade-ready',replace_guest=False)
        self.args=SimpleNamespace(action='apply',shutdown_guest=False,no_start=True,confirmed_desktop=False)

    def kit(self):
        folder=self.root/'kit'
        folder.mkdir()
        (folder/'components').mkdir()
        (folder/'components/yudi-macos-magisk.zip').write_bytes(b'example')
        (folder/'REVISIONS.json').write_text(json.dumps(dict(installer='a'*40)))
        (folder/'host').mkdir()
        (folder/'host/app').write_bytes(b'example-host')
        (folder/'SHA256SUMS').write_text(''.join(f'{updates.sha(p)}  ./{p.relative_to(folder)}\n'
            for p in folder.rglob('*') if p.is_file()))
        updates.pack(folder,self.root/'dist')
        return folder,json.loads(next((self.root/'dist').glob('*.json')).read_text())

    def test_only_changed_group_is_fetched(self):
        folder,meta=self.kit()
        (folder/'host/app').write_bytes(b'old')
        download=Mock(side_effect=lambda n,t:self.root/'dist'/n)
        updates.rebuild(meta,folder,self.root/'new',download)
        download.assert_called_once()
        self.assertEqual(download.call_args.args[0],'yudi-host.zip')
        self.assertEqual((folder/'host/app').read_bytes(),b'old')
        self.assertEqual((self.root/'new/host/app').read_bytes(),b'example-host')

    def test_tamper_and_untrusted_path_publish_nothing(self):
        folder,meta=self.kit()
        (folder/'host/app').unlink()
        target=self.root/'new'
        download=lambda n,t:self.root/'dist'/n
        meta['parts']['host']='0'*64
        with self.assertRaisesRegex(ValueError,'checksum'):
            updates.rebuild(meta,folder,target,download)
        meta['files']['../outside']='f'*64
        with self.assertRaisesRegex(ValueError,'Unsafe'):
            updates.rebuild(meta,folder,target,download)
        self.assertFalse(target.exists())

    def test_android_delta_reuses_only_exact_hashes(self):
        data={'boot-probe.sh':b'changed','lib/a':b'first','lib/b':b'other'}
        same=hashlib.sha256(b'first').hexdigest()
        data['sha256.installed']=''.join(hashlib.sha256(v).hexdigest()+'  '+k+'\n'
                                           for k,v in data.items()).encode()
        full=self.root/'full.tgz'
        with tarfile.open(full,'w:gz') as t:
            for name,v in data.items():
                m=tarfile.TarInfo('./'+name)
                m.size=len(v)
                t.addfile(m,io.BytesIO(v))
        out=self.root/'out.tgz'
        self.assertEqual(u.delta(full,out,{'lib/a':same,'lib/b':same}),1)
        with tarfile.open(out) as t:
            self.assertEqual(t.extractfile('COPY-FROM').read(),b'lib/a\n')
            self.assertNotIn('./lib/a',t.getnames())
            self.assertIn('./lib/b',t.getnames())

    def test_release_fetch_binds_published_metadata_and_github_digest(self):
        prior,meta=self.kit()
        (prior/'host/app').write_bytes(b'old')
        store=self.root/'dist'
        tag='runtime-v1.4.0-beta.1'
        base=f'https://github.com/{updates.REPO}/releases/download/{tag}/'
        assets=[dict(name=f.name,size=f.stat().st_size,state='uploaded',browser_download_url=base+f.name,
                     digest='sha256:'+updates.sha(f)) for f in store.iterdir()]
        def read(url,limit,out=None):
            if out is None:
                self.assertEqual(url,f'https://api.github.com/repos/{updates.REPO}/releases/tags/{tag}')
                return dict(tag_name=tag,draft=False,assets=assets)
            self.assertTrue(url.startswith(base))
            shutil.copyfile(store/url.split('/')[-1],out)
        with patch.object(updates,'read',side_effect=read):
            updates.fetch(tag,self.root/'ok',prior)
            next(a for a in assets if a['name']=='yudi-host.zip')['digest']='sha256:'+'0'*64
            with self.assertRaisesRegex(ValueError,'GitHub digest'):
                updates.fetch(tag,self.root/'bad',prior)
        self.assertFalse((self.root/'bad').exists())

    def test_staging_resume_requires_same_device_and_can_only_stage(self):
        state=self.root
        d=Mock(serial='real')
        fw=Mock()
        rec=dict(self.record,serial='real',stage='bound',app='anland',kit='current')
        live={'previous':rec['previous'],'reuse':rec['reuse']}
        path=state/'session.json'
        path.write_text(json.dumps(rec))
        args=SimpleNamespace(network_dns=None)
        with patch.object(u,'running_disk',return_value=live), patch.object(u,'sha',return_value='current'), \
                patch.object(u,'stage_archive') as stage, patch.object(u,'check_release'):
            with self.assertRaisesRegex(ValueError,'resume'):
                u.prepare(Mock(serial='different'),'anland',state,fw,args)
            stage.assert_not_called()
            u.prepare(d,'anland',state,fw,args)
            stage.assert_called_once()
            self.assertEqual(json.loads(path.read_text())['stage'],'upgrade-ready')
            d.helper.assert_not_called()

    def test_app_update_leaves_legacy_or_unknown_signing_identity_alone(self):
        d=Mock()
        d.preflight.return_value=yudi.LEGACY
        with self.assertRaisesRegex(ValueError,'different Anland'):
            yudi.update_app(d,self.root)
        d.preflight.return_value=yudi.APP
        d.shell.return_value='package:/data/app/test/base.apk'
        with patch.object(yudi,'sign') as sign:
            with self.assertRaisesRegex(ValueError,'original'):
                yudi.update_app(d,self.root)
            sign.assert_not_called()

    def test_live_desktop_needs_explicit_shutdown(self):
        d=Mock()
        d.shell.return_value='live'
        with self.assertRaisesRegex(ValueError,'Save work'):
            u.stop(d,self.record,False)
        d.helper.assert_not_called()

    def test_guest_write_is_conditional_and_rollback_uses_previous(self):
        for change in [False,True]:
            d=Mock()
            rec=dict(self.record,replace_guest=change)
            with patch.object(u,'check_release'), patch.object(u,'slot') as slot, patch.object(u,'stop'), \
                    patch.object(u,'install') as install:
                u.run(d,self.root/'state',rec,self.args)
                self.assertEqual(rec['stage'],'trial')
                self.assertEqual(install.call_count,int(change))
                if change:
                    self.assertEqual(install.call_args.args[1]['launcher'],'a'*64)
                u.rollback(d,self.root/'state',rec,self.args)
                self.assertEqual(rec['stage'],'restored')
                self.assertEqual(install.call_count,2*int(change))
                if change:
                    self.assertEqual(install.call_args.args[1]['launcher'],'b'*64)
                self.assertEqual([c.args[2] for c in slot.call_args_list],['hold','reverse','undo'])

    def test_uncertain_install_does_not_replay_or_select(self):
        d=Mock()
        rec=dict(self.record,replace_guest=True)
        with patch.object(u,'check_release'),patch.object(u,'stop'),patch.object(u,'slot'), \
                patch.object(u,'install',side_effect=ValueError('lost receipt')) as operation:
            with self.assertRaisesRegex(ValueError,'lost receipt'):
                u.run(d,self.root/'state',rec,self.args)
            with self.assertRaisesRegex(ValueError,'staged upgrade'):
                u.run(d,self.root/'state',rec,self.args)
            operation.assert_called_once()
            self.assertEqual(rec['stage'],'updating-guest')

    def test_commit_needs_interactive_confirmation(self):
        self.args.action='confirm'
        record=dict(self.record,stage='started',tag='trial',observed_tag='trial')
        with patch.object(u,'check_release'),patch.object(u,'slot') as slot,patch.object(u,'status'):
            with self.assertRaisesRegex(ValueError,'Confirm'):
                u.run(Mock(),self.root/'state',record,self.args)
            slot.assert_not_called()
            self.args.confirmed_desktop=True
            u.run(Mock(),self.root/'state',record,self.args)
            self.assertEqual(record['stage'],'committed')

    def test_hold_commit_and_reverse_preserve_distinct_default(self):
        root=self.root/'runtime'
        root.mkdir(mode=0o700)
        sysroot=self.root/'sys'
        script=(SCRIPTS/'update-slot.sh').read_text().replace(yudi.ROOT,str(root))
        script=script.replace('/sys/module',str(sysroot)).replace('"$(id -u)" = 0','1 = 1')
        script=script.replace('0:0:700',f'{os.getuid()}:{os.getgid()}:700').replace(
            '0:0:600',f'{os.getuid()}:{os.getgid()}:600')
        def release(value):
            src=f'#!/bin/sh\n[ "$1" = --check ]\n# {value}\n'.encode()
            h=hashlib.sha256(src).hexdigest()
            r=root/'releases'/('kit-'+h[:16])
            r.mkdir(parents=True,mode=0o700)
            (r/'WORK-DISK').write_text('disk')
            (r/'start.sh').write_bytes(src)
            return h,r
        previous,_=release('old')
        current,dest=release('new')
        def call(mode,id='a'*20,ok=True):
            p=subprocess.run(['sh','-s','--',mode,current,previous,id],input=script,
                             text=True,capture_output=True)
            self.assertEqual(p.returncode==0,ok,p.stdout+p.stderr)
        active=root/'active.conf'
        active.write_text('other valid selection\n')
        active.chmod(0o600)
        call('hold')
        self.assertFalse(active.exists())
        call('hold','c'*20,False)
        call('commit',ok=False)
        for field,value in [('xnu/parameters/disk','disk'),('firmware_class/parameters/path',str(dest/'firmware'))]:
            f=sysroot/field
            f.parent.mkdir(parents=True)
            f.write_text(value)
        call('commit')
        self.assertIn(current,active.read_text())
        call('reverse',ok=False)
        shutil.rmtree(sysroot)
        call('reverse')
        call('undo')
        self.assertEqual(active.read_text(),'other valid selection\n')


if __name__=='__main__':
    unittest.main()
