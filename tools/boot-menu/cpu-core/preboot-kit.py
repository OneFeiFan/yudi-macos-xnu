#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Re-seal a local REC kit from the verified v6 pairing and matched Preboot KC."""
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile
from types import FunctionType

HERE=Path(__file__).resolve().parent
PRE=runpy.run_path(str(HERE/'preboot.py'))
ROOT,G,KIT,STOCK,need,pin,sha=(PRE[k] for k in ('ROOT','G','KIT','STOCK','need','pin','digest'))
SEG=HERE.parent/'wifi/queue/segments'
PKG=runpy.run_path(str(SEG/'package.py'))
LINK=runpy.run_path(str(SEG/'link.py'))
ROUTE=PRE['ROUTE']
KC='f66dd4f5953d8d8bacc438e83b7e60c04e1f05a6e482c09d4d09d31477410f5d'
KERNEL='8fbdb8f517b82ed1033ee8ef61bcd4b0239fdefb6c5ff318738cd53c6c68f4e6'


def prepare(build,prior,view):
    pin(prior/'desktop.lock.json',PKG['PIN'])
    lock=json.loads((prior/'desktop.lock.json').read_bytes())
    pin(prior/'guest/menu.json',lock['receipt_sha256'])
    base=json.loads((prior/'guest/menu.json').read_bytes())
    pin(prior/'guest/kc.bin',PKG['KC'])
    kernel=build/'kernel-k27.macho'
    pin(kernel,KERNEL)
    pin(build/'kc.bin',KC)
    pair=json.loads((build/'pair.json').read_bytes())
    need(pair['patch']==sha(PRE['PATCH']) and pair['kc']==KC and pair['kernel']==KERNEL and
         pair['base_kc']==base['kc']==PKG['KC'] and pair['base_kernel']==PRE['K']['ACTIVE']
         and base['objects']==pair['objects'] and base['inputs']==LINK['inputs'](),
         'different build or Wi-Fi source')
    guest=view/'guest'
    guest.mkdir()
    kc=guest/'kc.bin'
    shutil.copyfile(build/'kc.bin',kc)
    pin(kc,KC)
    image=G['PARSER'](kc.read_bytes())
    runpy.run_path(str(SEG/'audit.py'))['check'](G['PARSER'],STOCK,image)
    executable=runpy.run_path(str(HERE/'halt/trace/pair.py'))['executable']
    for name in (b'__text',b'__cstring'):
        va,words=executable(kernel)[name]
        at=image.file_offset(va,len(words))
        need(words and image.data[at:at+len(words)]==words,'unpaired kernel text')
    need(b'Yudi Preboot system 0032' in image.data,'version marker missing')
    info=dict(base,kc=KC,preboot=dict(base=base['kc'],patch=pair['patch'],kernel=KERNEL))
    (guest/'menu.json').write_bytes(ROUTE['encoded'](info))
    lock.update(kc_sha256=KC,receipt_sha256=sha(guest/'menu.json'))
    (view/'desktop.lock.json').write_bytes(ROUTE['encoded'](lock))
    return sha(view/'desktop.lock.json')


def build(preboot,prior,out):
    need(ROOT/'out' in out.parents and not os.path.lexists(out),'expected new output under out/')
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        view=Path(tmp)
        profile=prepare(preboot,prior,view)
        parent=PKG['BASE']
        radio=FunctionType(parent['install_radio'].__code__,dict(parent,KC=KC))
        package=FunctionType(parent['build'].__code__,dict(parent,HERE=SEG,PIN=profile,install_radio=radio))
        package(ROOT/'out/rec-rebuild-1228/cache',ROOT/'out/rec-home-1228/fox',view,out)


if __name__=='__main__':
    os.umask(0o077)
    if len(sys.argv)!=4 or Path(sys.argv[-1]).is_symlink():
        raise SystemExit('usage: preboot-kit.py preboot v6-linked new-output')
    build(*(Path(x).resolve() for x in sys.argv[1:]))
