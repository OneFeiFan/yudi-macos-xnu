#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use synthetic IORegistry snapshots, calendar values and operator input only."""
import datetime as dt
import json
from pathlib import Path
import subprocess
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT/'tools/boot-menu/clock-resume/Check-Time.command'
BASE = 1798459200  # 2026-12-28 12:00 UTC
REF = '2026-12-28 20:00 +0800'
RUN = r'''
use strict;
use warnings;
use JSON::PP;
my $source=shift;
do $source or die "load checker";
my $mock=decode_json(scalar <STDIN>);
binmode STDOUT, ':encoding(UTF-8)';
no warnings qw(once redefine);
local *YudiClock::stamp=sub {
    die 'unexpected date' unless @{$mock->{date}};
    return YudiClock::parse_date(shift @{$mock->{date}});
};
local *YudiClock::power=sub {
    die 'unexpected read' unless @{$mock->{registry}};
    return YudiClock::decode(shift @{$mock->{registry}});
};
local *YudiClock::wait_tick=sub {};
my $status=YudiClock::run($mock->{mode});
die 'unconsumed fixture' if @{$mock->{date}} || @{$mock->{registry}};
exit $status;
'''


def stamp(utc, zone='+0800'):
    n = int(zone[1:3])*60+int(zone[3:])
    offset = dt.timedelta(minutes=n if zone[0]=='+' else -n)
    display = dt.datetime.fromtimestamp(utc,dt.timezone(offset))
    return f'{utc} {zone} {display:%Y-%m-%d %H:%M:%S}'


def raw(up=100, host=BASE, guest=None, gap=False):
    return ['  |   "OtherProperty" = "private-test-marker"',
            f'  |   "YudiPowerHostUTC" = {host}',
            f'  |   "YudiPowerGuestUTC" = {host if guest is None else guest}',
            f'  |   "YudiPowerUptime" = {up}',
            f'  |   "YudiPowerSuspendGap" = {"Yes" if gap else "No"}']


def frames(up=100, host=BASE, guest=None, gap=False):
    packet=raw(up,host,guest,gap)
    return [raw(up-15,host-15),packet,packet]


class ClockResume(unittest.TestCase):
    def check(self, code, dates, registry, answers='', mode=''):
        payload = json.dumps(dict(date=dates,registry=registry,mode=mode))
        p = subprocess.run(['perl','-e',RUN,str(TOOL)], input=payload+'\n'+answers,
                           text=True,capture_output=True,timeout=3)
        self.assertEqual(p.returncode, code, p.stdout+p.stderr)
        self.assertNotIn('private-test-marker',p.stdout)
        self.assertFalse(p.stderr,p.stderr)
        return p.stdout

    def test_mac_reader_arguments_and_no_private_output(self):
        # Keep real stamp() and power(), intercept only the two process reads.
        script = r'''
use strict;
use warnings;
my $reads=0;
BEGIN {
    *CORE::GLOBAL::open = sub (*;$@) {
        my ($handle, $mode, @args)=@_;
        die 'write' unless $mode eq '-|';
        my $command=join(' ',@args);
        my $line;
        if ($command eq '/usr/sbin/ioreg -r -c XnuInput -d 1 -l') {
            my $up=$reads++ ? 115 : 100;
            $line=qq{  |   "Private" = "private-test-marker"\n}.
                  qq{  |   "YudiPowerHostUTC" = 1798459200\n}.
                  qq{  |   "YudiPowerGuestUTC" = 1798459200\n}.
                  qq{  |   "YudiPowerUptime" = $up\n}.
                  qq{  |   "YudiPowerSuspendGap" = No\n};
        } elsif ($command eq '/bin/date +%s %z %Y-%m-%d %H:%M:%S') {
            $line="1798459200 +0800 2026-12-28 20:00:00\n";
        } else { die 'unexpected command'; }
        return CORE::open($_[0], '<', \$line);
    };
}
do shift or die 'load checker';
binmode STDOUT, ':encoding(UTF-8)';
no warnings qw(once redefine);
local *YudiClock::wait_tick=sub {};
my $status=YudiClock::run('--snapshot');
die 'incomplete' unless $reads==3;
exit $status;
'''
        p=subprocess.run(['perl','-e',script,str(TOOL)],timeout=3,
                         capture_output=True,text=True,stdin=subprocess.DEVNULL)
        self.assertEqual(p.returncode,3,p.stderr)
        self.assertIn('接收时 UTC 减去宿主采样时 UTC 为 0 秒',p.stdout)
        self.assertNotIn('private-test-marker',p.stdout+p.stderr)

    def test_common_wrong_boot_and_independent_reference(self):
        # No absolute agreement can be inferred from a pair of matching RTCs.
        self.check(3,[stamp(10000)],frames(host=10000),mode='--snapshot')
        msg = self.check(1,[stamp(10000),stamp(10013)],frames(host=10000),REF+'\n')
        self.assertIn('参考 UTC 不符', msg)
        self.assertIn('另存',msg)

    def test_timezone_only_and_quarter_hour(self):
        msg = self.check(1,[stamp(BASE,'+0000'),stamp(BASE+33,'+0000')],[[]],REF+'\n')
        self.assertIn('与预期 +0800 不同',msg)
        self.assertNotIn('参考 UTC 不符',msg)
        self.check(0,[stamp(BASE,'+0545'),stamp(BASE+12,'+0545')],[[]],
                   '2026-12-28 17:45 +0545\n')

    def test_no_fresh_packet_after_wake(self):
        msg = self.check(3,[stamp(BASE)],[raw(gap=True)]+[raw()]*18,mode='--snapshot')
        self.assertIn('无法确定发生时刻',msg)
        self.assertIn('未取得新鲜',msg)
        self.assertNotIn('接收时 UTC 减去',msg)

    def test_reject_mixed_invalid_duplicate_or_late_data(self):
        for packet in [raw()+[raw()[1]],raw()[:-1],raw(0),raw(host=4294967296),
                       raw()[:-1]+['   "YudiPowerSuspendGap" = 1']]:
            msg=self.check(3,[stamp(BASE)],[packet],mode='--snapshot')
            self.assertIn('未取得新鲜',msg)
        msg=self.check(3,[stamp(BASE+45)],frames(),mode='--snapshot')
        self.assertIn('未取得新鲜',msg)
        msg=self.check(3,[stamp(BASE)],[raw(114),raw(32)],mode='--snapshot')
        self.assertIn('未取得新鲜',msg)

    def test_torn_fields_not_used(self):
        mixed = [raw(85), raw(100,host=BASE-3600),raw(100),raw(100),raw(100)]
        msg=self.check(3,[stamp(BASE)],mixed,mode='--snapshot')
        self.assertIn('减去宿主采样时 UTC 为 0 秒',msg)
        self.assertNotIn('超过 10 秒',msg)

    def test_fresh_packet_but_guest_nearly_stopped(self):
        pause=8*3600
        msg=self.check(1,[stamp(BASE),stamp(BASE+5)],
                       frames()+frames(100+pause,BASE+pause,BASE+5,True),'\n\n\n','--pair')
        self.assertIn('宿主挂起迹象',msg)
        self.assertIn('macOS 接收时 UTC 差 -28795 秒',msg)
        self.assertIn('也可能是消息延迟',msg)

    def test_same_change_on_reconnect(self):
        jump=2*3600
        msg=self.check(1,[stamp(BASE),stamp(BASE+jump)],
                       frames()+frames(160,BASE+jump),'\n\n\n','--pair')
        self.assertIn('宿主 UTC 差 7140 秒',msg)
        self.assertIn('macOS 接收时 UTC 差 7140 秒',msg)

    def test_valid_eight_hours_and_zone_transition(self):
        end=BASE+8*3600
        msg=self.check(0,[stamp(BASE),stamp(BASE+9),stamp(end,'+0900'),stamp(end+8,'+0900')],
                       frames()+frames(28900,end, gap=True),
                       REF+'\n\n2026-12-29 05:00 +0900\n','--pair')
        self.assertIn('偏移从 +0800 变为 +0900',msg)
        self.assertNotIn('走时差异',msg)

    def test_missing_bridge_still_reports_backwards(self):
        msg=self.check(1,[stamp(BASE),stamp(BASE-1)],[[],[]],'\n\n\n','--pair')
        self.assertIn('macOS 时间倒退',msg)
        self.assertIn('无法核对跨时段走时',msg)
        self.check(2,[stamp(BASE),stamp(BASE+15)],[[],[]],'\n\n\n','--pair')

    def test_manual_interval_and_cancellation(self):
        self.check(2,[stamp(BASE)],[[]],'\nq\n','--pair')
        self.check(2,[stamp(BASE),stamp(BASE+121)],[[]],REF+'\n')
        self.check(1,[stamp(BASE),stamp(BASE-30)],[[]],REF+'\n')
        self.check(0,[stamp(BASE+58),stamp(BASE+72)],[[]],REF+'\n')
        for ref in ('2026-02-29 14:30 +0800','2026-12-28 20:00 -0000',
                    '2026-12-28 20:00 +1459','2026-12-28 29:51 +0800'):
            self.check(2,[stamp(BASE),stamp(BASE+7)],[[]],ref+'\n')


if __name__ == '__main__':
    unittest.main()
