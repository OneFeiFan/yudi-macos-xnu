#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the REC half of the native join: wpa_supplicant and xnu.ko.

The deployed recipes copy a fixed list of files and would drop native.inc and
the new channel headers. These entries run the same recipes with the complete
list. Their inputs and audits stay as they are. No device access.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
WIFI = HERE.parent
ROOT = HERE.parents[3]
GPU = ROOT/'tools/gpu-native/host'
STAGE = runpy.run_path(str(HERE/'stage.py'))
CHANNEL = ('scan-abi.h', 'scan-slot.h', 'scan-host.h')


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def recipe(path, swaps, **names):
    text = path.read_text()
    for old, new in swaps:
        if text.count(old) != 1:
            raise ValueError(f'review {path.name}: {old}')
        text = text.replace(old, new)
    scope = {'__name__': 'native-build', '__file__': str(path), **names}
    exec(compile(text, str(path), 'exec'), scope)
    return scope


def fresh(output):
    if ROOT/'out' not in output.parents or output.exists():
        raise ValueError('use a new directory under out/')
    output.parent.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(dir=output.parent)


def wpa(station, output):
    """station: an unpacked build.sh result, as for lease/stage.py."""
    compile_station = recipe(WIFI/'lease/stage.py', [
        ("'leave-producer.inc','supervisor.inc'):\n        shutil.copyfile(folder/name,target/'yudi'/name)",
         "'leave-producer.inc','supervisor.inc','native.inc','scan-abi.h'):\n        shutil.copyfile(folder/name,target/'yudi'/name)")
    ])['compile_station']
    with fresh(output) as d:
        work = Path(d)
        folder = STAGE['rec'](work/'tree')
        elf, _ = compile_station(work, station, folder)
        data = elf.read_bytes()
        if b'yudi-native' not in data or any(w in data for w in (b'allow-once', b'yudi-optin')):
            raise ValueError('not the native station')
        dest = work/'result'
        dest.mkdir()
        for source, name in ((elf, 'wpa_supplicant'), (folder/'link.sh', 'link.sh'), (folder/'lease.sh', 'lease.sh')):
            shutil.copyfile(source, dest/name)
            (dest/name).chmod(0o755)
        record = {p.name: sha(p) for p in dest.iterdir()}
        (dest/'station.json').write_text(json.dumps(dict(schema='yudi-wifi-native-v1', deployed=False, files=record), indent=2, sort_keys=True)+'\n')
        dest.rename(output)
        print('WPA', record['wpa_supplicant'], output)


def gpu_module(module, make):
    """yudi_gpu.ko next to xnu.ko's tree, and that tree changed to use it. make: the recipe's own command and environment."""
    folder = module.parents[1]/'yudi-gpu'
    folder.mkdir()
    for f in ('yudi_gpu.c', 'gpu-ioctl.h', 'gpu-link.h'):
        shutil.copyfile(GPU/f, folder/f)
    shutil.copyfile(GPU.parent/'wire.h', folder/'wire.h')
    for f in ('gpu-link.h', 'wire.h'):
        shutil.copyfile(folder/f, module/f)
    (folder/'Makefile').write_text('obj-m += yudi_gpu.o\nccflags-y += -std=gnu11 -Wno-declaration-after-statement\n')
    subprocess.run(['patch', '-p1', '--batch', '--forward', '--fuzz=0', '--no-backup-if-mismatch', '-i', GPU/'xnu-ko.patch'], cwd=module, check=True)
    command, env = make
    command = [f'M={folder}' if str(a).startswith('M=') else
               f'KCFLAGS=-ffile-prefix-map={folder}=yudi-gpu' if str(a).startswith('KCFLAGS=') else a
               for a in command if not str(a).startswith(('AFLAGS_', 'KBUILD_EXTRA_SYMBOLS='))]
    subprocess.run(command, env=env, check=True)
    return folder/'Module.symvers'


def module_build(folder, gpu=False):
    """leave-pair.py proves the prepared tree against the old headers, then takes
    two from its projection. Give the compiler all three of the channel."""
    old = "    for f in ('leave-slot.h','scan-host.h'):\n        shutil.copyfile(candidate/f,module/f)\n"
    swaps = [(old, old+f"    for f in {CHANNEL!r}:\n        shutil.copyfile(NATIVE/f,module/f)\n")]
    if gpu:
        # The same command for both, the first one's exports go to the second.
        text = (WIFI/'leave-pair.py').read_text()
        first = text.index("    subprocess.run(['make','-j1','-C',kernel,")
        whole = text[first:text.index('env=env,check=True)\n', first)+len('env=env,check=True)\n')]
        command = whole[whole.index('['):whole.rindex(',env=env')]
        swaps.append((whole, f'    symvers.append(GPU_MODULE(module,({command},env)))\n'+whole))
    return recipe(WIFI/'leave-pair.py', swaps, NATIVE=folder, GPU_MODULE=gpu_module)['module_build']


ENTRIES = ('yudi_gpu_attach', 'yudi_gpu_bell', 'yudi_gpu_end', 'yudi_gpu_start')


def without_gpu(abi):
    """What module.py compares, less the four functions and the module they are in."""
    versions, imports, info = abi
    if not set(ENTRIES) <= set(versions) or not {f'U {n}' for n in ENTRIES} <= {' '.join(i.split()) for i in imports}:
        raise ValueError('xnu.ko does not use yudi_gpu.ko')
    row, = (r for r in info if r.startswith(b'depends='))
    names = row[len(b'depends='):].split(b',')
    if b'yudi_gpu' not in names:
        raise ValueError('xnu.ko does not depend on yudi_gpu.ko')
    rest = b'depends='+b','.join(n for n in names if n != b'yudi_gpu')
    return ({k: v for k, v in versions.items() if k not in ENTRIES}, {i for i in imports if i.split()[-1] not in ENTRIES},
            sorted(rest if r == row else r for r in info))


def module(modules, ack, old_symvers, control, output, gpu=False):
    """The arguments of memory/fit/module.py."""
    with fresh(output) as d:
        folder = STAGE['rec'](Path(d)/'tree')
        swaps = [("        result=c['module_build'](", "        result=MODULE_BUILD(")]
        if gpu:
            swaps += [("    b,bi,bm=module_abi(new,work)\n", "    b,bi,bm=WITHOUT_GPU(module_abi(new,work))\n"),
                      ("        shutil.copyfile(result,folder/'xnu.ko')\n",
                       "        shutil.copyfile(result,folder/'xnu.ko')\n        shutil.copyfile(result.parents[2]/'yudi-gpu/yudi_gpu.ko',folder/'yudi_gpu.ko')\n")]
        scope = recipe(WIFI.parent/'memory/fit/module.py', swaps, MODULE_BUILD=module_build(folder, gpu), WITHOUT_GPU=without_gpu)
        scope['build'](modules, ack, old_symvers, control, output)


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    kinds = parser.add_subparsers(dest='kind', required=True)
    one = kinds.add_parser('wpa')
    two = kinds.add_parser('module')
    for name in ('station', 'output'):
        one.add_argument(name, type=Path)
    for name in ('modules', 'ack', 'old_symvers', 'control_module', 'output'):
        two.add_argument(name, type=Path)
    two.add_argument('--gpu', required=True, action='store_true', help='for the native GPU path: xnu.ko that uses yudi_gpu.ko, and that module')
    args = vars(parser.parse_args())
    kind, gpu = globals()[args.pop('kind')], args.pop('gpu', None)
    kind(*(p.absolute() for p in args.values()), **({} if gpu is None else dict(gpu=gpu)))
