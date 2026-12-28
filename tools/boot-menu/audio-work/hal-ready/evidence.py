# SPDX-License-Identifier: MIT
"""Read-only checks of a thin, cross-linked ld64 956.6 CoreAudio bundle."""
from pathlib import Path
import plistlib
import re
import runpy
import struct
import subprocess as sp

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
HAL=ROOT/'tools/boot-native/audio-hal'
XCODE=runpy.run_path(str(HAL/'verify.py'))
BUILD=XCODE['BUILD']
need=XCODE['require']
digest=BUILD['digest']
BINARY=XCODE['BINARY']
PLIST=XCODE['PLIST']
# AudioServerPlugInDriverInterface in this reviewed XnuAudio revision.
METHODS=('queryInterface refCount refCount initialize createDevice destroyDevice client client '
         'configChange configChange hasProperty isSettable dataSize getData setData startIO stopIO '
         'zeroTimeStamp willDo ioNothing doIO ioNothing').split()


def run(*args):
    return sp.check_output(args,text=True)


def check_methods(data,base,names):
    # Apple's SDK mach-o/fixup-chains.h, DYLD_CHAINED_PTR_ARM64E_USERLAND24.
    # Read only the typed, image-relative relocations. No live pointer or key.
    need(base==names['_gInterfacePtr'] and names['_gInterface']==base+8,'wrong interface address')
    words=struct.unpack_from('<24Q',data)
    need(words[1]==0 and words[0]>>62==0 and words[0]&((1<<43)-1)==base+8 and
         (words[0]>>51)&2047==2,'unexpected driver pointer or reserved field')
    for i,method in enumerate(METHODS):
        word=words[i+2]
        need(word>>62==2 and (word>>51)&2047==int(i+1<len(METHODS)) and
             (word&0xffffffff)==names['_'+method], 'bad CoreAudio callback '+method)


def verify(data,info,service,expected):
    """Use the official package's binding and registration checks as well."""
    XCODE['registration'](plistlib.loads(info.read_bytes()),service)
    BUILD['check_arch'](data,8)
    raw=data.read_bytes()
    need(b'/home/' not in raw and b'/mnt/' not in raw,'embedded local path')
    need(struct.unpack_from('<I',raw,24)[0]&0x85==0x85,'missing two-level or linked bundle flags')
    hdr=run('llvm-otool-21','-l',data)
    commands=re.findall(r'^\s*cmd (LC_\w+)$',hdr,re.M)
    allowed={'LC_SEGMENT_64','LC_DYLD_CHAINED_FIXUPS','LC_DYLD_EXPORTS_TRIE','LC_SYMTAB','LC_DYSYMTAB',
             'LC_UUID','LC_BUILD_VERSION','LC_SOURCE_VERSION','LC_LOAD_DYLIB','LC_FUNCTION_STARTS',
             'LC_DATA_IN_CODE','LC_CODE_SIGNATURE'}
    need(set(commands)<=allowed and commands.count('LC_BUILD_VERSION')==1 and
         commands.count('LC_DYLD_CHAINED_FIXUPS')==1 and re.search(
             r'\bplatform 1\s+sdk 26\.1\s+minos 26\.0\b',hdr),'unexpected load commands or macOS target')
    libs=[x.strip().split(' (compatibility version',1)[0]
          for x in run('llvm-otool-21','-L',data).splitlines()[1:] if x.strip()]
    imports=run('llvm-nm-21','-uj',data).split()
    exports=run('llvm-nm-21','-gjU',data).split()
    XCODE['inspect_bindings'](libs,exports,imports)
    # ld64 supplies the image-local ___dso_handle used by OSLog.
    need(sorted(imports+['___dso_handle'])==sorted(expected) and commands.count('LC_LOAD_DYLIB')==len(libs),
         'imports differ from original object')
    # LLVM 21 can display the fixup starts and imports but --dyld-info lacks
    # format 12. Check the actual interface table against local text symbols.
    meta=run('llvm-objdump-21','--macho','--chained-fixups',data)
    binds=re.findall(r'lib_ordinal = (\d+) \((\w+)\)\s+weak_import = 0\s+name_offset = \d+ \(([^)]+)\)',meta)
    need(sorted(t[2] for t in binds)==sorted(imports),'missing, extra or weak import')
    ordinal={}
    for index,provider,key in binds:
        lib=libs[int(index)-1]
        need(int(index)>0 and lib.split('/')[-1].split('.')[0]==provider,'wrong library ordinal')
        wanted='CoreFoundation' if key.startswith(('_CF','___CF','_kCF')) else (
               'IOKit' if key.startswith(('_IO','_kIO')) else 'libSystem')
        need(provider==wanted,'wrong provider for '+key)
        ordinal[key]=provider
    need(meta.count('pointer_format = 12 (DYLD_CHAINED_PTR_ARM64E_USERLAND24)')==2,
         'wrong chained pointer type')
    section,=re.findall(r'sectname __data\s+segname __DATA\s+addr (0x\w+)\s+size (0x\w+)\s+offset (\d+)',hdr)
    address,length,offset=[int(s,0) for s in section]
    chain=meta.split('chained starts in segment 2 (__DATA)\n',1)[-1].split('dyld chained import')[0]
    need(length>=192 and offset+length<=len(raw) and f'segment_offset = {address:#x}\n' in chain
         and 'page_count = 1\n' in chain and 'page_start[0] = 0\n' in chain,'unexpected chain start')
    names={name:int(addr,16) for addr,name in re.findall(r'^([0-9a-f]+) [Ttd] (\S+)$',
                                                        run('llvm-nm-21','-n',data),re.M)}
    check_methods(raw[offset:offset+length],address,names)
    return dict(platform='macOS',minimum='26.0',sdk='26.1',architecture='arm64e',filetype='MH_BUNDLE',
                dependencies=libs,exports=exports,providers=ordinal,callbacks=METHODS,
                binary=digest(data),plist=digest(info))
