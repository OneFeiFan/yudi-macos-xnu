#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the isolated REC power overlay into temporary copies. No boot or install."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
INPUT=ROOT/'source/xnulinux/kexts/XnuInput'
BRIDGE=ROOT/'source/graphics/display-bridge'
WIFI=HERE.parent/'wifi'


def require(ok,msg):
    if not ok:
        raise ValueError(msg)


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def replace(text,old,new):
    require(text.count(old)==1,'unexpected projection input '+old)
    return text.replace(old,new)


def overlay_source(src):
    # This offline bridge has its own wire format and power source. Reuse
    # the existing fPower field and keep just one provider in the test KC.
    src=replace(src,'#include "YudiPower.h"\n','')
    src=replace(src,'#include <kern/thread.h>','#include <kern/thread.h>\n#include "guest.h"')
    for first,following in (
            ('// The battery, as powerd', 'class XnuInput : public IOService'),
            ('  XnuBattery *makeBattery();', '  YudiPower fPower{};'),
            ('XnuBattery *XnuInput::makeBattery()', 'template <class T> T *XnuInput::makeService()'),
            ('  if (e.type == YUDI_POWER_TYPE) {', '#if defined(YUDI_REC_PEN)')):
        start=src.index(first)
        src=src[:start]+src[src.index(following,start):]
    require(src.count('YudiPower fPower{};')==1 and 'XnuBattery' not in src,
            'expected one power receiver in the test input driver')
    mark='void XnuInput::event(const Event &e)\n{'
    src=replace(src,mark,mark+'\n  if (fPower.event(this,e.type,e.code,static_cast<uint32_t>(e.value))) return;')
    mark='    if (bytes == noInputSource) {'
    return replace(src,mark,'    input->fPower.tick(input);\n'+mark+'\n      input->fPower.clear(input);')


def guest(work,tree,net):
    pin=runpy.run_path(str(WIFI/'build-scan-kc.py'))
    before=pin['input_sources']()
    require(sha(INPUT/'XnuInput.cpp')=='e85139b38481d27a54eba4e322452cad08c95d7452497d4bf5e3c084243ef31e',
            'not the approved input driver')
    src=overlay_source((INPUT/'XnuInput.cpp').read_text())
    local=pin['abi']['sdk'](tree,net,work)
    sdk=tree/'toolchains/sdks/MacOSX26.1.sdk'
    headers=sdk/'System/Library/Frameworks/Kernel.framework/Headers'
    inc=work/'include'
    for name in ('hid','hidsystem','hidevent','graphics','storage'):
        (inc/'IOKit'/name).symlink_to(headers/'IOKit'/name)
    (inc/'HIDDriverKit').symlink_to(headers/'HIDDriverKit')
    (inc/'TargetConditionals.h').symlink_to(sdk/'usr/include/TargetConditionals.h')
    cpp=work/'XnuInput.cpp'
    cpp.write_text(src)
    subprocess.run([sys.executable,'-B',local,'XnuInput',cpp,
                    '-I',inc,'-I',INPUT.parent/'include','-I',INPUT,'-I',HERE,'-D','YUDI_REC_PEN=1',
                    '--obj','k27-obj'],cwd=work,check=True)
    obj=work/'out/x12377/native-kexts/XnuInput/XnuInput.o'
    require(before==pin['input_sources'](),'input sources changed during build')
    require(all(n in obj.read_bytes() for n in (b'YudiBatteryPercent',b'YudiPowerHostUTC',
             b'IOPMPowerSource',b'xnulinux Pen',b'xnulinux Keyboard')),'power or HID code absent')
    return obj,dict(base=before,source=sha(cpp),object=sha(obj))


def check_battery(kernel,kc):
    # This class derives from the kernel, not a retained external kext.
    # Locate its unique table by the inherited updateStatus slot.
    parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    image=parser(kc.read_bytes())
    sym={s:v for s,t,_,_,v in image.symbols(image.macho('com.apple.kernel')) if t&14==14 and v}
    head=sym['__ZTV15IOPMPowerSource']+16
    segments={s['name']:s for s in image.macho('org.xnulinux.driver.XnuInput')['segments']}
    def span(name):
        seg=segments[name]
        return range(seg['va'],seg['va']+seg['filesize'])
    const=span('__DATA_CONST')
    code=span('__TEXT_EXEC')
    refs={s:(p,a,d,v,key) for s,_,p,a,d,v,key in image.chained_sites()
          if s in const or head<=s<=head+273*8}
    end=head+272*8
    require(refs[end][0]==sym['__ZN15IOPMPowerSource12updateStatusEv'] and
            end+8 not in refs,'unexpected power source layout')
    anchors=[s-272*8 for s,value in refs.items() if s in const and value==refs[end]]
    require(len(anchors)==1,'missing or ambiguous power source')
    own=anchors[0]
    for i in range(273):
        ours=refs[own+i*8]
        base=refs[head+i*8]
        if i in (0,1,7):
            require(ours[0] in code and ours[1:]==base[1:],'unexpected power subclass override')
        else:
            require(ours==base,'changed power vtable slot '+str(i))
    return dict(slots=273,overrides=[0,1,7],update_status=272)


def link(work,kernel,stock,obj):
    check=runpy.run_path(str(WIFI/'route-guest.py'))
    meta=check['kernel_info'](kernel)
    require(sha(stock)==meta['stock_sha256'],'unexpected stock')
    spec=json.loads((kernel/'drivers/XnuInput.json').read_text())
    require(spec==json.loads((INPUT/'XnuInput.json').read_text()),'mismatched input descriptor')
    (work/'objects.json').write_text(json.dumps([str(obj)]))
    spec['objects']=str(work/'objects.json')
    (work/'input.json').write_text(json.dumps(spec))
    recipes=[kernel/'drivers'/(n+'.json') for n in check['DRIVERS'][:-1]]+[work/'input.json']
    kc=work/'experimental.kc'
    subprocess.run([sys.executable,'-B','scripts/kc-build.py',stock,'kernel-k27.macho',kc,
                    '--keep',*meta['keep'],'--native',*recipes],cwd=kernel,check=True)
    actual=json.loads(subprocess.check_output([sys.executable,'-B','scripts/verify-hosted-kc.py',
        kc,'--fki-extents','--fki-loans'],cwd=kernel))
    require(actual['kc_sha256']==sha(kc) and actual['architecture']=='arm64e' and
            actual['driver_entries']==[check['PREFIX']+n for n in check['DRIVERS']] and
            actual['vendor_corecrypto_text_measurement'] is True,'incomplete collection')
    actual['battery']=check_battery(kernel,kc)
    return actual


def host(work,kit,anland,vulkan):
    base=HERE.parent/'build-input-bridge.py'
    api=runpy.run_path(str(base))
    src='mac-anland-fixed-shared.c'
    require(sha(BRIDGE/src)=='fc9425c394be272cd31e45d3389baf9ac85bd2781787e44b0cd4530506218073',
            'unexpected bridge source')
    copied=work/'graphics/display-bridge'
    copied.mkdir(parents=True)
    wire=work/'xnulinux/kexts/XnuInput/YudiPenWire.h'
    wire.parent.mkdir(parents=True)
    wire.symlink_to(INPUT/'YudiPenWire.h')
    for path in sorted(BRIDGE.iterdir()):
        if path.suffix in ('.h','.c'):
            shutil.copyfile(path,copied/path.name)
    for f in ('host.h','wire.h'):
        shutil.copyfile(HERE/f,copied/f)
    body=(BRIDGE/src).read_text()
    body=replace(body,'static struct bridge_keyboard keyboard;',
                 '#include "host.h"\nstatic struct bridge_keyboard keyboard;')
    body=replace(body,'    struct bridge_pen pen = {0};',
                 '    if (in_fd>=0 && yp_start()) fputs("power sampling unavailable\\n",stderr);\n'
                 '    struct bridge_pen pen = {0};')
    body=replace(body,'        bridge_keyboard_flush(&keyboard,in_fd);',
                 '        bridge_keyboard_flush(&keyboard,in_fd);\n        yp_drain(&keyboard,in_fd);')
    (copied/src).write_text(body)
    # Reuse the original linker, ABI assertions and complete dependency closure.
    # Only this invocation's runpy namespace points to the disposable source.
    api['compile_bridge'].__globals__['BRIDGE']=copied
    result=work/'power'
    result.mkdir()
    binary=result/'display-bridge'
    tablet=api['anland_headers'](anland,work)
    runtime=api['runtime'](kit,work)
    compiled=api['compile_bridge'](work,vulkan,binary)
    abi=api['verify_abi'](work,binary)
    require(b'/sys/class/power_supply/battery/charge_now\0' in binary.read_bytes(),
            'power reading path stripped')
    inputs={}
    for f,digest in compiled['inputs'].items():
        p=ROOT/f
        if p.parent==copied:
            if p.name in ('wire.h','host.h'):
                p=HERE/p.name
            elif p.name==src:
                continue
            else:
                p=BRIDGE/p.name
        require(sha(p)==digest,'input changed during link')
        inputs[str(p.relative_to(ROOT))]=digest
    return dict(bridge=sha(binary),base=sha(BRIDGE/src),source=sha(copied/src),
                anland=tablet,runtime=runtime,dependencies=abi,inputs=inputs,
                vulkan_headers=compiled['vulkan_headers'])


def run(kit,stock,tree,net,anland,vulkan,receipt):
    require(ROOT/'out' in receipt.parents and not receipt.exists(),'use a fresh out/ receipt')
    receipt.parent.mkdir(parents=True,exist_ok=True)
    base={p.name:sha(p) for p in HERE.iterdir() if p.is_file()}
    with tempfile.TemporaryDirectory(dir=receipt.parent) as tmp:
        work=Path(tmp)
        for part in ('input','bridge'):
            (work/part).mkdir()
        obj,driver=guest(work/'input',tree,net)
        kc=link(work/'input',kit/'kernel',stock,obj)
        bridge=host(work/'bridge',kit,anland,vulkan)
        require(base=={p.name:sha(p) for p in HERE.iterdir() if p.is_file()},'overlay changed')
        result=dict(overlay=base,input=driver,kc=kc,host=bridge,deployed=False)
        with receipt.open('x') as f:
            print(json.dumps(result,sort_keys=True,indent=2),file=f)
        print('POWER-WAKE offline',kc['kc_sha256'],bridge['bridge'])


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','anland','vulkan','receipt'):
        parser.add_argument(name,type=Path)
    run(**{k:v.resolve() for k,v in vars(parser.parse_args()).items()})
