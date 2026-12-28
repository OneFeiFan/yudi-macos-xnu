#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link a separate, disabled-until-selected B13 audio bridge and REC USB sink."""
import argparse
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import runpy
from shutil import copy2
import subprocess as sp
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
NATIVE = HERE.parent.relative_to(ROOT)
BRIDGE = Path('source/graphics/display-bridge')
COMPILER = ROOT/'tools/boot-menu/build-input-bridge.py'
COMMON = ROOT/'vendor/anland/common'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def stage(tree):
    """Patch disposable copies only, preserving all project-relative includes."""
    sources = [COMPILER,COMPILER.with_name('check-runtime.py'),HERE/'build.py',HERE/'arc.patch',
               COMMON/'protocol.h',COMMON/'socket_utils.h',COMMON/'socket_utils.c',
               ROOT/'source/xnulinux/kexts/XnuInput/YudiPenWire.h']
    copies = list((ROOT/BRIDGE).glob('*.h')) + [ROOT/BRIDGE/n for n in ('display_gpu.c','mac-anland-fixed-shared.c')]
    copies += list(HERE.parent.glob('*.h')) + [HERE.parent/'native.c',HERE.parent/'build.sh']
    copies += list(HERE.glob('arc-*.h'))
    for src in copies:
        target = tree/src.relative_to(ROOT)
        target.parent.mkdir(parents=True, exist_ok=True)
        copy2(src,target)
    if 'anland_device_set_pre_release_cb' in (ROOT/BRIDGE/'mac-anland-fixed-shared.c').read_text():
        raise ValueError('Anland callback slot already in use')
    (tree/'source/xnulinux').symlink_to(ROOT/'source/xnulinux', target_is_directory=True)
    (tree/'vendor').symlink_to(ROOT/'vendor', target_is_directory=True)
    with (HERE/'arc.patch').open('rb') as patch:
        sp.run(['patch','--batch','--forward','-s','-p1','-F0'],stdin=patch,cwd=tree,check=True)
    inputs = {str(p.relative_to(ROOT)):digest(p) for p in sources+copies}
    patched = {str(p.relative_to(ROOT)):digest(tree/p.relative_to(ROOT)) for p in copies
               if digest(tree/p.relative_to(ROOT)) != digest(p)}
    return inputs, patched


def build(kit, repo, vulkan, output, check_accessibility=False):
    if ROOT/'out' not in output.parents or output.exists() or output.is_relative_to(kit):
        raise ValueError('use a fresh directory under out/, outside the kit')
    output.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        result=work/'result'
        result.mkdir(mode=0o700)
        inputs,patched=stage(work)
        # Isolate the path binding in a private module instance. All compiler
        # flags, ABI checks, pinned headers and library closure stay unchanged.
        spec=importlib.util.spec_from_file_location('arc_b13',COMPILER)
        b=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(b)
        b.BRIDGE=work/BRIDGE
        binary=result/'display-bridge'
        metadata=dict(stage='offline ARC, not installable',anland=b.ANLAND,
                      tablet=b.anland_headers(repo,work),runtime=b.runtime(kit,work),
                      original=digest(work/b.ORIGINAL),inputs=inputs,patched=patched,
                      libs={n:digest(work/'lib'/n) for n in sorted(b.LIBS)})
        compiled=b.compile_bridge(work,vulkan,binary)
        for name,sha in compiled['inputs'].items():
            path=ROOT/name
            key=str(path.relative_to(work)) if path.is_relative_to(work) else name
            b.require(patched.get(key,inputs.get(key)) == sha, 'unrecorded compiler input '+key)
        metadata.update(vulkan_headers=compiled['vulkan_headers'],abi=b.verify_abi(work,binary))
        symbols=runpy.run_path(str(b.CHECK))['symbols'](binary)[0]
        imports={'anland_device_audio_fd','anland_device_set_pre_release_cb','poll','pthread_create',
                 'pthread_join','eventfd','mmap','munmap','recvmsg','sendmsg','shutdown'}
        b.require(imports <= {s.partition('@')[0] for s in symbols},'missing live audio or release path')
        env=dict(b.ENV,YUDI_REC_KEYBOARD='1',YUDI_REC_PEN='1',YUDI_REC_AUDIO='1',
                 YUDI_REC_ACCESSIBILITY='0')
        sp.run(['bash',work/NATIVE/'build.sh',work/'sink'],check=True,cwd=work,env=env,stdout=sp.DEVNULL)
        native=result/'yudi-native-display'
        copy2(work/'sink'/native.name,native)
        for path,checks in ((binary,('YUDI_REC_ARC','/dev/xnu-shm')),
                            (native,('YUDI_REC_ARC','YUDI_REC_MUTE','YUDI_REC_PLAYBACK','USB-Audio'))):
            data=path.read_bytes()
            b.require(all(s.encode()+b'\0' in data for s in checks), 'missing audio gate: '+path.name)
        marker=b'YUDI_REC_ACCESSIBILITY=1'
        b.require(marker not in native.read_bytes(), 'unexpected accessibility default')
        if check_accessibility:
            # Separate opt-in compatibility probe only. No replacement of the
            # standard output and no dependency on the calling shell's flags.
            extra=result/'optional'
            sp.run(['bash',work/NATIVE/'build.sh',extra],check=True,cwd=work,stdout=sp.DEVNULL,
                   env=dict(env,YUDI_REC_ACCESSIBILITY='1'))
            alternate=extra/native.name
            data=alternate.read_bytes()
            b.require(marker in data and b'YUDI_REC_ARC' in data and b'YUDI_REC_MUTE' in data,
                      'missing optional accessibility or ARC branch')
            metadata['accessibility_check']={'path':'optional/'+native.name,'sha256':digest(alternate)}
        metadata.update(artifacts={p.name:digest(p) for p in (binary,native)},audio_imports=sorted(imports),
                        compiler=b.run(b.CC,'-dumpfullversion').strip(),native_flags=['KEYBOARD','PEN','AUDIO'])
        b.require(all(digest(ROOT/p)==sha for p,sha in inputs.items()),'source changed during build')
        (result/'arc.json').write_text(json.dumps(metadata,sort_keys=True,indent=2)+'\n')
        result.rename(output)
        print('ARC experimental pair',metadata['artifacts'],'no install')


if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','anland','vulkan','output'):
        ap.add_argument(name,type=Path)
    ap.add_argument('--check-accessibility',action='store_true',
                    help='also compile a separate optional REC accessibility executable')
    args=ap.parse_args()
    build(args.kit.resolve(),args.anland.resolve(),args.vulkan.resolve(),args.output.resolve(),args.check_accessibility)
