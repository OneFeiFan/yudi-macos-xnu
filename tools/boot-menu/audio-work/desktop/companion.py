#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check the audio HAL, host bridge and desktop KC. Link only the optional host module."""
import argparse
from pathlib import Path
import runpy
from shutil import copyfile
import struct
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
B=runpy.run_path(str(HERE/'build.py'))
ROOT,MENU,OWNER,sha,need,read,encoded=(B[k] for k in ('ROOT','MENU','OWNER','sha','need','read','encoded'))
RADIO=runpy.run_path(str(MENU/'rec-radio.py'))
WLAN=runpy.run_path(str(MENU/'rec-wlan.py'))
AUDIO=runpy.run_path(str(ROOT/'tests/test_fox_audio_owner.py'))
HAL=runpy.run_path(str(OWNER.parent/'audio-hal/verify.py'))
BRIDGE=runpy.run_path(str(HERE.parent/'joint/build.py'))
MODULE='6b94aff8f84876677c41120d0962d055720cf1f60747c905f6dc196da6a8ec3c'
GRAPHICS=('host/Module.symvers','scanout-provider/yudi-scanout/Module.symvers')


def module_info(path):
    from elftools.elf.elffile import ELFFile
    with path.open('rb') as stream:
        elf=ELFFile(stream)
        need(elf['e_machine']=='EM_AARCH64' and elf['e_type']=='ET_REL','expected ARM64 module')
        info=elf.get_section_by_name('.modinfo').data().decode().split('\0')
        raw=elf.get_section_by_name('__versions').data()
        symbols={s.name for s in elf.get_section_by_name('.symtab').iter_symbols() if s['st_shndx']!='SHN_UNDEF'}
    versions={}
    for crc,name in struct.iter_unpack('<Q56s',raw):
        key=name.split(b'\0')[0].decode()
        need(key and key not in versions,'duplicate module import')
        versions[key]=crc
    fields={x for x in info if x.startswith(('vermagic=','name=','depends=','parmtype='))}
    return fields,versions,symbols


def check_module(reference,candidate,exports):
    fields,previous,_=module_info(reference)
    current,vers,syms=module_info(candidate)
    need('parmtype=rec_wifi:bool' in fields and 'parmtype=rec_audio:bool' not in fields
         and current==fields|{'parmtype=rec_audio:bool'},'different module interface')
    need({'ra_map','ra_open','ra_close','ra_poll','rec_audio','rec_wifi','yw_departure'}<=syms,
         'expected both playback and the current Wi-Fi departure slot')
    need(previous.items()<=vers.items(),'dropped or changed existing symbol version')
    for key,crc in vers.items():
        need(exports.get(key)==crc,'wrong symbol version: '+key)
    return dict(crc_count=len(vers),retained=len(previous),added=sorted(set(vers)-set(previous)),
                vermagic=next(x.split('=',1)[1] for x in fields if x.startswith('vermagic=')),
                sha256=sha(candidate),original=sha(reference))


def inspect_pair(pair,joint,hal,upstream,work):
    meta=read(pair/'audio-desktop.json')
    need(meta['schema']=='audio-desktop-offline-v1' and meta['installable'] is False
         and meta['kc']==sha(pair/'kc.bin') and meta['desktop']==B['PAIR']['desktop_lock']()
         and meta['objects']['audio']==B['OBJECT'] and meta['inputs']==B['inputs'](),
         'wrong audio KC or recipe')
    j=read(joint/'joint.json')
    need(j['parents']['power']==B['PAIR']['locked']()['bridge_sha256']
         and j['parents']['current_kc_without_audio']==meta['power']
         and j['flags']==BRIDGE['FLAGS'] and not j['installable']
         and all(j['artifacts'][k]==sha(joint/k) for k in ('display-bridge','yudi-native-display')),
         'wrong joint host')
    need(all(sha(ROOT/name)==digest for name,digest in j['inputs'].items()), 'joint sources changed')
    work.mkdir()
    source,pub=HAL['source_pair'](upstream,work)
    manifest=read(hal/'hal.json')
    need(all(manifest[k]==v for k,v in source.items()) and manifest['stage']=='arm64e object only'
         and manifest['artifact']==sha(hal/'XnuAudio.o') and manifest['plist']==sha(hal/'Info.plist')
         and pub['service']==meta['personality']['XnuShm']
         and pub['upstream']['XnuShm.json']==meta['recipe'],'mismatched CoreAudio, personality or HAL')
    HAL['BUILD']['check_arch'](hal/'XnuAudio.o',1)
    return dict(kc=meta['kc'],joint=j['artifacts'],owner=j['owner'],hal=source,
                hal_object=manifest['artifact'],hal_linked=False,publication=pub)


def build(a):
    dest=a.output
    need(ROOT/'out' in dest.parents and not dest.exists() and
         all(not dest.is_relative_to(p) for k,p in vars(a).items() if k!='output'),
         'choose a separate new folder under out/')
    dest.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    standard=a.kit/'modules'
    reference=a.kit/'rec-wlan/xnu.ko'
    host=a.kit/'rec-radio/modules'
    RADIO['check_host'](host,standard)
    need(sha(a.modules/'xnu.ko')==sha(host/'xnu.ko'),'different radio build')
    wlan=WLAN['verify'](a.kit/'rec-wlan',a.kit)
    need(sha(reference)==MODULE,'different WLAN build')
    need(sha(a.kernel/'Module.symvers')==sha(standard/'Module.symvers')
         and sha(a.kernel/'.config')==sha(standard/'kernel.config'),'different external kernel')
    with TemporaryDirectory(dir=dest.parent) as d:
        tmp=Path(d)
        proof=inspect_pair(a.pair,a.joint,a.hal,a.upstream,tmp/'hal')
        RADIO['export_host'](a.modules,standard,tmp/'radio')
        need(sha(tmp/'radio/host.json')==sha(host/'host.json'),'different original host')
        # Recreate the FKI and REC source from the checked-in patches. The
        # source of truth for leave, Kbuild flags and path remapping is WLAN.
        prepare=tmp/'inputs/build.audio'
        mobile=AUDIO['stage'](prepare/'xnulinux',True)
        root,=[p.parents[2] for p in a.modules.glob('build.*/xnulinux/xnu-ko/scan-host.h')]
        for name in GRAPHICS:
            out=prepare/'graphics'/name
            out.parent.mkdir(parents=True,exist_ok=True)
            copyfile(root/'graphics'/name,out)
        exports={}
        for name in ('Module.symvers','peers.versions'):
            for line in (standard/name).read_text().splitlines():
                crc,symbol,*_=line.split()
                exports[symbol]=int(crc,16)
        code,work,folder=WLAN['projector'](tmp)
        elf=code['module_build'](work,folder,tmp/'inputs',a.kernel)
        linked=elf.parent
        for name in ('scan-host.h','leave-slot.h'):
            need(sha(linked/name)==sha(folder/name),'changed WLAN projection')
        for name in ('audio-host.h','audio-state.h','audio-abi.h','xnu_main.c'):
            need(sha(linked/name)==sha(mobile/name),'changed AUDIO projection')
        proof['module']=check_module(reference,elf,exports)
        proof.update(installable=False,deployed=False,external={k:sha(prepare/'graphics'/k) for k in GRAPHICS},
                     config=sha(a.kernel/'.config'),symbols=sha(a.kernel/'Module.symvers'),
                     wlan=sha(a.kit/'rec-wlan/route-host.json'),host_sources={})
        for f in sorted((prepare/'xnulinux').rglob('*')):
            if f.is_file():
                name=f.relative_to(prepare/'xnulinux')
                proof['host_sources'][str(name)]=sha(work/'xnulinux'/name)
        proof['host_sources']['xnu-ko/leave-slot.h']=sha(linked/'leave-slot.h')
        need(wlan==WLAN['verify'](a.kit/'rec-wlan',a.kit),'changed release during build')
        out=tmp/'result'
        out.mkdir(mode=0o700)
        copyfile(elf,out/'xnu.ko')
        (out/'compatibility.json').write_bytes(encoded(proof))
        out.rename(dest)
        print('Offline module',proof['module'],'HAL object',proof['hal_object'])


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','kernel','modules','pair','joint','hal','upstream','output'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked destination')
    build(argparse.Namespace(**{k:p.resolve() for k,p in vars(args).items()}))
