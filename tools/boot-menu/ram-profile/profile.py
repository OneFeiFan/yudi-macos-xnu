#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Emit the read-only, pre-menu RAM check for the reviewed REC pairs. No device access here."""
import argparse
import ast
import hashlib
from pathlib import Path
import re
import sys
import tarfile

HERE = Path(__file__).resolve().parent
TOOLS = HERE.parents[1]
PINS = {
    'device-launch/fki-budget.sh': '93ebe97a6c0aac607206729edb3ba34867346f24d46beb7929f2de25f06cb295',
    'boot-menu/joint-day/guard.py': '1783f0de14ab1319a93eba5dd9485ea2cf3c63111a2bc4b0310a038703bd69d1',
    'boot-menu/joint-day/reclaim.sh': '13234df18638eea4b5201e4059b1afc17e8abb758280647334e42b2afdb532d0',
}
LAUNCHER = 'e7f4e3b6711cd2d848df9d78533dce99bec02ad1f13fd393a8f09306c408472e'
PROBE = '7a5b1d153e2109537bfbcad861e1a0a55211561d9b0387deee872c7b70f6ff94'
KIT = 'a7cb35766ad895ba4d11cce6a3114ad747487543f17d684ac96627034e5e84e1'
HOME = '6e4ab0884be5dd9f1aa93641c91413c209e8bb53e36db01179d362dbf6daf6db'
BSD = 'c16a96c61c7306e6a0d33ec4cff3bca9a9ef3af2b74e82f0efeec87194807c74'
BSD_PROBE = '70ae1df45240dbb9541bfc0c40dbeb6f9c01dd356019d75469218f499595418b'
MEDIA = 'f64088b9cfadf104ec0f93e8c74951c7c25c6557de6d92048feab3b1f22549e5'
MEDIA_PROBE = 'caa99e3999cb954920ceb1dbbe8117e87df4897118b8dc66f5f4d01a66089e74'
CARD = 'a0c26a4ba036cbf371bbecc910a359a55348345606c25d491372fc2bde5eb182'
CARD_PROBE = '9cfb2cb368375523bb36a6d8287a0593477fcc97827283cc9fbee4faa27f27ce'
CHANNELS = '0df7ab8360209e1c0c955c55ec45d603b50190dd4a9da7e4047e597de0b01145'
CHANNELS_PROBE = 'e782af6ac82fb1cce59dc21adf6ad69aee2796006e9a7c1c757ba060fff6603f'
ADDRESS = 'beae619006542f560e91d21cd9c612a6d5a29724632d89438a66b0fe729ccf56'
ADDRESS_PROBE = '3869fc75c47a30516d28c3ca4fa6f405ac7e5333a2bec2b202e3a9b908027b77'
SEGMENTS = '6eb415aaca89ebca41724e573895d65ce847465573d83a3d19097529aa33a9a0'
SEGMENTS_PROBE = '1026184d0e015b2a7a51deb4eb7cc38a30162a6652b0e436f606ab5716f565b6'
PREBOOT = '4aa986db86fa422711417ebc6773cf9d731171efdeca30f05012843c96211be7'
PREBOOT_PROBE = '84b3b539e667a73a2cf7d246a1893077a371186af97e5acaa394f5c71ad7e2db'
ARCHIVES = {PREBOOT:'2f5071e7c859b9c6b03af8bc187fffe02c2464bb9a256c2b6e494152ed52ea3f',
            SEGMENTS:'30e67663c473c09f1ac514a14d0863f6a2250354affdb79e35808f71e4940610',
            ADDRESS:'9b5bc94bff7aee875389543b3d644a6e2b95a04d2e5f2841ecb9d20b301f62bd',
            CHANNELS:'b76d012c5a6539f0b276095a24a376971f1d5398ed9f6a8d627b131305814873',
            CARD:'14ef924a5b9dc9956cc998c4a2ebad5bfec1f37229a097963ce0de836cb5762b',
            MEDIA:'c0e603f6bdab22c3ac600929723e87afd216906393282d1a19fb58cb4e93f96a',
            BSD:'22dc13de7c73d670d921c2a256602c14087f8cc7f503b03c48e105d59895e6b8',
            LAUNCHER:KIT, HOME:'9e41ffb0f401cd2ef59544e734dad6145b1f485724102dd702b2bd02e6711f02'}
BOOT = 94846976


def source(name):
    data = (TOOLS/name).read_bytes()
    if hashlib.sha256(data).hexdigest() != PINS[name]:
        raise ValueError(f'input changed: {name}')
    return data.decode()


def inputs():
    # Never import or run the packaging code. Use the exact arithmetic from
    # the release, including the 64 MiB bootstrap subtraction before ram_min.
    budget, generator, lease = map(source, PINS)
    literal, = (n.value for n in ast.parse(generator).body if isinstance(n, ast.Assign)
                and any(getattr(x, 'id', '') == 'GUARD' for x in n.targets))
    guard = ast.literal_eval(literal).replace('{boot // (UNIT * M) * UNIT}', str(BOOT//(64<<20)*64))
    return budget, guard.replace('{boot}', str(BOOT)), lease


def verify(archive, *, launcher=LAUNCHER):
    """Optional exact private artifact check. Do not unpack or execute anything."""
    h = hashlib.sha256()
    with Path(archive).open('rb') as stream:
        for chunk in iter(lambda: stream.read(1<<20), b''):
            h.update(chunk)
    if h.hexdigest() != ARCHIVES.get(launcher):
        raise ValueError('not the exact matching runtime archive')
    budget, guard, lease = inputs()
    with tarfile.open(archive, 'r|gz') as tar:
        files = {f.name.removeprefix('./'): tar.extractfile(f).read() for f in tar
                 if f.isfile() and f.name.removeprefix('./') in
                 ('boot-probe.sh', 'start.sh', 'capture-startup-kernel.sh')}
    if (hashlib.sha256(files['boot-probe.sh']).hexdigest() != {BSD:BSD_PROBE, MEDIA:MEDIA_PROBE, CARD:CARD_PROBE, CHANNELS:CHANNELS_PROBE, ADDRESS:ADDRESS_PROBE, SEGMENTS:SEGMENTS_PROBE, PREBOOT:PREBOOT_PROBE}.get(launcher, PROBE) or
            hashlib.sha256(files['start.sh']).hexdigest() != launcher or
            any(s.encode() not in files['boot-probe.sh'] for s in (budget, guard)) or
            lease.encode() not in files['capture-startup-kernel.sh']):
        raise ValueError('RAM policy mismatch')
    return launcher


def generate(*, launcher=LAUNCHER):
    if launcher not in ARCHIVES:
        raise ValueError('not a paired launcher')
    budget, guard, lease = inputs()
    template = (HERE/'check.sh.in').read_text()
    # Extract the unmodified desktop arithmetic, omitting logs and insmod.
    host = guard.index('    host_guard=')
    echo = guard.index('    echo "FKI_REC_GUARD')
    arithmetic = guard[host:echo]
    choices = lease.split('case "$rec_enabled:$rec_saved:$rec_low:$rec_anon:$rec_swap" in\n')[1]
    profiles = '|'.join(line.strip().split(')')[0] for line in choices.splitlines()[:2])
    if profiles != '1:15:0:15:0|1:0:0:15:0':
        raise ValueError('unexpected reclaim policy')
    result = template.replace('@BUDGET@', budget).replace('@POLICY@', arithmetic)
    return (result.replace('@PROFILES@', profiles).replace('@LAUNCHER@', launcher)
            .replace('@SHORT@', launcher[:8]))


def parse_reply(stdout, returncode, *, launcher=LAUNCHER):
    """Parse one fresh shell-v2 stdout, with stderr kept separate by the caller."""
    if isinstance(stdout, bytes):
        stdout = stdout.decode('ascii')
    lines = stdout.splitlines()
    if len(lines) != 1:
        raise ValueError('expected one RAM report')
    fixed = {'budget':0, 'capacity':20, 'pressure':21, 'environment':22, 'fki':22,
             'invalid':23, 'reclaim':23, 'small':24}
    names = ['code','reason','launcher']
    fields = lines[0].split()
    if len(fields) < 4 or fields[0] != 'YUDI_REC_RAM_V1':
        raise ValueError('missing REC RAM report')
    data = dict(token.split('=',1) for token in fields[1:])
    reason = data.get('reason')
    if (reason not in fixed or fixed[reason] != returncode or
            data.get('code') != str(returncode) or launcher not in ARCHIVES or data.get('launcher') != launcher[:8]):
        raise ValueError('incorrect RAM status or launcher')
    if reason in ('capacity','pressure','small','budget','reclaim') or len(fields) > 4:
        names += ['total_kib','free_kib','cma_kib','guard_mib','required_kib','short_kib']
    if reason == 'budget':
        names += ['target_mib','ram_mb','clean_min']
    if list(data) != names or len(fields) != len(names)+1:
        raise ValueError('incomplete or duplicate RAM field')
    for key in names[3:]:
        if not re.fullmatch(r'0|[1-9][0-9]{0,7}',data[key]):
            raise ValueError('invalid RAM value')
        data[key] = int(data[key])
    if reason == 'budget' and not (
            0 <= data['cma_kib'] <= data['free_kib'] <= data['total_kib'] and
            data['total_kib'] > 8388608 and data['free_kib'] >= data['required_kib'] >= 7680*1024 and
            data['guard_mib'] >= 4096 and data['short_kib'] == 0 and
            data['clean_min'] in (0,15) and data['target_mib'] % 256 == 0 and
            data['ram_mb'] >= 3072 and data['ram_mb'] + 64 == data['target_mib'] <= 9216 and
            (data['guard_mib']+256+data['target_mib'])*1024 <= data['free_kib']):
        raise ValueError('inconsistent RAM report')
    data['code'] = returncode
    return data


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify', type=Path, help='verify against the private runtime before emitting sh')
    args = parser.parse_args()
    if args.verify:
        print('verified launcher', verify(args.verify), file=sys.stderr)
    sys.stdout.buffer.write(generate().encode())
