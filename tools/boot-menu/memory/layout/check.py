#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Isolated AArch64 translation-unit check, never link or load a kernel module."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess as sp
import tempfile

PROJ = runpy.run_path(str(Path(__file__).with_name('project.py')))
LLVM = Path('/usr/lib/llvm-14/bin')


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def check(kernel, modules, dest):
    out = PROJ['EXT']['OUT'].resolve()
    if any(not p.is_relative_to(out) for p in (kernel,modules,dest)) or dest.exists():
        raise ValueError('use existing kernel and module inputs and a fresh output below out/')
    source, = modules.glob('build.*/xnulinux/xnu-ko/xnu_main.c')
    linux = (kernel/'source').resolve()
    if (not linux.is_relative_to(out) or
        digest(source.with_name('fki_extents.h')) != digest(PROJ['EXT']['TAIL']['HEADER'])):
        raise ValueError('unpaired input')
    versions = {}
    for line in (kernel/'Module.symvers').read_text().splitlines():
        crc,name,obj,kind,*_ = line.split()
        if name in ('alloc_pages_exact','free_pages_exact'):
            if obj!='vmlinux' or kind!='EXPORT_SYMBOL':
                raise ValueError('unsuitable host ABI')
            versions[name] = crc
    if versions != {'alloc_pages_exact':'0x5fc72f0e','free_pages_exact':'0xeb44339a'}:
        raise ValueError('unsupported host exports')
    with tempfile.TemporaryDirectory(dir=dest.parent) as d:
        root = Path(d)
        PROJ['EXT']['project'](root/'control')
        meta = PROJ['project'](root/'layout')
        clang = LLVM/'clang'
        builtin = sp.check_output([clang,'-print-resource-dir'],text=True).strip()
        args = [clang,'--target=aarch64-linux-gnu','-nostdinc','-isystem',builtin+'/include']
        for tree,path in [(linux,'arch/arm64/include'),(kernel,'arch/arm64/include/generated'),
                          (linux,'include'),(kernel,'include'),(linux,'arch/arm64/include/uapi'),
                          (kernel,'arch/arm64/include/generated/uapi'),(linux,'include/uapi'),
                          (kernel,'include/generated/uapi')]:
            args.extend(['-I', tree/path])
        args.extend(['-include',linux/'include/linux/kconfig.h',
                     '-include',linux/'include/linux/compiler_types.h','-D__KERNEL__','-DMODULE',
                     '-DKBUILD_BASENAME="xnu_main"', '-DKBUILD_MODNAME="xnu"',
                     '-D__KBUILD_MODNAME=kmod_xnu','-DCONFIG_CC_HAS_K_CONSTRAINT=1',
                     '-DARM64_ASM_ARCH="armv8.5-a"','-Wa,-march=armv8.5-a','-mbranch-protection=pac-ret+leaf+bti',
                     '-DKASAN_SHADOW_SCALE_SHIFT=','-std=gnu11','-O2','-ffixed-x18',
                     '-mgeneral-regs-only','-ffreestanding','-fno-strict-aliasing','-fno-PIE',
                     '-Wframe-larger-than=2048','-fstack-usage','-Werror','-Wall','-Wno-unused-but-set-variable',
                     '-Wno-pointer-sign','-Wno-sign-compare','-Wno-unused-const-variable','-Wno-format','-Wno-unused-function',
                     '-fno-omit-frame-pointer','-fstack-protector-strong','-fno-optimize-sibling-calls',
                     '-ftrivial-auto-var-init=zero','-enable-trivial-auto-var-init-zero-knowing-it-will-be-removed-from-clang'])
        result = dict(header=meta, source_sha256=digest(source), config=digest(kernel/'.config'),
                      kernel_abi=digest(kernel/'Module.symvers'), checked_exports=versions)
        symbols = {}
        for v in ('control','layout'):
            obj=root/(v+'.o')
            overlay=root/(v+'.json')
            overlay.write_text(json.dumps({'version':0,'roots':[dict(type='file',
                name=str(source.with_name('fki_extents.h')), **{'external-contents':str(root/v/'fki_extents.h')})]}))
            sp.run([*args,'-ivfsoverlay',overlay,'-c',source,'-o',obj],cwd=root,check=True)
            if (b'YUDI_FKI_LAYOUT1 stop=' in obj.read_bytes()) != (v=='layout'):
                raise ValueError('missing projection')
            symbols[v] = set(line.split()[-1] for line in sp.check_output([LLVM/'llvm-nm','-u',obj],
                                                                      text=True).splitlines() if line)
            stack = {line.split('\t')[0].split(':')[-1]:int(line.split('\t')[1])
                     for line in obj.with_suffix('.su').read_text().splitlines()}
            result[v] = dict(max_frame=max(stack.values()), frames={k:n for k,n in stack.items()
                             if 'yudi_' in k or 'run_m2b' in k or 'init_module' in k})
        if symbols['layout'] - symbols['control'] != set(versions) or symbols['control']-symbols['layout']:
            raise ValueError('unexpected translated object ABI delta '+repr(symbols['layout']^symbols['control']))
        dest.mkdir()
        (dest/'check.json').write_text(json.dumps(result,indent=2)+'\n')
        print(json.dumps(result))


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for item in ('kernel','modules','output'):
        cli.add_argument(item,type=Path)
    args = cli.parse_args()
    check(args.kernel.resolve(),args.modules.resolve(),args.output.resolve())
