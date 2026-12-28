#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay actual power-wake values through the optional desktop notifier."""
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
OLD=runpy.run_path(str(ROOT/'tests/test_fox_storage_office.py'))
MENU=ROOT/'tools/boot-menu'
HERE=MENU/'storage/day'
OUT=ROOT/'out/rec-storage-day'
GUI=OLD['GUI']
GUI=GUI[:GUI.index('fake_ioreg()')] + r'''
fake_ioreg() {
    [ "$*" = '-r -c XnuInput -d 1 -l' ] || exit 98
    file="$HOME/$word_test"
    [ -f "$file" ] || return 1
    if [ -f "$file.b" ] && [ -f "$file.seen" ]; then cat "$file.b"
    else cat "$file"; fi
    : > "$file.seen"
}
''' + GUI[GUI.index('fake_date()'):]


def packet(t,pct,status='Discharging',age=0,offset=0):
    return (f'  | "YudiPowerUptime" = {t}\n'
            f'  | "YudiPowerHostUTC" = {1000000+t-age+offset}\n'
            f'  | "YudiPowerGuestUTC" = {1000000+t-age}\n'
            f'  | "YudiBatteryPercent" = {pct}\n'
            f'  | "YudiBatteryStatus" = "{status}"\n')


class StorageDay(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        OUT.mkdir(mode=0o700,exist_ok=True)
        tmp=tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.base=Path(tmp.name)
        for path in ('IOKit/pwr_mgt/IOPMPowerSource.h','kern/clock.h','mach/mach_time.h'):
            (cls.base/path).parent.mkdir(parents=True,exist_ok=True)
            (cls.base/path).touch()
        for name in ('battery','usb'):
            (cls.base/'supply'/name).mkdir(parents=True)
        template=(ROOT/'tests/test_fox_power_wake.cpp').read_text()
        driver=template[:template.index('int main()')]+(ROOT/'tests/fox_storage_day.cpp').read_text()
        subprocess.run(['nice','-n','15','g++','-std=c++20','-Wall','-Wextra','-Werror',
                        '-Wno-missing-field-initializers','-I',cls.base,'-I',MENU/'power-wake',
                        '-I',ROOT/'source/graphics/display-bridge','-x','c++','-','-o','supply-fixture'],
                       cwd=cls.base,env=dict(os.environ,TMPDIR=str(cls.base)),
                       input=driver,text=True,check=True)
        output=subprocess.check_output([cls.base/'supply-fixture'],cwd=cls.base,text=True,timeout=5)
        cls.frames=output.strip().split('--\n')
        cls.frames[-1]=cls.frames[-1].removesuffix('--')
        assert len(cls.frames)==5
        assert all('YudiPowerUptime' in x and 'Discharging' in x and 'YudiBatteryPercent' in x for x in cls.frames)

    def watch(self, rows, *, before=False, bash=False):
        with tempfile.TemporaryDirectory(dir=self.base) as directory:
            work=Path(directory)
            if before:
                program=OLD['AGENT']
            else:
                script=work/'Yudi-Watch.command'
                runpy.run_path(str(HERE/'stage.py'))['build'](script)
                program=script.read_text()
            for name,fake in OLD['PROGRAMS'].items():
                path=next(s+name for s in ('/usr/bin/','/usr/sbin/','/bin/') if s+name in program)
                program=program.replace(path,fake)
            self.assertNotIn('/sys/',program)
            self.assertNotIn('osascript',program)
            self.assertNotIn('/dev/disk',program.replace(r'\/dev\/disk',''))
            samples=[]
            for n,row in enumerate(rows):
                now,text=row[:2]
                blocks=row[2] if len(row)>2 else 2010000
                mode=row[3] if len(row)>3 else 'ok'
                path=work/f'row{n}'
                if isinstance(text,tuple):
                    (work/(path.name+'.b')).write_text(text[1])
                    text=text[0]
                if text:
                    path.write_text(text+'  | "Other" = "private-marker"\n')
                samples.append(f'{1000000+now},{path.name},{blocks},{mode}\n')
            (work/'samples').write_text(''.join(samples))
            args=['/bin/bash','--posix'] if bash else ['/bin/sh']
            args+=['-s','--']
            if before:
                args.append('--watch')
            hit=subprocess.run(args,input=GUI+program,text=True,timeout=6,capture_output=True,
                               env=dict(PATH='/usr/bin:/bin',HOME=directory,TEST_UID='501',TMPDIR=directory))
            self.assertEqual(hit.returncode,0,hit.stderr)
            self.assertNotIn('private-marker',hit.stdout+hit.stderr)
            return [s for s in hit.stdout.splitlines() if s.startswith('POST ')]

    def test_missing_notification_before(self):
        rows=[(100+15*k,sample) for k,sample in enumerate(self.frames)]
        self.assertEqual(self.watch(rows,before=True),[])
        print('before: original agent, raw power fields, 25/15/8/5/3 percent discharging, 0 notifications',flush=True)

    def test_power_to_desktop(self):
        rows=[(100+15*k,sample) for k,sample in enumerate(self.frames)]
        for bash in (False,True):
            with self.subTest(bash=bash):
                posts=self.watch(rows,bash=bash)
                self.assertEqual([p.split()[1] for p in posts],['1000115','1000145'])
                self.assertIn('请及时保存',posts[0])
                self.assertIn('紧急提醒',posts[1])
                self.assertTrue(all('平板电量' in x and '平板存储' not in x for x in posts))
        print('paired publisher -> watcher: 15% warning, 5% urgent, no duplicate, no false host space',flush=True)

    def test_unknown_old_and_inconsistent(self):
        now=115
        good=packet(now,4)
        for bad in (None,packet(now,0,'Unknown'),packet(now,0,'Not charging'),
                    packet(now,'n/a'),packet(now,101),packet(now,0,age=46),
                    packet(now,0,age=-1),packet(now,3,offset=11),packet(now,3,offset=-11),
                    packet(100,3),packet(70,3),good+' "YudiBatteryPercent" = 0\n',
                    (good,packet(now,4,'Charging')),(good,packet(now,3))):
            with self.subTest(invalid=bad):
                self.assertFalse(self.watch([(100,packet(100,4)),(now,bad)]))

    def test_resume_status_change_and_logout(self):
        rows=[(100,packet(100,8)),(300,packet(300,5)),(315,packet(315,4)),
              (330,packet(330,3,'Charging')),(345,packet(345,5,'Charging')),
              (360,packet(360,8)),(375,packet(375,2),10,'logout'),(390,packet(390,1))]
        posts=self.watch(rows)
        self.assertEqual([p.split()[1] for p in posts],['1000315','1000360'])
        self.assertIn('紧急提醒',posts[0])
        self.assertIn('请及时保存',posts[1])

    def test_guest_and_legacy_are_distinct(self):
        posts=self.watch([(100,packet(100,16)),(115,packet(115,12),123456)])
        self.assertEqual(len(posts),1)
        self.assertIn('macOS 用户卷',posts[0])
        self.assertIn('平板电量',posts[0])
        self.assertNotIn('平板存储',posts[0])
        def legacy(t):
            return f'  | "YudiOfficeStatus" = {t*16+13}\n'
        posts=self.watch([(100,packet(100,1)),(115,legacy(115)),(130,legacy(130))])
        self.assertEqual(len(posts),1)
        self.assertIn('1000130',posts[0])
        self.assertIn('平板存储',posts[0])
        self.assertNotIn('平板电量',posts[0])

    def test_retry_and_critical_escalation(self):
        rows=[(100,packet(100,30)),(115,packet(115,12),2010000,'fail'),
              (130,packet(130,8)),(145,packet(145,0)),(160,packet(160,0))]
        posts=self.watch(rows)
        self.assertEqual([p.split()[1] for p in posts],['1000115','1000145'])
        self.assertIn('紧急提醒',posts[1])

    def test_check_actual_kc_when_provided(self):
        # Only open an explicitly selected public build output with a paired digest.
        import hashlib
        import json
        file=os.getenv('YUDI_DAY_KC')
        parser=os.getenv('YUDI_DAY_KC_PARSER')
        if not file or not parser:
            self.skipTest('supply offline matching KC and installer fileset_kc.py')
        data=Path(file).read_bytes()
        lock=json.loads((MENU/'wifi/desktop/paired.lock.json').read_text())
        self.assertEqual(hashlib.sha256(data).hexdigest(),lock['kc_sha256'])
        kc=runpy.run_path(parser)['Kernelcache'](data)
        seg,=(seg for seg in kc.macho('org.xnulinux.driver.XnuInput')['segments'] if seg['name']=='__TEXT')
        blob=data[seg['fileoff']:seg['fileoff']+seg['filesize']]
        for field in ('YudiPowerUptime','YudiPowerHostUTC','YudiPowerGuestUTC',
                      'YudiBatteryPercent','YudiBatteryStatus'):
            self.assertTrue(field.encode()+b'\0' in blob,field)
        self.assertNotIn(b'YudiOfficeStatus\0',blob)
        for state in ('Discharging','Charging','Full','Not charging'):
            self.assertTrue(state.encode()+b'\0' in blob,state)
        for frame in self.frames:
            for line in frame.strip().splitlines():
                prop=line.split('"')[1]
                self.assertTrue(prop.encode()+b'\0' in blob)
        print('paired KC', lock['kc_sha256'], 'matches simulated XnuInput fields and battery states')


if __name__=='__main__':
    unittest.main()
