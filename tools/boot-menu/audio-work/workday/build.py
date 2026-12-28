#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Build an optional panel only. Keep the audio owner, route and guest unchanged."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
from shutil import copy2
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
A = runpy.run_path(str(HERE.parent/'resume/build.py'))
K = runpy.run_path(str(HERE.parents[1]/'keyboard-day/stage.py'))
N, ELF, check, digest = (A[k] for k in ('N', 'ELF', 'check', 'digest'))
HEADER = K['HEADER']
FLAGS = dict(K['FLAGS'], YUDI_REC_AUDIO='1')
LOCK = {
    'audio': '9e888310a8fcc8a866f64ac947ecd510c45a2393b35f0562c1cb1d59fd2ca680',
    'keyboard': '49e3a4eb2d838e5059cdadf6cae09662c9e9ac50cd32c55be69aa12d2e78622a',
}
PAIRS = {
    'rec-audio-resume/pair/resume.json': (
        'd801a454442eab694f158b89ea16613a9620c129f46afc3648124a6b3bea5a55',
        'b1b35f443af98d0003d8776c797325b3d2a5e926e590fe7c6fb988f1b409b43a'),
    'rec-keyboard-day/build/keyboard-day.json': (
        'd59c9f5ee7c437e4c8fcfb9f9e091dec85b9b2cd3d9a37c54f9b5f4035e00111',
        'cc13d63aa85e13ad43952a9bf8f7b5ca5c80135b4ec0e2dd8201171202de6d21'),
}


def canonical(info):
    return sha256(json.dumps(info, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def confirm(base, audio, keyboard):
    receipts = []
    for name, (meta, binary) in PAIRS.items():
        path = base/name
        check(digest(path) == meta and digest(path.parent/ELF) == binary, 'mismatched reference '+name)
        receipts.append(json.loads(path.read_text()))
    audio['reference'] = A['evidence'](base/'rec-audio-joint/pair', base/'rec-audio-desktop',
                                      base/'rec-audio-hal-ready/delivery', audio)
    for stage_info, parent in zip((audio, keyboard), receipts):
        for key, value in stage_info.items():
            check(parent[key] == value, 'projection differs from reference '+key)
    return audio['reference']


def sources(tree):
    dirs = (N, Path('vendor/anland/common'), HERE.parent.relative_to(ROOT))
    return {str(f.relative_to(tree)): digest(f) for folder in dirs for f in (tree/folder).rglob('*')
            if f.is_file() and f.suffix in ('.c', '.h', '.sh')}


def stage(tree, parents=None):
    """Recreate both previous projections. Only the chord header crosses over."""
    check(FLAGS == A['J']['FLAGS'], 'feature set changed')
    audio = A['stage'](tree)
    other = tree/'keyboard-reference'
    keyboard = K['stage'](other)
    check(LOCK == dict(audio=canonical(audio), keyboard=canonical(keyboard)), 'review new source inputs')
    ref = confirm(parents, audio, keyboard) if parents else None
    inputs = dict(audio['inputs'])
    for name, digest_value in keyboard['inputs'].items():
        check(inputs.setdefault(name, digest_value) == digest_value, 'conflicting source '+name)
    inputs[str(Path(__file__).resolve().relative_to(ROOT))] = digest(Path(__file__))
    before = sources(tree)
    for name, sha in sources(other).items():
        if name not in (str(HEADER), str(N/'native.c')):
            check(before[name] == sha, 'conflicting shared input '+name)
    check(before[str(HEADER)] == K['BEFORE'] and audio['input_source'] == keyboard['native'],
          'incompatible wake input')
    copy2(other/HEADER, tree/HEADER)
    after = sources(tree)
    check(after == {**before, str(HEADER): keyboard['keyboard_input']}, 'unexpected source delta')
    check(before[str(HEADER)] != after[str(HEADER)], 'unchanged keyboard')
    return dict(schema='workday-audio-1', inputs=inputs, flags=FLAGS, sources=after, projections=LOCK,
                prior_header=K['BEFORE'], changed=[str(HEADER)], owner=audio['owner'], reference=ref,
                parents=PAIRS if parents else None, installable=False, deployed=False)


def compile_panel(tree, info):
    check(info['sources'] == sources(tree), 'review changed projection before compiling')
    dest = tree/'bin'
    subprocess.run(['bash', N/'build.sh', dest], cwd=tree, check=True, stdout=subprocess.DEVNULL,
                   env=dict(os.environ, TMPDIR=str(tree), **FLAGS))
    exe = dest/ELF
    data = exe.read_bytes()
    for label in ('YUDI_REC_ROUTE_FD','YUDI_REC_ARC','YUDI_REC_MUTE','USB-Audio','YUDI_REC_ACCESSIBILITY=1'):
        check(label.encode()+b'\0' in data, 'missing gate '+label)
    check(all(digest(ROOT/key) == sha for key, sha in info['inputs'].items()), 'input changed during build')
    check(info['sources'] == sources(tree), 'projection changed during build')
    sha = digest(exe)
    check(all(sha != item[1] for item in PAIRS.values()), 'unchanged binary')
    info.update(replacement={ELF:sha}, compiler=subprocess.check_output(
        ['aarch64-linux-gnu-gcc','-dumpfullversion'], text=True).strip())
    (dest/'workday.json').write_text(json.dumps(info,indent=2,sort_keys=True)+'\n')
    return sha


def build(target, parents=None):
    check(not target.is_symlink(), 'choose a new output')
    target = target.resolve()
    check(ROOT/'out' in target.parents and not target.exists(), 'choose a new out/ directory')
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        tree = Path(tmp)
        info = stage(tree, parents)
        sha = compile_panel(tree, info)
        (tree/'bin').rename(target)
        print(sha, target/ELF)


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', type=Path)
    parser.add_argument('--parents', type=Path, help='out/ tree to verify both receipts, ELF and AUDIO-19 chain')
    args=parser.parse_args()
    build(args.target, args.parents)
