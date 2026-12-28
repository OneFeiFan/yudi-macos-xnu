#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Render the sixteen session-safe installer deltas using only public sources."""
import ast
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import runpy

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
PREFIX = 'rec/tools/boot-menu/'


def digest(data):
    return sha256(data).hexdigest()


def encoded(value):
    return (json.dumps(value, sort_keys=True, indent=2)+'\n').encode()


def regular(root, name):
    relative = PurePosixPath(name)
    if (not name or relative.is_absolute() or relative.as_posix() != name or
            '..' in relative.parts or '\\' in name):
        raise ValueError('invalid recipe path')
    file = root / relative
    if not file.is_file() or file.resolve() != file:
        raise ValueError('expected regular unlinked source: '+name)
    return file.read_bytes()


def recipe(name):
    return json.loads(regular(HERE, name+'.json'))


def checked_sources():
    sources = {}
    for name, revision in recipe('inputs').items():
        if not name.startswith('tools/'):
            raise ValueError('unreviewed source location')
        data = regular(ROOT, name)
        if digest(data) != revision:
            raise ValueError('review changed source '+name)
        sources[name] = data
    return sources


def literal(data, name):
    # Read the same public constants as the KC builder without loading its
    # image build chain or requiring any of that chain's historical inputs.
    value, = [node.value for node in ast.parse(data).body if isinstance(node, ast.Assign)
              and any(isinstance(t, ast.Name) and t.id == name for t in node.targets)]
    return ast.literal_eval(value)


def apply_lines(source, edits):
    """Apply fixed line replacements to a SHA-256-pinned source. No offset search."""
    lines = source.decode().splitlines(keepends=True)
    cursor, output = 0, []
    for first, count, insert in edits:
        begin = first-1
        if count < 0 or not cursor <= begin <= begin+count <= len(lines):
            raise ValueError('malformed or overlapping edits')
        output.extend(lines[cursor:begin])
        output.extend(insert)
        cursor = begin+count
    output.extend(lines[cursor:])
    return ''.join(output).encode()


def add_profiles(out, sources, selector):
    profiles = recipe('profiles')
    def get(path):
        return sources['tools/boot-menu/'+path]
    power = json.loads(get('power-wake/joint.lock.json'))
    out[PREFIX+'power-wake/joint.lock.json'] = encoded({**power, **profiles['power']})
    # Preserve all five cumulative station/KC combinations. A KC alone does
    # not distinguish the path and wake builds that share the menu driver.
    family = json.loads(get('wifi/switch/menu/family.lock.json'))
    on_bytes = get('wifi/queue/assoc/on.lock.json')
    on = json.loads(on_bytes)
    init = json.loads(get('wifi/queue/init/desktop.lock.json'))
    menu = get('wifi/queue/next/kit.py')
    menu_kc = literal(menu, 'KC')
    lock = encoded(dict(schema='desktop-menu-v1', kc_sha256=menu_kc,
                        receipt_sha256=literal(menu,'RECEIPT')))
    out[PREFIX+'wifi/queue/next/desktop.lock.json'] = lock
    # Mirror queue/next/kit.py's ON -> menu projection.
    checker = get('wifi/queue/assoc/check.py').decode()
    checker = checker.replace(digest(on_bytes),digest(lock)).replace('on.lock.json','desktop.lock.json')
    checker = checker.replace('on.json','menu.json').replace('desktop-on:', 'desktop-menu:')
    checker = checker.replace("r['schema']=='rec-queue-on-v1'",
        f"""r['schema']=='rec-queue-menu-v1' and r['installed'] is False and
         r['on_kc']=='{on['kc_sha256']}' and r['wcl']['slots']['setWCL_SCAN_REQ']==614 and
         r['wcl']['slots']['setWCL_ASSOCIATE']==615""")
    out[PREFIX+'wifi/queue/next/check.py'] = checker.encode()

    names = {'on':'queue/assoc/menu', 'menu':'queue/next/menu', 'path':'switch/menu/path',
             'wake':'switch/menu/wake', 'init':'queue/init/menu'}
    row = dict(kc=on['kc_sha256'], station=family['station'])
    for kind, path in names.items():
        if kind == 'menu':
            row['kc'] = menu_kc
        if kind == 'init':
            row.update(kc=init['kc_sha256'], selector=digest(selector))
        row.update(profiles['switch'][kind], schema='two-open-'+kind+'-v1')
        out[PREFIX+'wifi/'+path+'.lock.json'] = encoded(row)


def render() -> dict[str, bytes]:
    """Return only normalized installer-relative names and exact LF bytes."""
    src = checked_sources()
    selector = runpy.run_path(str(MENU/'restore-safety/stage.py'))['selector'](
        src['tools/installer/select-kit.sh'].decode()).encode()
    probe = runpy.run_path(str(MENU/'memory/fit/start/kit.py'))['project'](
        src['tools/device-launch/boot-probe.sh'].decode()).encode()
    host = runpy.run_path(str(MENU/'power-wake/workday/stage.py'))['project']().encode()
    out = {'select-kit.sh':selector, 'rec/tools/installer/select-kit.sh':selector,
           'device-launch/boot-probe.sh':probe, PREFIX+'power-wake/host.h':host}
    add_profiles(out,src,selector)
    for path, changes in recipe('edits').items():
        if path in out:
            raise ValueError('duplicate installer output')
        out[path] = apply_lines(src[changes['source']], changes['edits'])

    actual = {name:digest(data) for name,data in out.items()}
    expected = recipe('expected')
    mismatch = sorted(key for key in actual.keys() | expected.keys() if actual.get(key)!=expected.get(key))
    if len(actual) != 16 or mismatch:
        raise ValueError('installer delta changed: '+', '.join(mismatch))
    return dict(sorted(out.items()))


if __name__ == '__main__':
    print(encoded({name:digest(value) for name,value in render().items()}).decode(), end='')
