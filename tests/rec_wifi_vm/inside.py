# SPDX-License-Identifier: MIT
"""Runs inside the VM. hostapd on one virtual radio, the REC side on the other.

inside.py BUILD [test names]. BUILD is prepared by test_rec_wifi_native.py.
"""
import hashlib
import os
from pathlib import Path
import shutil
import subprocess as sp
import sys
import time
import unittest
import warnings

warnings.simplefilter('ignore')
BUILD = Path(sys.argv[1])
W = Path('/tmp/yudi-wifi')
RSN = 'wpa=2\nrsn_pairwise=CCMP\n'
APS = {  # name, key, hostapd settings
    'open': ('咖啡馆 Free', '', ''),
    'psk': ('家里 "5G"', 'p#ss "wo\\rd$1', RSN+'wpa_key_mgmt=WPA-PSK\n'),
    'sae': ('Six', 'password3', RSN+'wpa_key_mgmt=SAE\nieee80211w=2\nsae_require_mfp=1\n'),
    'mix': ('Mixed', 'password23', RSN+'wpa_key_mgmt=WPA-PSK SAE\nieee80211w=1\n'),
    'eap': ('Office', '', RSN+'wpa_key_mgmt=WPA-EAP\nieee8021x=1\nown_ip_addr=10.9.0.1\nauth_server_addr=10.9.0.1\n'
            'auth_server_port=1812\nauth_server_shared_secret=x\n'),
}
LOADER = '''#!/bin/sh
d=$2; shift 2; prog=$1; shift
case "$prog" in
    */wpa_cli) exec $d/real_cli "$@" ;;
    */xnu-net) exec BUILD/xnu-net "$@" ;;
    */wpa_supplicant)
        for a do shift; [ "$a" = -B ] || set -- "$@" "$a"; done
        $d/real_wpa "$@" -dd -t >/tmp/wpa.debug 2>&1 </dev/null &
        sleep 3; exit 0 ;;
esac
exit 9
'''


def sh(command, ok=True):
    r = sp.run(['sh', '-c', command], capture_output=True, text=True)
    if ok and r.returncode:
        raise RuntimeError((command, r.stdout, r.stderr))
    return r.stdout


def namespace(command):
    p = sp.Popen(['unshare', '-n', 'sh', '-c', 'echo; read go; '+command], stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
    p.stdout.readline()
    return p


def script(path, text):
    Path(path).write_text(text)
    os.chmod(path, 0o755)


def world():
    # Android's /etc link, properties and shell.
    sh('mkdir -p /system/bin /system/etc /tmp/ap /tmp/www; cp -a /etc/. /system/etc/; mv /etc /etc.old 2>/dev/null || rm -rf /etc; '
       'ln -s /system/etc /etc; ln -s "$(command -v mksh)" /system/bin/sh; ip link set lo up')
    script('/system/bin/getprop', '#!/bin/sh\ncase "$1" in ro.product.device) echo yudi ;; init.svc.recovery) echo running ;; esac\n')
    os.environ['PATH'] = '/system/bin:'+os.environ['PATH']
    conf = []
    for i, (kind, (ssid, key, extra)) in enumerate(APS.items()):
        conf.append('interface=wlan1\ndriver=nl80211\nhw_mode=g\nchannel=6\nctrl_interface=/tmp/ap/ctl\n' if not i else f'bss=v{i}\n')
        conf.append(f'bssid=02:00:00:00:01:0{i}\nbridge=br0\nssid2=P"'+''.join(f'\\x{b:02x}' for b in ssid.encode())+'"\n'+extra)
        if key and kind != 'sae':
            conf.append(f'wpa_passphrase={key}\n')
        if kind in ('sae', 'mix'):
            conf.append(f'sae_password={key}\n')
    Path('/tmp/ap/hostapd').write_text(''.join(conf))
    Path('/tmp/ap/dhcp').write_text(
        'start 10.9.0.20\nend 10.9.0.90\ninterface br0\nlease_file /tmp/ap/leases\npidfile /tmp/ap/pid\nmin_lease 10\n'
        'option lease 20\noption subnet 255.255.255.0\noption router 10.9.0.1\noption dns 10.9.0.1\n')
    Path('/tmp/ap/leases').touch()
    Path('/tmp/www/hello').write_text('from the internet')
    ap = namespace('ip link set lo up; ip link add br0 type bridge; ip addr add 10.9.0.1/24 dev br0; ip link set br0 up; '
                   'busybox httpd -p 10.9.0.1:8000 -h /tmp/www; busybox udhcpd /tmp/ap/dhcp; exec hostapd /tmp/ap/hostapd >/tmp/ap/log 2>&1')
    sh(f'iw phy phy1 set netns {ap.pid}')
    ap.stdin.write(b'go\n')
    ap.stdin.flush()
    # macOS as the network sees it: DHCP on en0, then ordinary TCP.
    script('/tmp/dhcp-en0', '#!/bin/sh\n[ "$1" = bound ] || exit 0\nip addr flush dev en0\nip addr add $ip/24 dev en0\n'
           'ip route replace default via $router dev en0\n')
    mac = namespace('ip link set lo up; ethtool -K en0 tx off gso off tso off >/dev/null; ip link set en0 up; '
                    'exec busybox udhcpc -f -i en0 -t 60 -T 1 -A 1 -s /tmp/dhcp-en0')
    sh(f'ip link add xnu0 type veth peer name en0; ip link set en0 netns {mac.pid}; '
       f'ethtool -K xnu0 tx off gso off tso off gro off; busybox insmod {BUILD}/xnu.ko rec_wifi=1; ip link set wlan0 up')
    return ap, mac


class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ap, cls.mac = world()
        run = W/'run'
        W.mkdir(mode=0o700)
        shutil.copytree(BUILD/'run', run)
        os.chmod(run, 0o700)
        shutil.copy(shutil.which('busybox'), run/'busybox')
        (run/'ld-linux-aarch64.so.1').write_text(LOADER.replace('BUILD', str(BUILD)))
        for f in run.iterdir():
            os.chmod(f, 0o700)
        os.environ['YUDI_REC_SCAN'] = '1'
        assert 'YUDI_WIFI_CONTROL_READY' in sh(f'/system/bin/sh {run}/link.sh ready')
        cls.net = sp.Popen(['/system/bin/sh', str(run/'guest.sh'), 'standby'], stdout=open('/tmp/net.log', 'w'), stderr=sp.STDOUT)
        time.sleep(1.5)
        cls.mac.stdin.write(b'go\n')
        cls.mac.stdin.flush()
        cls.guest = sp.Popen([BUILD/'guestctl'], stdin=sp.PIPE, stdout=sp.PIPE, text=True)
        cls.until(lambda: cls.say('radio') == 'radio 1 flags=1', 20, 'radio')

    @classmethod
    def until(cls, check, seconds, what):
        end = time.time()+seconds
        while time.time() < end:
            if check():
                return
            time.sleep(.2)
        raise AssertionError(what+'\n'+cls.logs())

    @classmethod
    def logs(cls):
        return (sh("tail -c 600 /tmp/yudi-wifi/dhcp.log; tail -8 /tmp/ap/log", False) +
                sh("grep -a 'yudi:' /tmp/wpa.debug; grep -avE '^[0-9]{10}[.]|^ |^$' /tmp/wpa.debug | tail -12", False))

    @classmethod
    def say(cls, *words):
        cls.guest.stdin.write('\t'.join(words)+'\n')
        cls.guest.stdin.flush()
        return cls.guest.stdout.readline().rstrip('\n')

    def tearDown(self):
        # One failure must not decide the next case.
        if 'flags=1' not in self.say('radio'):
            self.say('leave')
            time.sleep(3)

    def web(self):
        return sp.run(['nsenter', '-n', '-t', str(self.mac.pid), 'curl', '-s', '-m', '6', 'http://10.9.0.1:8000/hello'],
                      capture_output=True, text=True).stdout

    def scan(self, name):
        for _ in range(4):
            rows = self.say('scan').split('\t')[1:]
            if name in rows:
                return
            time.sleep(1)
        self.fail(f'{name} not in {rows}')

    def click(self, kind, upper, cipher, key):
        """One click: a fresh scan, then the request WCL builds for it."""
        self.scan(APS[kind][0])
        result = self.say('join', APS[kind][0], upper, str(cipher), key or '-')
        print(f'  {kind} cipher={cipher} {result}', flush=True)
        return result

    def online(self, *click):
        result = self.click(*click)
        self.assertIn('status=1 flags=7', result, self.logs())
        self.until(lambda: self.web() == 'from the internet', 12, 'no internet for macOS')
        # WCLJoinManager gives up after 17 s. This is an emulated CPU.
        self.assertLess(float(result.split('seconds=')[1]), 16)

    def leave(self):
        self.assertEqual(self.say('leave'), 'leave status=1')
        self.until(lambda: not sh('ip -o -4 addr show dev wlan0') and self.say('radio') == 'radio 1 flags=1', 8, 'not released')
        cli = 'cd /tmp/yudi-wifi; run/real_cli -p ctrl -i wlan0 '
        self.assertEqual(len(sh(cli+'list_networks').splitlines()), 1, 'profile left behind')

    def test_1_open(self):
        self.online('open', '0', 0, '')
        self.leave()

    def test_2_wpa2_passphrase(self):
        self.online('psk', '0x8', 10, APS['psk'][1])
        self.leave()

    def test_3_wpa2_pmk(self):
        ssid, key, _ = APS['psk']
        self.online('psk', '0x8', 6, hashlib.pbkdf2_hmac('sha1', key.encode(), ssid.encode(), 4096, 32).hex())
        self.leave()

    def test_4_wpa3(self):
        self.online('sae', '0x1000', 10, APS['sae'][1])
        self.leave()

    def test_5_mixed(self):
        self.online('mix', '0x1008', 10, APS['mix'][1])
        self.leave()

    def test_6_wrong_key_then_right(self):
        for kind, upper in (('psk', '0x8'), ('sae', '0x1000')):
            result = self.click(kind, upper, 10, 'wrong password')
            self.assertIn('status=4', result)
            self.assertLess(float(result.split('seconds=')[1]), 12, 'waited for the deadline')
        self.online('psk', '0x8', 10, APS['psk'][1])
        self.leave()

    def test_7_never_weaker_than_asked(self):
        self.scan(APS['eap'][0])
        self.assertEqual(self.say('join', APS['eap'][0], '0x4', '0', '-'), 'join parse=-2')
        self.assertIn('refused', self.say('join', APS['psk'][0], '0', '0', '-'))
        self.assertIn('refused', self.say('join', APS['open'][0], '0x8', '10', 'password'))
        self.assertIn('status=4', self.click('eap', '0x8', 10, 'password'))

    def test_8_switch(self):
        self.online('open', '0', 0, '')
        self.leave()
        self.online('sae', '0x1000', 10, APS['sae'][1])
        self.leave()

    def test_8b_survey_while_online(self):
        """Location Services: every network around, without losing the link."""
        self.online('sae', '0x1000', 10, APS['sae'][1])
        for _ in range(3):
            rows = [r.split() for r in self.say('survey').split('\t')[1:]]
            self.assertEqual({r[0] for r in rows}, {f'02:00:00:00:01:0{i}' for i in range(len(APS))}, rows)
            self.assertEqual({r[1] for r in rows}, {'6'})
            self.assertTrue(all(-95 < int(r[2]) < 0 for r in rows), rows)
            self.assertEqual(self.say('radio'), 'radio 1 flags=7')
            self.assertEqual(self.web(), 'from the internet')
        self.leave()

    def test_9_no_secrets(self):
        for name in ('wpa.log', 'dhcp.log', 'wpa.conf'):
            for key in ('p#ss', 'password'):
                self.assertNotIn(key, (W/name).read_text())
        # Even the most verbose supplicant log masks keys.
        self.assertNotIn('p#ss', Path('/tmp/wpa.debug').read_text(errors='replace'))
        self.assertIsNone(self.guest.poll())


if __name__ == '__main__':
    unittest.main(argv=['x', '-v', *(f'Native.{n}' for a in sys.argv[2:] for n in a.split(',') if n)])
