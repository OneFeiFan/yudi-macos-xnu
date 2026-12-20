"""Offline fixtures for the launcher WebUI and the xnu0 DNS policy."""
import json
from pathlib import Path
import runpy
import shutil
import shlex
import io
import os
from contextlib import redirect_stdout
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'tools/installer'))
import yudi

NET = ROOT/'tools/installer/network/runtime.sh'
stage_network = runpy.run_path(str(ROOT/'tools/prepare-kit.py'))['stage_network']


class Services(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)

    def write(self, name, content):
        path = self.d/name.lstrip('/')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content + '\n')

    def test_auto_dns_changes_on_restart(self):
        for active, expected in (('202','192.168.0.7'), ('103','10.0.1.8'), ('299',None)):
            listing = (f'Active default network: {active}\n'
                       'network{103} DnsAddresses: [ /::ffff:192.0.2.2, /127.0.0.2, /10.0.1.8 ]\n'
                       'network{202} DnsAddresses: [ /169.254.2.3,/192.168.77.1, /224.1.1.1, /192.168.0.7 ]\n'
                       'network{299} DnsAddresses: [ /fe80::1 ]')
            dev = Mock()
            dev.shell.return_value = listing
            result = subprocess.run(['sh',NET,'--pick-dns'],text=True,input=listing,capture_output=True)
            if expected:
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.strip(), expected)
                self.assertEqual(yudi.android_dns(dev), expected)
            else:
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, '')
                with self.assertRaises(ValueError):
                    yudi.android_dns(dev)

    def test_stage_network_policies(self):
        self.write('kit/network/runtime.sh',NET.read_text())
        self.write('kit/network/ld-linux-aarch64.so.1','')
        self.write('kit/network/xnu-net','')
        for mode in (None, 'auto', '192.168.5.2'):
            dest = self.d/str(mode)
            stage_network(self.d/'kit',dest,mode)
            if mode:
                self.assertEqual((dest/'network/dns').read_text(), mode+'\n')
            else:
                self.assertFalse((dest/'network').exists())
        self.write('kit/network/runtime.sh','old network package')
        for mode in ('auto','127.0.0.1','192.168.77.2'):
            with self.assertRaises(ValueError):
                stage_network(self.d/'kit',self.d/'broken',mode)

    def status(self):
        script = (ROOT/'magisk/version.sh').read_text()
        # Keep all fixture paths in the disposable tree. The shipped script
        # has no alternate root parameter and never reads an arbitrary file.
        for prefix in ('/sys/module/','/sys/class/','/proc/','/data/'):
            script = script.replace(prefix,str(self.d)+prefix)
        result = subprocess.run(['sh','-s','--','--status'],input=script,text=True,
                                check=True,capture_output=True,timeout=3)
        self.assertNotIn(str(self.d),result.stdout)
        return dict(line.split('=',1) for line in result.stdout.splitlines())

    def test_idle_shared_stale_and_missing_frames(self):
        self.write('sys/class/power_supply/battery/capacity','71')
        self.write('sys/class/power_supply/battery/status','Charging')
        self.write('proc/meminfo','MemAvailable:   2097152 kB')
        self.assertEqual(self.status(),dict(charge='71',battery='charging',free_kib='2097152',display='off'))
        d = str(self.d)
        kit = '/data/adb/yudi-macos/releases/kit-'+'a'*16
        disk = '/data/local/tmp/test/work.img'
        b = disk+'.yudi/visible-ab/zero-diag-test'
        self.write('/sys/module/firmware_class/parameters/path', d+kit+'/firmware')
        self.write('/sys/module/xnu/parameters/disk', d+disk)
        self.write(kit+'/WORK-DISK',d+disk)
        self.write('sys/class/net/xnu0/flags','0x1003')
        self.write('sys/class/net/xnu0/statistics/rx_bytes','123')
        self.write('sys/class/net/xnu0/statistics/tx_bytes','234')
        self.write('proc/sys/kernel/random/boot_id','this-boot')
        self.write('proc/501/stat','501 (loader path) S '+'0 '*18+'67777 0')
        self.write('proc/501/cmdline','loader\0'+d+kit+'/bin/display-bridge\0')
        self.write(b+'.boot-id','this-boot')
        self.write(b+'.bridge.pid','501')
        self.write(b+'.bridge.starttime','67777')
        self.write(b+'.frames.csv','boottime_ns,serial,source,blit,upload_total')
        self.assertEqual(self.status()['display'],'waiting')
        self.write(b+'.frames.csv','345,31,shared,1,0')
        self.assertEqual(self.status(),dict(display='single',serial='31',net='up',rx='123',tx='234',
                                            charge='71',battery='charging',free_kib='2097152'))
        self.write(b+'.frames.csv','345,31,shared,1,1')
        self.assertEqual(self.status()['display'],'unknown')
        self.write(b+'.frames.csv','345,31,shared,1,0')
        self.write(b+'.boot-id','old-boot')
        self.assertEqual(self.status()['display'],'loaded')
        self.write(b+'.boot-id','this-boot')
        self.write(b+'.bridge.starttime','23456')
        self.assertEqual(self.status()['display'],'loaded')

    def test_webui_no_network_and_timeout(self):
        node = shutil.which('node') or shutil.which('node.exe')
        if not node:
            self.skipTest('Needs Node.js')
        js = (ROOT/'magisk/webroot/app.js').read_text()
        fixture = r'''
const assert = require('node:assert/strict');
const elements = Object.create(null);
const document = {getElementById: id => elements[id] ||= {hidden:true}};
const timers = [];
const setTimeout = fn => timers.push(fn);
const clearTimeout = () => {};
const calls=[];
const window = {ksu:{exec: (cmd, opt, cb) => calls.push([cmd, cb])}};
const fetch = () => assert.fail('Module status must remain local');
eval(SRC);
assert.equal(calls.length, 2);
assert.ok(calls[1][0].endsWith('version.sh --status'));
window[calls[1][1]](0,'charge=71\nbattery=charging\nfree_kib=2097152\ndisplay=single\nserial=31\nnet=up\nrx=1048576\ntx=0\n');
assert.match(elements.display.textContent,/31/);
assert.match(elements.charge.textContent,/71%/);
assert.match(elements.traffic.textContent,/1.0 MiB/);
assert.match(elements.ram.textContent,/2.00 GiB/);
elements.inspect.onclick();
elements.inspect.onclick();
assert.equal(calls.length, 3);
timers.at(-1)();
assert.equal(elements.inspect.disabled,false);
assert.equal(elements.charge.textContent,'—');
assert.equal(elements.display.textContent,'未确认');
'''
        subprocess.run([node,'-'],input=fixture.replace('SRC',json.dumps(js)),text=True,check=True,timeout=12)


class TimeZone(unittest.TestCase):
    """Run the exact guest program with a fake systemsetup. No root or tablet."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d = Path(tmp.name)
        self.zone = 'Asia/Shanghai'
        self.boot = 'new-boot'
        self.user = '501'
        self.behavior = 'normal'
        self.record = dict(stage='started',tag='zero-diag-installer-'+'c'*16,
                           launcher='a'*64,dir='/data/local/tmp/yudi-kit-'+'e'*20)
        self.record['observed_tag'] = self.record['tag']
        self.dev = Mock()
        self.dev.shell.side_effect = self.command
        self.ctl = self.d/'systemsetup'
        self.ctl.write_text("""#!/bin/sh
case "$1" in
    -gettimezone) printf 'Time Zone: %s\\n' "$(cat zone)" ;;
    -listtimezones) printf 'Time Zones:\\nAmerica/Vancouver\\nAsia/Shanghai\\nEtc/GMT+8\\n' ;;
    -settimezone)
        printf '%s\\n' "$2" >> changes
        if test "$behavior" = normal; then echo "$2" > zone; fi ;;
    *) exit 2 ;;
esac
""")
        self.ctl.chmod(0o700)
        (self.d/'zone').write_text('America/Vancouver\n')

    def command(self, cmd, root=False, data=None):
        if cmd == 'getprop persist.sys.timezone':
            return self.zone
        self.assertTrue(root)
        self.assertEqual(data,yudi._TZ_HOST.encode())
        args=shlex.split(cmd)
        self.assertEqual(args[:6],['sh','-s','--',yudi.work_disk(self.record),
                                   yudi.target(self.record),self.record['tag']])
        # Exercise the host/guest transport together, including the command
        # boundaries, live-session checks and rejection of unrelated receipts.
        disk = str(self.d/'work.img')
        state = self.d/'work.img.yudi'
        state.mkdir(exist_ok=True)
        (state/'console').write_text('')
        (state/'visible-ab').mkdir(exist_ok=True)
        def write(name, value):
            p=self.d/name
            p.parent.mkdir(exist_ok=True,parents=True)
            p.write_text(value+'\n')
        write('sys/module/xnu/parameters/disk',disk)
        write('sys/module/xnu/parameters/console_in',str(state/'console'))
        write('sys/module/firmware_class/parameters/path',args[4]+'/firmware')
        write('proc/sys/kernel/random/boot_id','new-boot')
        write('proc/555/stat','555 (insmod) S '+'0 '*18+'9011')
        write('proc/555/cmdline','insmod\0'+args[4]+'/modules/xnu.ko\0')
        base='work.img.yudi/visible-ab/'+self.record['tag']
        write(base+'.boot-id',self.boot)
        write(base+'.insmod.pid','555')
        write(base+'.insmod.starttime','9011')
        script = data.decode().replace('/usr/sbin/systemsetup',shlex.quote(str(self.ctl)))
        script = script.replace('/usr/bin/id -u','echo 0').replace('/usr/bin/stat -f %u /dev/console',
                                                                    'echo '+self.user)
        script = script.replace('/usr/bin/pgrep -u "$owner" -x Finder','true')
        for prefix in ('/sys/module/','/proc/','/data/local/tmp/'):
            script=script.replace(prefix,str(self.d)+prefix)
        script = """
getprop() { echo "$property"; }
dmesg() {
    echo 'darwin console: YUDI_TZ_old current Asia/Shanghai'
    sh "$console" | sed 's/^/darwin console: /'
}
""" + script
        env = dict(os.environ, property=self.zone, behavior=self.behavior)
        out = subprocess.run(['sh','-s','--',disk,*args[4:]],input=script,text=True,env=env,cwd=self.d,
                             capture_output=True,check=True,timeout=5)
        return out.stdout.strip()

    def test_reboot_does_not_touch_a_new_console(self):
        self.boot='old-boot'
        with self.assertRaises(subprocess.CalledProcessError):
            yudi.sync_timezone(self.dev,self.record)
        self.assertEqual((self.d/'work.img.yudi/console').read_text(),'')
        self.assertFalse((self.d/'changes').exists())

    def test_cli_sync_and_repeated_command(self):
        (self.d/'session.json').write_text(json.dumps(dict(self.record,kit='verified',app='client',serial='tablet')))
        self.dev.serial='tablet'
        with patch.object(yudi,'Device',return_value=self.dev), patch.object(yudi,'run'), \
                patch.object(yudi,'sha',return_value='verified'), patch.object(yudi,'check_release') as check, \
                patch.object(yudi.os,'umask'), patch('sys.argv',['yudi.py','sync-timezone','--state',str(self.d)]), \
                redirect_stdout(io.StringIO()) as output:
            yudi.main()
            check.assert_called_once()
            yudi.sync_timezone(self.dev,self.record)
        self.assertIn('Previous macOS time zone: America/Vancouver',output.getvalue())
        self.assertIn('YUDI_TIMEZONE readback Asia/Shanghai',output.getvalue())
        self.assertIn('YUDI_TIMEZONE current Asia/Shanghai',output.getvalue())
        self.assertEqual((self.d/'changes').read_text(),'Asia/Shanghai\n')

    def test_no_login_or_systemsetup(self):
        self.user='0'
        with self.assertRaisesRegex(ValueError,'no-desktop'):
            yudi.sync_timezone(self.dev,self.record)
        self.user='501'
        self.ctl.unlink()
        with self.assertRaisesRegex(ValueError,'unavailable'):
            yudi.sync_timezone(self.dev,self.record)
        self.assertFalse((self.d/'changes').exists())

    def test_unsupported_zone_stale_state_and_invalid_input(self):
        with self.assertRaisesRegex(ValueError,'installation state'):
            yudi.sync_timezone(self.dev,dict(self.record,observed_tag='stale'))
        self.dev.shell.assert_not_called()
        self.zone='Mars/Olympus'
        with self.assertRaisesRegex(ValueError,'unsupported'):
            yudi.sync_timezone(self.dev,self.record)
        for zone in ('','Asia/../UTC','Asia/Shanghai\nAsia/Taipei','Etc/GMT+8;','-wrong'):
            self.zone=zone
            with self.assertRaisesRegex(ValueError,'No usable'):
                yudi.sync_timezone(self.dev,self.record)
        self.assertFalse((self.d/'changes').exists())

    def test_failed_readback_is_not_success(self):
        self.behavior='ignore-write'
        with redirect_stdout(io.StringIO()) as output, self.assertRaisesRegex(ValueError,'not confirmed'):
            yudi.sync_timezone(self.dev,self.record)
        self.assertNotIn('YUDI_TIMEZONE',output.getvalue())
        self.assertEqual((self.d/'changes').read_text(),'Asia/Shanghai\n')


if __name__ == '__main__':
    unittest.main()
