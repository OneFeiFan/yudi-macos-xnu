#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link one REC audio + power + input pair. Offline projection only, no kit writes."""
import argparse
import ast
from hashlib import sha256
import json
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
ROUTE = runpy.run_path(str(HERE.parent/'build.py'))
RESUME = runpy.run_path(str(MENU/'input-resume/build.py'))
LAUNCH = runpy.run_path(str(HERE.parent/'launch/build.py'))
POWER = MENU/'power-wake'
N = Path('tools/boot-native')
B = Path('source/graphics/display-bridge')
SOURCE = B/'mac-anland-fixed-shared.c'
FLAGS = dict(YUDI_REC_KEYBOARD='1', YUDI_REC_PEN='1', YUDI_REC_AUDIO='1', YUDI_REC_ACCESSIBILITY='1')
digest = ROUTE['digest']


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def power_overlay(tree):
    # Read only the literal insertions already used by the power compiler.
    # Its host() also links a standalone binary. Do not build that second ELF
    # or maintain another copy of the C edits. Require the exact old projection.
    p = POWER/'stage.py'
    module = ast.parse(p.read_text())
    host, = [f for f in module.body if isinstance(f, ast.FunctionDef) and f.name == 'host']
    inserts = []
    for line in host.body:
        if not isinstance(line, ast.Assign):
            continue
        call = line.value
        if (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                and call.func.id == 'replace'):
            a, b, c = call.args
            check(isinstance(a, ast.Name) and a.id == 'body', 'unexpected power source')
            inserts.append((ast.literal_eval(b), ast.literal_eval(c)))
    check(len(inserts) == 3, 'review changed power hooks')
    replace = runpy.run_path(str(p))['replace']
    reference, joined = (f.read_text() for f in (ROOT/SOURCE, tree/SOURCE))
    for old, new in inserts:
        reference = replace(reference, old, new)
        joined = replace(joined, old, new)
    sha = sha256(reference.encode()).hexdigest()
    check(sha == '37d5e4c98bc9648e9d522740131a05cc7a64dd48f85d34a126b0a8c5ca98a9e5',
          'power projection no longer matches the joint KC receipt')
    (tree/SOURCE).write_text(joined)
    for name in ('host.h', 'wire.h'):
        check(not (tree/B/name).exists(), 'new bridge header collision')
        copy2(POWER/name, tree/B/name)
    return sha


def stage(tree):
    info = ROUTE['stage'](tree)
    inputs = info['inputs']
    info['power_source'] = power_overlay(tree)
    lock = json.loads((POWER/'joint.lock.json').read_text())
    info['parents'] = dict(power=lock['bridge_sha256'], audio=ROUTE['BRIDGE'],
                           current_kc_without_audio=lock['kc_sha256'])
    # Project the normal input-only source once without compiling it. Verify
    # its reader and the overlaid reader result in the identical keyboard code.
    ref = RESUME['stage'](tree/'input-reference')
    folder = MENU/'input-resume'
    copy2(folder/'input-resume.h', tree/N/'input-resume.h')
    sp.run(['patch','--batch','--forward','-s','-p1','-F0','-i',folder/'native.patch'],
           cwd=tree,check=True)
    check(digest(tree/N/'keyboard-hotplug.h') == ref['keyboard'], 'different keyboard wake code')
    info['input_source'] = ref['native']
    info['joint'] = {str(p):digest(tree/p) for p in
                     (SOURCE, B/'host.h', B/'wire.h', N/'native.c', N/'input-resume.h', N/'keyboard-hotplug.h')}
    # AUDIO-15 consumes this exact script via AUDIO-14. Verify the projection
    # and keep only its identity. Never ship a second owner or runtime.
    owner = LAUNCH['stage'](tree/'owner-reference')
    check(owner['script'] == '8dba9736a7deda603aa0f9f0ec67cbcefb3cbb8092fbc4f8588e8051c3ec90e3',
          'reconcile owner with the foreground menu')
    info['owner'] = owner['script']
    for meta in (ref, owner):
        for name, sha in meta['inputs'].items():
            check(inputs.setdefault(name,sha)==sha,'inconsistent input '+name)
    for path in (HERE/'build.py', POWER/'stage.py', POWER/'joint.lock.json',
                 POWER/'host.h', POWER/'wire.h'):
        inputs[str(path.relative_to(ROOT))] = digest(path)
    return info


def link(tree, target, info, kit, repo, vulkan):
    # This private runpy instance redirects only the existing bridge compiler.
    api = runpy.run_path(str(MENU/'build-input-bridge.py'))
    api['compile_bridge'].__globals__['BRIDGE'] = tree/B
    binary, panel = target/'display-bridge', target/'yudi-native-display'
    info.update(anland=api['ANLAND'], tablet=api['anland_headers'](repo,tree),
                runtime=api['runtime'](kit,tree), flags=FLAGS, compiler=api['run'](api['CC'],'-dumpfullversion').strip())
    check(info['runtime']=='72d1602fc56ae8902eb4c13871d080cc5d9ec3896ad111f60a026055bebfc94a',
          'review changed B13 runtime')
    info['libs'] = {f:digest(tree/'lib'/f) for f in sorted(api['LIBS'])}
    info['launchers'] = {}
    for name in ('start.sh','bridge-runtime.sh'):
        rel = Path('tools/device-launch')/name
        sha = digest(ROOT/rel)
        check(sha==digest(kit/'device-launch'/name), 'different device launcher '+name)
        info['inputs'][str(rel)] = info['launchers'][name] = sha
    built = api['compile_bridge'](tree,vulkan,binary)
    expected = info['inputs'] | info['base'] | info['route'] | info['joint']
    for name,sha in built['inputs'].items():
        src = ROOT/name
        key = str(src.relative_to(tree)) if src.is_relative_to(tree) else name
        check(expected.get(key)==sha,'untracked compiler dependency '+key)
    info['vulkan_headers'] = built['vulkan_headers']
    check(sha256(json.dumps(info['vulkan_headers'],sort_keys=True).encode()).hexdigest()
          =='a3421846e27a77fe18d8a785fe989ba5ad6eb3b034235eff86ec2b40c4afa4ce','different Vulkan headers')
    info['abi'] = api['verify_abi'](tree,binary)
    symbols = runpy.run_path(str(api['CHECK']))['symbols'](binary)[0]
    info['union'] = sha256(('\n'.join(sorted(symbols))+'\n').encode()).hexdigest()
    # Computed from the union of both parent ELFs, including symbol versions.
    check(info['union']=='310b3803ba331ac836b33e152837fe92b94197b19c8f9f5dc2d127551b8786d2',
          'different combined set of imported symbols')
    sp.run(['bash',N/'build.sh',tree/'sink'],cwd=tree,env=dict(api['ENV'],**FLAGS),
           check=True,stdout=sp.DEVNULL)
    copy2(tree/'sink'/panel.name,panel)
    for path, keys in ((binary, ('/sys/class/power_supply/battery/charge_now','/dev/xnu-shm')),
                       (panel, ('YUDI_REC_ROUTE_FD','YUDI_REC_MUTE','USB-Audio','YUDI_REC_ACCESSIBILITY=1'))):
        data = path.read_bytes()
        check(all(k.encode()+b'\0' in data for k in (*keys,'YUDI_REC_ARC')), 'missing gates '+path.name)
    info['artifacts'] = {p.name:digest(p) for p in (panel,binary)}
    check(all(digest(ROOT/n)==s for n,s in info['inputs'].items()),'source changed while linking')


def build(kit, repo, vulkan, output):
    check(ROOT/'out' in output.parents and not output.exists() and
          not any(output.is_relative_to(p) for p in (kit,repo,vulkan)), 'new, separate out/ directory required')
    output.parent.mkdir(exist_ok=True,mode=0o700,parents=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        tree = Path(tmp)
        target = tree/'result'
        target.mkdir(mode=0o700)
        info = stage(tree)
        link(tree,target,info,kit,repo,vulkan)
        info.update(stage='offline host pair only',deployed=False,installable=False)
        (target/'joint.json').write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        target.rename(output)
        print(info['artifacts'], info['abi'])


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kit','anland','vulkan','output'):
        parser.add_argument(name,type=Path)
    args = parser.parse_args()
    build(args.kit.resolve(),args.anland.resolve(),args.vulkan.resolve(),args.output.resolve())
