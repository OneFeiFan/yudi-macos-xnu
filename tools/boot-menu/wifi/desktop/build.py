#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Cross-link the optional foreground macOS companion without installing it."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
WHY="CoreWLAN 需要位置权限才能区分同名接入点。本工具不读取坐标。"
NAME="YudiWiFiConfirm"


def build(sdk,out):
    if ROOT/'out' not in out.parents or out.exists() or out.is_symlink():
        raise ValueError("use a new directory in out/")
    sdk_info=plistlib.loads((sdk/'SDKSettings.plist').read_bytes())
    if sdk_info['Version']!='26.1':
        raise ValueError("build with MacOSX26.1.sdk")
    compiler=shutil.which('clang-21')
    linker=shutil.which('ld64.lld-21')
    nm=shutil.which('llvm-nm-21')
    if not compiler or not linker or not nm:
        raise SystemExit('need clang, ld64.lld and llvm-nm 21')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tree=Path(tmp)/'built'
        app=tree/(NAME+'.app')/'Contents'
        exe=app/'MacOS'/NAME
        exe.parent.mkdir(parents=True)
        options=['-target','arm64-apple-macos14','-O2','-Wall','-Wextra','-Werror',
                 '-fobjc-arc','-fblocks','-Wl,-platform_version,macos,14.0,26.1']
        libraries=['AppKit','Foundation','IOKit','CoreWLAN','CoreLocation']
        args=[compiler,*options,'-isysroot',sdk,'--ld-path='+linker,HERE/'Choice.m']
        for lib in libraries:
            args.extend(['-framework',lib])
        subprocess.run([*args,'-o',exe],check=True,timeout=60)
        symbols=subprocess.check_output([nm,'-u',exe],text=True,timeout=5)
        image=exe.read_bytes()
        if image[:8]!=bytes.fromhex('cffaedfe0c000001'):
            raise ValueError('not an arm64 Mach-O')
        for symbol in ('_IORegistryEntryCreateCFProperty','_IORegistryEntrySetCFProperty',
                       '_IOServiceGetMatchingServices','_OBJC_CLASS_$_CWWiFiClient'):
            if symbol not in symbols:
                raise ValueError('missing client import '+symbol)
        if b'cachedScanResults\0' not in image or any(x in image for x in (
                b'associateTo',b'scanForNetworks',b'scanForNetworksWith',b'disassociate\0',
                b'startUpdatingLocation\0',b'requestLocation\0')):
            raise ValueError('unexpected client operation')
        info=dict(CFBundleExecutable=NAME,CFBundleName=NAME,
                  CFBundleIdentifier='org.yudi.experimental.wifi-confirm',
                  CFBundleDisplayName="确认 Wi-Fi 请求",CFBundlePackageType="APPL",
                  CFBundleVersion="1",CFBundleShortVersionString="0.1",
                  LSMinimumSystemVersion="14.0",NSHighResolutionCapable=True,
                  NSLocationUsageDescription=WHY,NSLocationWhenInUseUsageDescription=WHY)
        blob=plistlib.dumps(info)
        (app/'Info.plist').write_bytes(blob)
        result=dict(stage='AppKit foreground confirmation, not launched',
                    executable=sha256(image).hexdigest(),plist=sha256(blob).hexdigest(),
                    sdk=sdk_info['Version'],options=options,frameworks=libraries,
                    source={n:sha256((HERE/n).read_bytes()).hexdigest() for n in (
                        'build.py','Choice.m','decision.h','candidate.h')})
        (tree/'build.json').write_text(json.dumps(result,indent=2,sort_keys=True)+'\n')
        (tree/'imports.txt').write_text(symbols)
        tree.rename(out)
        print(NAME,'arm64',result['executable'])


if __name__=='__main__':
    a=argparse.ArgumentParser(description=__doc__)
    a.add_argument('sdk',type=Path)
    a.add_argument('out',type=Path)
    p=a.parse_args()
    build(p.sdk.resolve(),p.out.resolve())
