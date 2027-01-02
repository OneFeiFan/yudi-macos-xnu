#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Everything that can be tested without the tablet, in one go.

  python3 tools/accept/pc.py                 offline tests
  sudo -E python3 tools/accept/pc.py --vm    and the virtual machines

Goes on after a failure. The table and the output of each step are left in
out/accept/. Missing tools give SKIP with the reason, never PASS. Exit code 1
if anything failed. See docs/DEVICE-TEST-PLAN.md.
"""
import argparse
import os
from pathlib import Path
import re
import shutil
import subprocess as sp
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'out/accept'
BT = ROOT/'tools/boot-menu/bluetooth'
PY = [sys.executable, '-B']


def has(*names):
    return lambda: next((f'needs {n}' for n in names if not shutil.which(n)), '')


def drm():
    return has('gcc')() or ('' if Path('/usr/include/libdrm').is_dir() else 'needs libdrm-dev')


def bench(scenario):
    def why():
        if os.geteuid():
            return 'needs root'
        work = Path(os.environ.get('BENCH_WORK', ROOT/'out/bench'))
        if not (work/'dvm/out/k27/kernel-k27.macho').exists() or not (work/'stamps/linux').exists():
            return 'run tools/bench/bench.py setup first'
        return 'set STATION' if scenario == 'wifi' and not os.environ.get('STATION') else ''
    return why


def bt_vm():
    return 'needs root' if os.geteuid() else has('qemu-system-x86_64', 'btvirt', 'bluetoothctl', 'dbus-daemon', 'mksh', 'busybox', 'zstd', 'gcc', 'go', 'cpio')()


# id, what it shows, command, folder, reason to skip, what the output must say
OFFLINE = [
    ('P1', '装配后的脚本互相匹配', [*PY, 'tests/test_panel_assemble.py'], ROOT, has('sh'), ''),
    ('P2', 'GPU 变慢、丢任务时显示不退出', [*PY, 'tests/test_panel_wait.py'], ROOT, drm, ''),
    ('P3', '面板租约与扫描输出', [*PY, '-m', 'unittest', 'discover', '-s', 'tests', '-p', 'test_[ps][ac]an*.py'], ROOT, has('gcc', 'clang'), ''),
    ('P4', '电量、低电量关机、电源键', ['go', 'test', '-count=1', '.'], BT, has('go'), r'(?m)^ok'),
    ('P5', '无线驱动与连接日志', [*PY, 'tests/test_rec_wifi_native_driver.py'], ROOT, has('g++', 'patch'), ''),
    ('P6', '声音读取端', [*PY, 'tests/test_rec_sound.py'], ROOT, has('gcc'), ''),
    ('P7', '扬声器采集脚本', [*PY, 'tests/test_rec_speaker_probe.py'], ROOT, has('sh'), ''),
    ('P8', '平板汇总脚本', [*PY, 'tests/test_accept_device.py'], ROOT, has('sh'), ''),
    ('P9', '组件清单', [*PY, 'tests/test_gpu_native_kit.py'], ROOT, has('sh'), ''),
    ('P11', '无线状态丢失与迟到', [*PY, 'tests/test_rec_wifi_steady.py'], ROOT, has('gcc', 'patch'), ''),
    ('P15', '无线信号强度与速率', [*PY, 'tests/test_rec_wifi_quality.py'], ROOT, has('gcc', 'patch'), ''),
    ('P13', '触控板原始触点，从驱动到苹果的数据帧', [*PY, 'tests/test_rec_trackpad_native.py'], ROOT, has('gcc', 'g++'), ''),
    ('P14', 'USB 设备自动接给 macOS', [*PY, 'tests/test_rec_usb.py'], ROOT, has('sh'), ''),
    ('P12', '橙狐声卡准备脚本', [*PY, 'tests/test_rec_sound_card.py'], ROOT, has('sh'), ''),
    ('P10', '声音设备安装脚本', [*PY, 'tests/test_rec_sound_install.py'], ROOT, has('sh', 'tar'), ''),
]
VM = [('V0', '蓝牙，含断线重连与进程重启', [*PY, 'tests/test_rec_bluetooth.py'], ROOT, bt_vm, r'Ran 10 tests')]
VM += [(f'V{i}', what, [*PY, 'tools/bench/bench.py', 'run', name], ROOT, bench(name), rf'(?m)^{name}: PASS') for i, (name, what) in enumerate((
    ('input', '键盘、鼠标、笔、电量'), ('sleep', '系统睡眠与唤醒'), ('disk', '磁盘'), ('share', '安卓文件共享'), ('memory', '内存压缩'),
    ('sound', '声音通道逐帧比对'), ('wifi', '开放、WPA2、WPA3')), 1)]
# As the tablet runs: eight cores, the four small ones in a group of their own.
VM += [('V9', '无线状态丢失、连续切网、宿主停顿', ['env', 'BENCH_RUSH=1', 'BENCH_WATCH=1', *PY, 'tools/bench/bench.py', 'run', 'wifi'], ROOT, bench('wifi'), r'(?m)^wifi: PASS')]
VM += [('V11', '苹果触控板驱动认领键盘盖', [*PY, 'tools/bench/bench.py', 'run', 'trackpad'], ROOT, bench('trackpad'), r'(?m)^trackpad: PASS')]
VM += [('V12', '苹果 USB 驱动读写模拟 U 盘并拔出', [*PY, 'tools/bench/bench.py', 'run', 'usb'], ROOT, bench('usb'), r'(?m)^usb: PASS')]
VM += [('V10', 'macOS 侧的蓝牙串口、大量收发、芯片重启', [*PY, 'tools/bench/bench.py', 'run', 'bluetooth'], ROOT, bench('bluetooth'), r'(?m)^bluetooth: PASS')]
VM += [('V8', '八核大小核分组下的睡眠', ['env', 'BENCH_AMP=1', *PY, 'tools/bench/bench.py', 'run', 'sleep'], ROOT, bench('sleep'), r'(?m)^sleep: PASS')]


def verdict(code, text, wanted):
    """A test file that skipped everything has not passed."""
    if code:
        return 'FAIL', f'exit {code}'
    if wanted and not re.search(wanted, text):
        return 'FAIL', 'expected result missing'
    ran, skipped = re.findall(r'Ran (\d+) tests?', text), re.findall(r'skipped=(\d+)', text)
    if ran and skipped and sum(map(int, ran)) == sum(map(int, skipped)):
        return 'SKIP', 'all cases skipped'
    return 'PASS', f'{sum(map(int, skipped))} cases skipped' if skipped else ''


def main():
    cli = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    cli.add_argument('--vm', action='store_true')
    cli.add_argument('--only', nargs='+', metavar='ID')
    args = cli.parse_args()
    steps = OFFLINE+(VM if args.vm or args.only else [])
    if args.only:
        unknown = set(args.only)-{s[0] for s in steps}
        if unknown:
            cli.error('unknown: '+' '.join(sorted(unknown)))
        steps = [s for s in steps if s[0] in args.only]
    OUT.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, what, command, folder, skip, wanted in steps:
        started, reason, result = time.monotonic(), skip(), 'SKIP'
        if not reason:
            print(f'{name} …', end='\r', flush=True)
            r = sp.run(command, cwd=folder, stdin=sp.DEVNULL, stdout=sp.PIPE, stderr=sp.STDOUT)
            text = r.stdout.decode(errors='replace')
            (OUT/f'{name}.log').write_text(text)
            result, reason = verdict(r.returncode, text, wanted)
        rows.append((name, result, what, reason))
        print(f'{name:3} {result:4} {time.monotonic()-started:5.0f}s  {what}'+(f'  ({reason})' if reason else ''), flush=True)
    revision = sp.run(['git', 'rev-parse', '--short=12', 'HEAD'], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    count = {k: sum(r[1] == k for r in rows) for k in ('PASS', 'FAIL', 'SKIP')}
    total = 'PASS={PASS} FAIL={FAIL} SKIP={SKIP}'.format(**count)
    (OUT/'pc.md').write_text(f'# 电脑端批量测试\n\n版本 `{revision}`，{total}\n\n| 编号 | 结果 | 内容 | 说明 |\n| --- | --- | --- | --- |\n' +
                             ''.join(f'| {n} | {r} | {w} | {y} |\n' for n, r, w, y in rows))
    print(f'YUDI_ACCEPT_PC {total}  {OUT/"pc.md"}')
    return 1 if count['FAIL'] else 0


if __name__ == '__main__':
    sys.exit(main())
