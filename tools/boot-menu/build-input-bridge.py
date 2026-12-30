#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link the pen bridge against the isolated SDK or a local runtime archive."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import subprocess as sp
import tarfile
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
BRIDGE = ROOT/'source/graphics/display-bridge'
COMMON = ROOT/'vendor/anland/common'
WIRE = ROOT/'source/xnulinux/kexts/XnuInput/YudiPenWire.h'
CHECK = Path(__file__).resolve().with_name('check-runtime.py')
ANLAND = 'c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d'
CC = 'aarch64-linux-gnu-gcc'
HOST = 'yudi-host-runtime-linux-arm64.tar.gz'
LOADER = 'ld-linux-aarch64.so.1'
ORIGINAL = 'bin/display-bridge'
DIRECT = {'libdisplay_producer.so', 'libvulkan.so.1', 'libc.so.6', LOADER}
LIBS = DIRECT | {'libm.so.6', 'libpipewire-0.3.so.0'}
FORBIDDEN = {'pread', 'pread64', 'vkMapMemory', 'vkCmdCopyBufferToImage'}
REQUIRED = {'vkQueueSubmit', 'vkCmdBlitImage', 'anland_device_poll_input', 'write'}
ENV = dict(os.environ, LC_ALL='C', GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='file',
           GIT_TERMINAL_PROMPT='0', GIT_NO_REPLACE_OBJECTS='1')
for key in ('CPATH', 'C_INCLUDE_PATH', 'LIBRARY_PATH', 'GCC_EXEC_PREFIX', 'COMPILER_PATH',
            'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE'):
    ENV.pop(key, None)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(*args, cwd=None):
    return sp.check_output(args, env=ENV, cwd=cwd, text=True)


def runtime(kit, work):
    """Read only the regular files in the bridge dependency closure."""
    # A source build supplies just the six ARM64 libraries. The deployed
    # DT_NEEDED set is part of DIRECT, so no old executable is needed.
    manifest = kit/'bridge-sdk.sha256'
    if manifest.exists() or manifest.is_symlink():
        require(manifest.is_file() and not manifest.is_symlink(), 'invalid bridge SDK manifest')
        lib = kit/'lib'
        require(lib.is_dir() and not lib.is_symlink(), 'invalid bridge SDK directory')
        require({p.name for p in lib.iterdir()} == LIBS, 'unexpected bridge SDK file set')
        raw = manifest.read_bytes()
        contents = {}
        for n in sorted(LIBS):
            path = lib/n
            require(not path.is_symlink() and path.is_file(), 'invalid library: '+n)
            contents[n] = path.read_bytes()
        expected = [hashlib.sha256(data).hexdigest()+'  lib/'+n for n, data in contents.items()]
        require(raw.decode().splitlines() == expected, 'incomplete bridge SDK or changed library')
        (work/'lib').mkdir()
        for n, data in contents.items():
            (work/'lib'/n).write_bytes(data)
        (work/'bridge-sdk.sha256').write_bytes(raw)
        return hashlib.sha256(raw).hexdigest()
    archive = kit/'host'/HOST
    digest = sha(archive)
    for folder, name in ((kit, 'host/'+HOST), (kit/'host', HOST)):
        sums = (folder/'SHA256SUMS').read_text().splitlines()
        hits = [s.split()[0] for s in sums if len(s.split()) == 2
                and s.split()[1] in (name, './'+name)]
        require(hits == [digest], 'missing or mismatched kit checksum: '+name)
    expected = {ORIGINAL} | {'lib/'+lib for lib in LIBS}
    found = set()
    with tarfile.open(archive, 'r|gz') as tar:
        for member in tar:
            name = member.name.removeprefix('./')
            if name not in expected:
                continue
            require(member.isfile() and name not in found and 0 < member.size <= 16*1024**2,
                    'invalid or repeated runtime member: '+name)
            path = work/name
            path.parent.mkdir(exist_ok=True)
            path.write_bytes(tar.extractfile(member).read())
            found.add(name)
    require(expected == found, 'missing runtime files: '+str(sorted(expected-found)))
    return digest


def anland_headers(repo, work):
    for rel, dest in (('libdisplay_producer/anland_device.h', BRIDGE/'anland_device.h'),
                      ('common/protocol.h', COMMON/'protocol.h'),
                      ('libdisplay_producer/anland_tablet.h', work/'anland_tablet.h')):
        data = sp.check_output(['git', '-C', repo, 'cat-file', 'blob', ANLAND+':'+rel], env=ENV)
        if dest.parent == work:
            dest.write_bytes(data)
        else:
            require(dest.read_bytes() == data, 'header disagrees with Anland '+ANLAND+': '+rel)
    return sha(work/'anland_tablet.h')


def readelf(path, *options):
    return run('readelf', '-W', *options, path)


def dependencies(path):
    info = readelf(path, '-h', '-l', '-d')
    require('ELF64' in info and 'little endian' in info and 'AArch64' in info
            and re.search(r'Type:\s+DYN\b', info), 'wrong ARM64 ELF: '+path.name)
    if path.name == 'display-bridge':
        require('interpreter: /lib/'+LOADER+']' in info and 'RPATH' not in info and
                'RUNPATH' not in info, 'wrong loader or embedded library path')
    return set(re.findall(r'\(NEEDED\).*?\[(.*?)\]', info))


def verify_bridge(needed, imports, image):
    require(needed == DIRECT, 'unexpected NEEDED: '+str(sorted(needed)))
    names = {symbol.partition('@')[0] for symbol in imports}
    require(not names & FORBIDDEN, 'CPU frame path: '+str(sorted(names & FORBIDDEN)))
    require(names >= REQUIRED, 'missing bridge calls: '+str(sorted(REQUIRED-names)))
    # All three diagnostic paths must survive section GC in the linked executable.
    for suffix in (b'', b' refresh', b' disconnect'):
        require(b'input_in pen'+suffix+b'\0' in image, 'missing live pen path: '+repr(suffix))


def verify_abi(work, binary):
    symbols = runpy.run_path(str(CHECK))['symbols']
    paths = {lib: work/'lib'/lib for lib in LIBS}
    paths[binary.name] = binary
    needed = dependencies(binary)
    baseline = DIRECT if (work/'bridge-sdk.sha256').is_file() else dependencies(work/ORIGINAL)
    require(needed == baseline, 'direct dependencies changed from original')
    tables = {name: symbols(path) for name, path in paths.items()}
    verify_bridge(needed, tables[binary.name][0], binary.read_bytes())
    for lib in LIBS:
        require(dependencies(paths[lib]) <= LIBS, 'unknown runtime dependency: '+lib)
    required = set.union(*(i for i, _ in tables.values()))
    provided = set.union(*(e for _, e in tables.values()))
    missing = sorted(required-provided)
    require(not missing, 'unresolved strong symbols: '+str(missing[:10]))
    # GLIBC_2.17 exists on more than one DSO. Check each versioned import
    # against the provider named by DT_VERNEED, not just the global union.
    for name, path in paths.items():
        versions = {}
        info = readelf(path, '--version-info').partition('Version needs section')[2]
        provider = None
        for line in info.splitlines():
            if 'File:' in line:
                provider = line.split('File:')[1].split()[0]
            if 'Name:' in line:
                versions[int(line.split('Version:')[1])] = provider
        for line in readelf(path, '--dyn-syms').splitlines():
            fields = line.split()
            if len(fields) < 8 or fields[6] != 'UND' or fields[4] == 'WEAK' or '@' not in fields[7]:
                continue
            provider = versions[int(fields[8].strip('()'))]
            require(provider in LIBS and fields[7] in tables[provider][1],
                    f'{name}: {fields[7]} not exported by {provider}')
    return {'needed': sorted(needed), 'strong_imports': len(tables[binary.name][0]),
            'versions': sorted({x.split('@')[1] for x in tables[binary.name][0] if '@' in x}),
            'closure_strong_imports': len(required)}


def compile_bridge(work, vulkan, binary):
    # Isolate Vulkan headers from the host's other system headers.
    for folder in ('vulkan', 'vk_video'):
        if (vulkan/folder).is_dir():
            (work/folder).symlink_to(vulkan/folder, target_is_directory=True)
    (work/'abi.h').write_text('''#include "anland_device.h"
#include "YudiPenWire.h"
_Static_assert(sizeof(anland_device_input_t)==20 &&
    ANLAND_DEVICE_IN_TABLET_TOOL==13 && ANLAND_DEVICE_IN_TABLET_POSITION==14 &&
    ANLAND_DEVICE_IN_TABLET_TILT==15 && ANLAND_DEVICE_IN_TABLET_FRAME==16,
    "Anland tablet ABI changed");
_Static_assert(sizeof(struct yudi_pen_record)==8 && YUDI_PEN_TYPE==0x5950 &&
    YUDI_PEN_PART_SHIFT==14, "input_in pen ABI changed");
''')
    flags = ['-O2', '-pthread', '-ffunction-sections', '-fPIE', '-DYUDI_REC_PEN=1',
             '-I', BRIDGE, '-I', COMMON, '-I', WIRE.parent, '-I.', '-ffile-prefix-map='+str(ROOT)+'=.']
    inputs = {Path(__file__).resolve(), CHECK}
    headers = set()
    objects = []
    for source in ('mac-anland-fixed-shared', 'display_gpu'):
        obj = source+'.o'
        run(CC, *flags, *(['-include', 'abi.h'] if not objects else []),
            '-MMD', '-c', BRIDGE/(source+'.c'), '-o', obj, cwd=work)
        objects.append(obj)
        dep = (work/(source+'.d')).read_text().replace('\\\n', ' ').split(':', 1)[1]
        for word in dep.split():
            path = (work/word).resolve()
            if path.is_relative_to(vulkan):
                headers.add(path)
            elif path not in (work/'anland_tablet.h', work/'abi.h'):
                inputs.add(path)
    require({BRIDGE/'bridge-pen.h', COMMON/'protocol.h', WIRE} <= inputs and
            vulkan/'vulkan/vulkan_core.h' in headers, 'missing pen or Vulkan headers')
    trace = run(CC, '-pie', '-pthread', *objects, '-Llib',
                '-Wl,-t,--gc-sections,-z,defs,--as-needed,-rpath-link,lib',
                '-l:libdisplay_producer.so', '-l:libvulkan.so.1', '-l:libm.so.6',
                '-l:libc.so.6', '-l:'+LOADER, '-o', binary, cwd=work)
    for lib in DIRECT:
        require('lib/'+lib in trace.splitlines(), 'link did not use kit library: '+lib)
    binary.chmod(0o755)
    return {'inputs': {str(p.relative_to(ROOT)): sha(p) for p in sorted(inputs)},
            'vulkan_headers': {str(p.relative_to(vulkan)): sha(p) for p in sorted(headers)}}


def build(kit, repo, vulkan, out):
    require(not out.exists() and not out.is_symlink() and not out.is_relative_to(kit),
            'choose a fresh output outside the kit')
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix='.pen-link-') as tmp:
        work = Path(tmp)
        result = work/'result'
        result.mkdir()
        binary = result/'display-bridge'
        meta = {'schema': 1, 'pen': True, 'anland_commit': ANLAND,
                'anland_tablet_sha256': anland_headers(repo, work),
                'protocol': {'tablet_events': [13, 14, 15, 16], 'record_bytes': 8,
                             'records_per_sample': 3, 'type': 0x5950},
                'cc': run(CC, '-dumpfullversion').strip(), 'runtime_sha256': runtime(kit, work)}
        meta['original_sha256'] = None if (work/'bridge-sdk.sha256').exists() else sha(work/ORIGINAL)
        meta['libs'] = {'lib/'+f: sha(work/'lib'/f) for f in sorted(LIBS)}
        meta.update(compile_bridge(work, vulkan, binary))
        meta.update(verify_abi(work, binary))
        meta['bridge_sha256'] = sha(binary)
        if meta['original_sha256'] is not None:
            require(meta['bridge_sha256'] != meta['original_sha256'], 'unchanged original bridge')
        (result/'bridge.json').write_text(json.dumps(meta, indent=2, sort_keys=True)+'\n')
        result.rename(out)
        print('pen bridge', meta['bridge_sha256'], 'verified ARM64 link; no deployment')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    for name in ('kit', 'anland_repo', 'vulkan_include', 'out'):
        ap.add_argument(name, type=Path)
    args = ap.parse_args()
    build(args.kit.resolve(), args.anland_repo.resolve(), args.vulkan_include.resolve(),
          args.out.parent.resolve()/args.out.name)
