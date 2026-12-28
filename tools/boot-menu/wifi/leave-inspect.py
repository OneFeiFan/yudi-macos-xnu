#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Record the separate attach, BSD and enable surfaces in this paired KC."""
import argparse
import json
import runpy
from pathlib import Path

HERE=Path(__file__).resolve().parent


def inspect(kit,stock):
    abi=runpy.run_path(str(HERE/'controller-abi.py'))
    digest=abi['digest'](stock)
    if digest!=json.loads((kit/'kernel.json').read_text())['stock_sha256']:
        raise ValueError('unpaired kernel input')
    kc=runpy.run_path(str(kit/'scripts/fileset_kc.py'))['Kernelcache'](stock.read_bytes())
    items={}
    for bundle,need in (
        ('com.apple.iokit.IOSkywalkFamily',('IOSkywalkNetworkInterface::deferBSDAttach(bool)',
          'IOSkywalkNetworkInterface::isEnabled()', 'IOSkywalkNetworkInterface::getBSDInterface() const')),
        (abi['WLAN'], ('IO80211InfraInterface::setInterfaceEnable(bool)',))):
        names=[n for n,t,_,_,a in kc.symbols(kc.macho(bundle))
               if t & 14 == 14 and a and any(name.split('::')[1].split('(')[0] in n for name in need)]
        labels=abi['names'](names)
        if any(labels.count(name)!=1 for name in need):
            raise ValueError('unreviewed '+bundle)
        items[bundle]=need
    src=(HERE/'wifi-interface.inc').read_text()
    first=src.index('IOReturn ret = bindBSD(')
    probe=src.index('if (!bsdInterface()',first)
    undo=src.index('ret = removeInterface();',probe)
    return dict(stock_sha256=digest,interfaces=items,source='wifi-interface.inc',
                registration_check_rollback=[src.count('\n',0,i)+1 for i in (first,probe,undo)],
                limitation='separate entry points, no observation of matching or asynchronous attachment')


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('kit_kernel',type=Path)
    p.add_argument('stock',type=Path)
    a=p.parse_args()
    print(json.dumps(inspect(a.kit_kernel,a.stock),indent=2))
