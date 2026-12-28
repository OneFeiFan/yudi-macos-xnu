#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Inspect an Xcode-built playback-only bundle. Never load, install or enable it."""
import argparse
import json
import os
from pathlib import Path
import plistlib
import re
import runpy
import subprocess as sp
import sys
import tarfile
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE/'build.py'))
ROOT, digest = BUILD['ROOT'], BUILD['digest']
FACTORY = '7B0C2A61-52E4-4C0D-9A3B-6E1F5D8C9A10'
SHM = {
    'XnuShm.json':'2a4362b4362e946614495609fb7a41831527aa9e993108283420c1d525bfbdf0',
    'XnuShm.cpp':'c73db079a71aac4e22dbea7813cbf1528d52ab6f7b9245f5ffac19db3f5faaaa',
}
LICENSES = {
    'LICENSE':'1e9c53b9a444a0dc6e11f5c6c0039f5b7e3783130020c7deea610fbd0ff3901e',
    'LICENSES/GPL-2.0-only.txt':'aaf135472f81c5b4a0dca9367e5bb5e9750032b5bebe5442b36e4c0a47430df3',
    'LICENSES/MIT.txt':'b05785f9f18e6716bab63424b11454513b9943a222595b70411009202fc592b5',
}
BINARY = 'XnuAudio.driver/Contents/MacOS/XnuAudio'
PLIST = 'XnuAudio.driver/Contents/Info.plist'
CORE = '/System/Library/Frameworks/CoreAudio.framework/Versions/A/CoreAudio'
DEPS = {'/usr/lib/libSystem.B.dylib',
        '/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation',
        '/System/Library/Frameworks/IOKit.framework/Versions/A/IOKit'}
REQUIRED = {'_IOServiceGetMatchingService', '_IOServiceMatching', '_IOServiceOpen', '_IOObjectRelease',
            '_IOConnectMapMemory64', '_IOConnectUnmapMemory64', '_IOServiceClose', '_mach_absolute_time',
            '_mach_timebase_info', '_pthread_mutex_trylock', '_CFEqual'}


def require(ok, why):
    if not ok:
        raise ValueError(why)


def registration(info, personality):
    require(info['CFBundlePackageType'] == 'BNDL' and info['CFBundleExecutable'] == 'XnuAudio'
            and info['CFBundleIdentifier'] == 'org.xnulinux.XnuAudio'
            and info['CFBundleSupportedPlatforms'] == ['MacOSX'], 'unexpected bundle identity')
    require(info['CFPlugInTypes'] == {BUILD['TYPE']:[FACTORY]} and
            info['CFPlugInFactories'] == {FACTORY:'XnuAudio_Create'}, 'unexpected HAL factory')
    conditions = {'IOService Matching':[{'IOProviderClass':'XnuShm'}]}
    require({k:v for k,v in info.items() if k.startswith('AudioServerPlugIn_')} == {
        'AudioServerPlugIn_LoadingConditions':conditions,
        'AudioServerPlugIn_IOKitUserClients':['XnuShmUserClient']}, 'unexpected HAL service or privileges')
    require(personality == dict(CFBundleIdentifier='org.xnulinux.driver.XnuShm',
            IOClass='XnuShm', IOProviderClass='IOResources', IOResourceMatch='IOKit',
            IOMatchCategory='XnuShm'), 'unexpected XnuShm personality')


def source_pair(upstream, work):
    sound = upstream/'tools/hosted/xnu-sound'
    record = BUILD['stage'](sound, work)
    for path, sha in LICENSES.items():
        require(digest(upstream/path) == sha, 'changed upstream notice: '+path)
    for path, sha in SHM.items():
        data = (upstream/'kexts/XnuShm'/path).read_bytes()
        (work/path).write_bytes(data)
        require(digest(work/path) == sha, 'unknown XnuShm input: '+path)
    owner = HERE.parent/'audio-owner'
    with (owner/'XnuShm.patch').open('rb') as f:
        sp.run(['patch','-s','-p1','-F0'], cwd=work, stdin=f, check=True)
    code = (work/'XnuShm.cpp').read_text()
    require('setProperty("IOUserClientClass", "XnuShmUserClient")' in code
            and 'uid != 0 && uid != 202' in code and 'ra_query(&area)' in code,
            'unmatched shared memory client')
    personality = json.loads((work/'XnuShm.json').read_bytes())['personalities']['XnuShm']
    registration(plistlib.loads((work/'Info.plist').read_bytes()), personality)
    paths = [owner/x for x in ('XnuShm.patch','audio-abi.h','audio-host.h','audio-host.patch','audio-state.h')]
    paths += [HERE.parent/x for x in ('audio-clock.h','audio-source.h','audio-output.h','audio-playback.h')]
    pair = dict(scope='source identity only, no loaded KC or host attestation', upstream=SHM,
                guest_patched=digest(work/'XnuShm.cpp'), service=personality,
                local={str(p.relative_to(ROOT)):digest(p) for p in paths})
    return record, pair


def inspect_bindings(libs, exports, imports):
    # XnuAudio uses the CoreAudio plug-in ABI, with no client HAL calls. A
    # linker can legally omit that framework when no symbol is referenced.
    require(set(libs) in (DEPS, DEPS | {CORE}) and len(libs) == len(set(libs)),
            'unexpected dynamic dependency')
    require(exports == ['_XnuAudio_Create'], 'missing or unexpected public symbol')
    require(REQUIRED <= set(imports), 'missing HAL transport imports')


def inspect(linked, expected):
    files = list(linked.rglob('*'))
    require(not any(f.is_symlink() for f in files) and
            {str(f.relative_to(linked)) for f in files if not f.is_dir()} == {BINARY, PLIST, 'hal.json'},
            'unexpected package contents')
    artifact = linked/BINARY
    BUILD['check_arch'](artifact, 8)
    require(os.access(artifact, os.X_OK), 'missing executable permission')
    record = json.loads((linked/'hal.json').read_bytes())
    require(record['stage'] == 'arm64e bundle, not installed' and
            all(record[key] == val for key,val in expected.items()) and
            digest(artifact) == record['artifact'] and digest(linked/PLIST) == expected['plist'],
            'bundle does not match staged sources')
    def xcrun(*cmd):
        return sp.check_output(['xcrun', *cmd, artifact], text=True)
    libs = [line.strip().split(' (compatibility version',1)[0]
            for line in xcrun('otool','-L').splitlines()[1:] if line.strip()]
    exports = xcrun('nm','-gjU').split()
    imports = xcrun('nm','-uj').split()
    inspect_bindings(libs, exports, imports)
    require(sorted(set(imports)) == record['imports'], 'changed import table')
    return dict(architecture='arm64e', filetype='MH_BUNDLE', dependencies=libs,
                exports=exports, binary=record['artifact'], sdk=record['sdk'])


def archive(dest, files):
    """Allowlist only. Keep mode bits across upload and verify archived bytes."""
    with tarfile.open(dest, 'x:gz') as tar:
        for name, src in files.items():
            require(src.is_file() and not src.is_symlink(), 'invalid input '+name)
            tar.add(src, arcname=name, recursive=False)
    with tarfile.open(dest, 'r:gz') as tar:
        require(tar.getnames() == list(files), 'unexpected tar members')
        for member in tar:
            require(member.isfile() and member.mode & 0o777 == files[member.name].stat().st_mode & 0o777
                    and tar.extractfile(member).read() == files[member.name].read_bytes(),
                    'archive round trip changed '+member.name)


def package(upstream, linked, output, commit):
    require(sys.platform == 'darwin', 'final verification uses Xcode')
    require(ROOT/'out' in output.parents and not output.exists(), 'use a fresh path in out/')
    require(re.fullmatch('[0-9a-f]{40}',commit), 'invalid project revision')
    def head(root):
        return sp.check_output(['git','-C',root,'rev-parse','HEAD'],text=True).strip()
    require(head(ROOT) == commit and head(upstream) == BUILD['REV'], 'unexpected checkout')
    output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=output.parent) as td:
        work = Path(td)
        expected, pair = source_pair(upstream,work)
        checks = inspect(linked,expected)
        result = work/'result'
        result.mkdir(mode=0o700)
        report = dict(project=commit, upstream=BUILD['REV'], status='offline inspection only',
                      bundle=checks, pairing=pair, licenses=LICENSES,
                      xcode=sp.check_output(['xcodebuild','-version'],text=True).strip())
        (result/'inspection.json').write_text(json.dumps(report, indent=2)+'\n')
        members = {name:linked/name for name in (BINARY, PLIST, 'hal.json')}
        members['inspection.json'] = result/'inspection.json'
        members.update({'upstream/'+name:upstream/name for name in LICENSES})
        members.update({'upstream/tools/hosted/xnu-sound/'+name:upstream/'tools/hosted/xnu-sound'/name
                        for name in BUILD['INPUTS']})
        for name in ('build.py','verify.py','XnuAudio.patch'):
            members['tools/boot-native/audio-hal/'+name] = HERE/name
        archive(result/'XnuAudio-arm64e.tar.gz', members)
        (result/'SHA256SUMS').write_text(''.join(digest(f)+'  '+f.name+'\n' for f in sorted(result.iterdir())))
        result.rename(output)
        print('Checked experimental output at', output)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('upstream', 'linked', 'output'):
        p.add_argument(name, type=lambda value: Path(value).resolve())
    p.add_argument('commit')
    args = p.parse_args()
    package(args.upstream, args.linked, args.output, args.commit)
