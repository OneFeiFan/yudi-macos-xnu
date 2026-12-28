#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Relink only WIFI-8 userspace and xnu.ko against existing WIFI-3 inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]


def check_input(a,b):
    if not a.is_file() or a.read_bytes()!=b.read_bytes():
        raise ValueError('wrong R2 input '+str(a))


def prepare(base,overlay,*inputs):
    parent=ROOT/'out'
    if parent.resolve()!=parent or parent not in base.parents or parent not in overlay.parents:
        raise ValueError('use isolated out/ folders')
    candidate=overlay/HERE.relative_to(ROOT)
    for f in ('leave-slot.h','leave-radio.inc','leave-producer.inc'):
        check_input(candidate/f,HERE/f)
    if base==overlay or any(src in base.parents for src in inputs):
        raise ValueError('overlapping inputs')
    base.mkdir(parents=True,exist_ok=False)
    return candidate


def module_build(base,candidate,modules,kernel):
    trees=list(modules.glob('build.*/xnulinux/xnu-ko/scan-host.h'))
    if len(trees)!=1:
        raise ValueError('need one paired module build')
    tree=trees[0].parents[2]
    for f in ('scan-host.h','scan-slot.h','scan-abi.h'):
        check_input(tree/'xnulinux/xnu-ko'/f,HERE/f)
    # Clone only the 3.9 MiB external module and the prepared WPA objects.
    # Do not reuse a .cmd file or write through an upstream symlink.
    dst=base/'xnulinux'
    shutil.copytree(tree/'xnulinux',dst,ignore=shutil.ignore_patterns(
        '*.o','*.cmd','*.mod','*.mod.c','*.ko','Module.symvers','modules.order'))
    module=dst/'xnu-ko'
    for f in ('leave-slot.h','scan-host.h'):
        shutil.copyfile(candidate/f,module/f)
    subprocess.run(['patch','-p1','--batch','--forward','--fuzz=0','--no-backup-if-mismatch',
                    '-i',HERE/'after-disk.patch'],cwd=module,check=True)
    symvers=[tree/'graphics'/f/'Module.symvers' for f in ('host','scanout-provider/yudi-scanout')]
    env=dict(os.environ,PATH=os.environ.get('LLVM14_BIN','/usr/lib/llvm-14/bin')+':'+os.environ['PATH'])
    # Keep DWARF and __FILE__ independent of the disposable projection name.
    # LLVM 14's assembler ignores the map. Omit DWARF solely for world.S.
    mapping=f'-ffile-prefix-map={module}=xnulinux/xnu-ko'
    subprocess.run(['make','-j1','-C',kernel,'ARCH=arm64','LLVM=1','LLVM_IAS=1',
                    'CROSS_COMPILE=aarch64-linux-gnu-','CLANG_TRIPLE=aarch64-linux-gnu-',
                    'M='+str(module),'CC=clang','AS=clang','GCC_TOOLCHAIN=/','ccflags-remove-y=',
                    'KCFLAGS=-Wno-unused-but-set-variable '+mapping,'AFLAGS_world.o=-g0',
                    'KBUILD_EXTRA_SYMBOLS='+' '.join(map(str,symvers)),'modules'],env=env,check=True)
    return module/'xnu.ko'


def station_build(base,candidate,station):
    provider=station/'wpa/wpa_supplicant'
    for f in ('scan-run.inc','scan.c','scan.h','scan-abi.h'):
        check_input(provider/'yudi'/f,HERE/f)
    check_input(provider/'.config', HERE/'wpa.config')
    wpa=base/'wpa/wpa_supplicant'
    shutil.copytree(station/'wpa',wpa.parent,ignore=shutil.ignore_patterns('main.o','*.d'))
    for f in ('leave-slot.h','leave-radio.inc','leave-producer.inc','scan-run.inc'):
        shutil.copyfile(candidate/f,wpa/'yudi'/f)
    include=station/'sys/usr/include'
    lib=station/'sys/usr/lib/aarch64-linux-gnu'
    env=dict(os.environ,PKG_CONFIG_LIBDIR=str(lib/'pkgconfig'),PKG_CONFIG_SYSROOT_DIR=str(station/'sys'),
             CFLAGS=f'-O2 -fPIE -fstack-protector-strong -D_FORTIFY_SOURCE=2 -I{include}/aarch64-linux-gnu -I{include} -I{include}/libnl3',
             LDFLAGS=f'-L{station}/link -Wl,-rpath-link,{station}/network -L{lib} -Wl,-rpath-link,{lib} -Wl,-z,now,-z,relro -pie')
    subprocess.run(['make','-j1','-C',wpa,'CC=aarch64-linux-gnu-gcc','wpa_supplicant'],env=env,check=True)
    return wpa/'wpa_supplicant',env


def build(base,overlay,station,modules,kernel):
    candidate=prepare(base,overlay,station,modules)
    module=module_build(base,candidate,modules,kernel)
    wpa,_=station_build(base,candidate,station)
    for f in (module,wpa):
        arch=subprocess.check_output(['readelf','-h',f],text=True)
        if 'AArch64' not in arch:
            raise ValueError('wrong ABI')
        print('WIFI-8 AArch64', hashlib.sha256(f.read_bytes()).hexdigest(), f.name)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    for k in ('output','overlay','station','modules','kernel'):
        p.add_argument(k,type=Path)
    a=p.parse_args()
    build(*(f.resolve() for f in vars(a).values()))
