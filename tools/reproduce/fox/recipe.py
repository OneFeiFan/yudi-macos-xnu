#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Freeze and restore a strictly textual Android compilation recipe for yudi."""
import argparse
import gzip
from hashlib import sha1, sha256
from pathlib import Path
import re
import subprocess as sp
from tempfile import TemporaryDirectory

import runpy

HERE = Path(__file__).resolve().parent
LOCK = HERE / 'recipe.sha256'
NINJA = ('combined-twrp_yudi.ninja', 'build-twrp_yudi.ninja', 'build-twrp_yudi-package.ninja',
         'soong/build.twrp_yudi.ninja', *(f'soong/build.twrp_yudi.{i}.ninja' for i in range(10)))
CONFIG = ('build_date.txt', 'target/product/yudi/build_fingerprint.txt', 'soong/build_number.txt',
          'soong/build_hostname.txt', 'soong/soong.twrp_yudi.variables', 'soong/soong.twrp_yudi.extra.variables')
RAW = re.compile(r'soong/raw-twrp_yudi/([0-9a-f]{2})/(\1[0-9a-f]{38})')
ROOT = Path('/home/test/projects/yudi-macos-xnu/out/fox-image-1227/candidate/src')
EXT = '8040178df3898be4254131b7baf7db9edc56525e3c8669c13275e2a1a5d48f1c'
GRAPH = '16783e991b24fcc712698b832f5efcc58afbcb84790fb920970324ec048c94e9'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def check_text(name, data):
    match = RAW.fullmatch(name)
    need(name in NINJA + CONFIG or (match and sha1(data).hexdigest() == match[2]), 'unknown input: '+name)
    need(b'\0' not in data, 'binary input: '+name)
    data.decode('utf-8')


def names(group):
    result = set(NINJA + CONFIG)
    result.update(str(p.relative_to(group)) for p in (group / 'soong/raw-twrp_yudi').glob('*/*'))
    need(len(result) == 211, 'expected 14 Ninja files, 6 configuration values and 191 Soong text inputs')
    return sorted(result)


def normalize_concurrency(name, data, expected):
    # Soong embeds a host-dependent per-package Go compiler setting. Only
    # accept the observed variant when the entire result matches the lock.
    if name == 'soong/build.twrp_yudi.ninja':
        key = b'\ng.bootstrap.parallelCompile = -c 8\n'
        if data.count(key) == 1:
            candidate = data.replace(key, b'\ng.bootstrap.parallelCompile = -c 2\n')
            if sha256(candidate).hexdigest() == expected:
                print('Matched locked Go compile concurrency in', name)
                return candidate
    return data


def freeze(group, target):
    pinned = {name: digest for digest, name in
              (line.split('  ', 1) for line in LOCK.read_text().splitlines())}
    target.mkdir()
    rows = []
    for name in names(group):
        src = group / name
        need(src.is_file() and not src.is_symlink(), 'expected regular text: '+name)
        raw = src.read_bytes()
        check_text(name, raw)
        raw = normalize_concurrency(name, raw, pinned.get(name))
        dst = target / (name + '.gz')
        dst.parent.mkdir(parents=True, exist_ok=True)
        with dst.open('xb') as f:
            with gzip.GzipFile(filename='', mode='wb', fileobj=f, mtime=0, compresslevel=4) as g:
                g.write(raw)
        rows.append(f'{sha256(raw).hexdigest()}  {name}\n')
    (target / 'recipe.sha256').write_text(''.join(rows))
    print('Text inputs', len(rows), 'metadata SHA256', sha256(''.join(rows).encode()).hexdigest())


def materialize(source, out):
    lock = LOCK.read_text()
    need(lock == (source / 'recipe.sha256').read_text(), 'unrecognized recipe manifest')
    inputs = {row.split('  ')[1]: row.split('  ')[0] for row in lock.splitlines()}
    need(len(inputs) == 211 and set(NINJA + CONFIG) <= inputs.keys(), 'incomplete recipe manifest')
    expected = {'recipe.sha256', *(k+'.gz' for k in inputs)}
    found = {f.relative_to(source).as_posix() for f in source.rglob('*') if not f.is_dir() or f.is_symlink()}
    need(found == expected, 'unexpected private build inputs: ' + str(found ^ expected))
    out.mkdir()
    for name, digest in inputs.items():
        src = source / (name + '.gz')
        need(src.is_file() and not src.is_symlink(), 'unexpected file ' + name)
        with gzip.open(src, 'rb') as f:
            data = f.read(64 << 20)
            need(not f.read(1), 'oversize rule file')
        need(sha256(data).hexdigest() == digest, 'text digest mismatch ' + name)
        check_text(name, data)
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        with dest.open('xb') as f:
            f.write(data)
    runpy.run_path(str(HERE / 'order.py'))['order'](out / 'build-twrp_yudi.ninja')
    print('Unpacked and checked',len(inputs),'text inputs. Declared tzdata as an explicit dependency.')


def analyze(graph, external):
    def digest(rows):
        return sha256(b'\n'.join(sorted(rows))+b'\n').hexdigest()
    nodes = set(re.findall(rb'^"0x[\da-f]+" \[label="(.*)"\]$', graph, re.M))
    need(digest(nodes) == GRAPH, 'unexpected Ninja targets')
    need(digest(external.splitlines()) == EXT, 'unexpected external inputs')
    print('Matched',len(nodes),'graph nodes,',len(external.splitlines()),'external inputs')
    return nodes


def reduce_rules(source, selected, out):
    # Android Kati puts its rule immediately before its single consumer. Soong
    # variables, shared rules and pools remain in the same lexical scope.
    for name in NINJA:
        dest = out / name
        dest.parent.mkdir(exist_ok=True, parents=True)
        with (source/name).open('rb') as stream, dest.open('xb') as target:
            rule = []
            emit = True
            for line in stream:
                if line.startswith((b' ', b'\t')):
                    if rule:
                        rule.append(line)
                    elif emit:
                        target.write(line)
                elif line.startswith((b'rule rule', b'rule package')):
                    rule = [line]
                elif line.startswith(b'default '):
                    emit = False
                elif line.startswith(b'build '):
                    parts = [line]
                    while parts[-1].endswith(b'$\n') and b': ' not in parts[-1] and not parts[-1].endswith(b':\n'):
                        parts.append(next(stream))
                    outputs = b''.join(parts).replace(b'$\n',b'').split(b': ',1)[0][6:].split()
                    emit = any(x in selected for x in outputs)
                    if emit:
                        target.writelines(rule)
                        target.writelines(parts)
                    rule = []
                else:
                    emit = True
                    target.write(line)


def derive(source, target, graph, external):
    selected = analyze(graph, external)
    with TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)
        reduce_rules(source, selected, stage)
        extra = set(CONFIG)
        for name in external.decode().splitlines():
            f = Path(name)
            if f.is_absolute():
                extra.add(f.relative_to(ROOT / 'out').as_posix())
        for name in extra:
            text = (source / name).read_bytes()
            check_text(name, text)
            dst = stage / name
            dst.parent.mkdir(exist_ok=True, parents=True)
            dst.write_bytes(text)
        freeze(stage, target)


def regenerate(dest):
    # Optional large-memory path, inside the isolated source mount. The
    # upstream graph must already have been generated with m ... -n.
    need(Path.cwd() == ROOT, 'regenerate inside the isolated canonical Android source view')
    ninja = ['prebuilts/build-tools/linux-x86/bin/ninja', '-o', 'usesphonyoutputs=yes',
             '-f', ROOT/'out/combined-twrp_yudi.ninja', '-t']
    query = lambda mode: sp.check_output([*ninja, mode, 'adbd', 'recoveryimage'])
    derive(ROOT/'out', dest, query('graph'), query('inputs'))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    commands = p.add_subparsers(required=True, dest='action')
    get = commands.add_parser('restore')
    get.add_argument('source', type=Path)
    get.add_argument('out', type=Path)
    regen = commands.add_parser('regenerate')
    regen.add_argument('out', type=Path)
    args=p.parse_args()
    if args.action == 'restore':
        materialize(args.source, args.out)
    else:
        regenerate(args.out)
