#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build an offline experimental Boot + native runtime pair, never select a slot."""
from pathlib import Path
import argparse
import hashlib
import json
import re
import runpy
import shutil
import struct
import subprocess as sp
import tempfile

HERE=Path(__file__).resolve().parent
R=HERE.parents[3]
L=R/'tools/gpu-native/launch'
CHECK=runpy.run_path(str(HERE/'verify.py'))
PROBE=runpy.run_path(str(L/'probe.py'))
BASE=runpy.run_path(str(HERE.parent/'fit/pair.py'))
digest=CHECK['digest']
check=CHECK['check']
sha=lambda data: hashlib.sha256(data).hexdigest()

def write_json(path, data):
    path.write_text(json.dumps(data,sort_keys=True,indent=2)+'\n')

def notes_for(vmlinux, tmp):
    dest=tmp/'notes'
    sp.run(['aarch64-linux-gnu-objcopy','--only-section=.notes','-O','binary',vmlinux,dest],check=True)
    notes=dest.read_bytes()
    check(len(notes)==len(PROBE['NOTES']) and notes[:-20]==PROBE['NOTES'][:-20], 'kernel notes layout')
    return notes

def assemble(image, base):
    rec=json.loads((R/'manifests/native-rec.json').read_bytes())
    check(sha(base)==rec['boot_sha256'],'need the original measured boot')
    header,old,rd=BASE['parts'](base)
    check(sha(old)==BASE['IMAGE'] and image[56:60]==b'ARMd' and b'FKI_FOX1 early=' in image,'wrong kernel')
    newhead=header[:8]+struct.pack('<I',len(image))+header[12:]
    result=(newhead+image.ljust(BASE['ALIGN'](len(image)),b'\0')+rd).ljust(len(base),b'\0')
    check(BASE['parts'](result)==(newhead,image,rd),'boot roundtrip')
    return result

def pairing(boot,module,notes):
    fit=(L/'fit-guard.sh.in').read_text()
    for name,value in dict(FIT_NOTES=sha(notes),FIT_BOOT=boot,FIT_ID=notes[-20:].hex(),
                           FIT_TAG=boot[:16],FIT_MOD=module[:16],MODULE_SHA=module).items():
        fit=PROBE['change'](fit,'@'+name+'@',value)
    return fit

def render_budget(size,boot_mib,lean):
    new=(HERE/'budget.sh.in').read_text().replace('@POOL@',str(size)).replace('@BOOT_MIB@',boot_mib)
    new=new.replace('@LEAN@',str(int(lean)))
    if size==12608:
        # The floor is actual free memory, after provisioning Linux,
        # not a cap on the total size of the host or its CMA reservations.
        new=PROBE['change'](new,'/ 1024 + 3072','/ 1024 + 256')
        new=PROBE['change'](new,'-lt 4096 ]; then host_guard=4096','-lt "$floor" ]; then host_guard=$floor')
        new=PROBE['change'](new,'host_guard + 256','host_guard + 512')
        # Only the real launch may reclaim after radio/boot image checks.
        # Never compact or free a page owned by the running guest.
        new=PROBE['change'](new,'reclaim=0',r'''reclaim=0
if [ "$check_host$check_memory" = 00 ] && [ "$free_kb" -lt $(((host_guard + 128) * 1024)) ]; then
    [ ! -e /sys/module/xnu ] && [ -S /tmp/yudi-recovery-live/display.sock ] ||
        fail 'compact memory owner'
    sync && echo 3 > /proc/sys/vm/drop_caches || fail 'compact memory reclaim'
    yudi_fki_budget desktop /proc /sys/module/fki/parameters || fail 'compact free memory'
    rec_cma_kb=$(awk '$1=="CmaFree:" && $3=="kB"{print $2}' /proc/meminfo)
    case "$rec_cma_kb" in ""|*[!0-9]*|?????????*) fail 'invalid CmaFree' ;; esac
    host_guard=$(( (rec_cma_kb + 1023) / 1024 + 256 ))
    if [ "$host_guard" -lt "$floor" ]; then host_guard=$floor; fi
    echo "FKI_FOX1 after_cache_reclaim_kib=$free_kb"
fi''')
    return new

def recovery_with_reclaim(text):
    marker='if [ "$action" = check ]; then echo YUDI_RECOVERY_CHECKED; exit 0; fi'
    # Only the authenticated, locked run path can reclaim clean caches.
    reclaim=r'''
if printf '%s\n' "$report" | grep -q '^FKI_FOX1 .* reclaim=1$'; then
    test "$action" = run && test ! -e /sys/module/xnu || error memory-state
    sync && echo 3 > /proc/sys/vm/drop_caches || error memory-reclaim
fi'''
    return PROBE["change"](text,marker,marker+reclaim)


def replace_probe(kit,new_module,boot,notes,size,original,lean=False):
    file=kit/'boot-probe.sh'
    text=file.read_text()
    rec=json.loads((R/'manifests/native-rec.json').read_bytes())
    old_fit=pairing(rec['boot_sha256'],original,PROBE['NOTES'])
    text=PROBE['change'](text,old_fit,pairing(boot,new_module,notes))
    text=PROBE['change'](text,original,new_module)
    mem=PROBE['MEM']
    with (kit/'firmware/kc.bin').open('rb') as f:
        n=mem['boot_bytes'](*mem['kc_span'](f),(kit/'firmware/trustcache.bin').stat().st_size)
    check(0<n<=256*mem['M'],'unsupported bootstrap')
    boot_mib=str(n//(mem['UNIT']*mem['M'])*mem['UNIT'])
    old=(L/'rec-budget.sh.in').read_text().replace('@BOOT_BYTES@',str(n)).replace('@BOOT_MIB@',boot_mib)
    old+='set -- "ram_mb=$ram" "ram_min_mb=$ram_min" "host_guard_mb=$host_guard"\n'
    old+='if [ -z "$single" ]; then set -- "$@" fki_loan=1; fi\n'
    new=render_budget(size,boot_mib,lean)
    # Keep the stock checks on boot mode, CPU mask and the
    # integrity of the controller, kernel, KC, module and working disk.
    # A pool already outside the buddy allocator must not be budgeted
    # again as an allocation from MemFree. Keep the validated inputs.
    stock=(PROBE['DEVICE']/'fki-budget.sh').read_text()
    head,marker,_=stock.partition('    # si_meminfo()')
    check(marker and head.endswith(' || return 1\n'),'unexpected host budget')
    # Removed FKI parameters have no sysfs nodes. Reject old boot arguments
    # explicitly and require the exact signed-off pool size below.
    _,marker,rest=head.partition('yudi_fki_budget() {')
    check(marker and 'for param in carve_mb reserve_mb mapped_carve_size;' in head,
          'unexpected legacy preflight')
    guard="""yudi_fki_host() {
    cmdline=; IFS= read -r cmdline < "$1/cmdline" || return 1
    case " $cmdline " in
        *' mem='*|*' fki_mapped_carve='*|*' fki.carve_'*|*' fki.reserve_mb='*)
            echo 'incompatible fixed memory arguments' >&2; return 1 ;;
    esac
}
"""
    text=PROBE['change'](text,stock,guard+marker+rest+'}\n')
    text=PROBE['change'](text,old,new)
    check(not re.search('@[A-Z_]+@',text),'unbound field')
    check('fki_loan=' not in text and 'mapped_carve_size' not in text,'legacy launch arguments')
    file.write_text(text)
    sp.run(['sh','-n',file],check=True)
    owner=kit/'rec/yudi-recovery.sh'
    owner.write_text(recovery_with_reclaim(owner.read_text()))
    sp.run(['sh','-n',owner],check=True)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for key in ['kernel','modules','base_boot','base_slot','output']:
        ap.add_argument(key,type=Path)
    ap.add_argument('--selector', type=Path, help='built-in chooser recovery image')
    args=ap.parse_args()
    check(bool(args.selector) == (args.kernel/'fox-ramdisk').exists(),
          'pair a selector kernel with its own recovery image')
    dest=args.output.absolute()
    check(not dest.exists() and not dest.is_symlink(),'new output required')
    size=CHECK['verify'](args.kernel)
    CHECK['module'](args.modules/'xnu.ko')
    staged=b'xnu: FKI staging cleared' in (args.modules/'xnu.ko').read_bytes()
    check(staged==(size==12608),'incorrect firmware staging profile')
    active=(args.base_slot/'active.conf').read_text()
    key=re.fullmatch(r'revision=kit-([0-9a-f]{16})\nlauncher_sha256=([0-9a-f]{64})\n',active)
    check(key and key[2].startswith(key[1]),'invalid selection')
    src=args.base_slot/'releases'/('kit-'+key[1])
    check(not any(x.is_symlink() for x in src.rglob('*')),'symlinks forbidden')
    check(digest(src/'start.sh')==key[2] and (src/'start.sh').read_text()==
          (L/'start.sh.in').read_text().replace('@MANIFEST@',digest(src/'sha256.installed')),'unpaired launcher')
    sp.run(['sha256sum','--quiet','-c','sha256.installed'],cwd=src,check=True)
    native=json.loads((src/'NATIVE-INPUT.json').read_bytes())
    pins=json.loads((R/'manifests/native-components.json').read_bytes())['files']
    check(pins==native['components'] and all(digest(src/k)==v for k,v in pins.items()),'component drift')
    shared=PROBE['SHARED']['catalog']()
    for k in ('yudi_dma16.ko','yudi_gpu.ko','yudi_scanout.ko'):
        name='modules/'+k
        pin=pins[name] if name in pins else shared[name]['sha256']
        check(digest(src/name)==pin, 'invalid base '+k)
        if k!='yudi_dma16.ko':
            check(digest(args.modules/k)==pin, k)
    with tempfile.TemporaryDirectory(dir=dest.parent) as folder:
        tmp=Path(folder)
        out=tmp/'exclusive'
        kit=out/'slot/releases/candidate'
        shutil.copytree(src,kit)
        boot=assemble((args.kernel/'out/dist/Image').read_bytes(),args.base_boot.read_bytes())
        (out/'boot.img').write_bytes(boot)
        notes=notes_for(args.kernel/'out/dist/vmlinux',tmp)
        new=digest(args.modules/'xnu.ko')
        for k in ('xnu.ko','yudi_dma16.ko'):
            shutil.copyfile(args.modules/k,kit/'modules'/k)
        CHECK['module'](kit/'modules/xnu.ko')
        replace_probe(kit,new,sha(boot),notes,size,pins['modules/xnu.ko'],
                      (args.kernel/'exclusive-lean').exists())
        native['components']['modules/xnu.ko']=new
        native['components']['modules/yudi_dma16.ko']=CHECK['DMA_SHA']
        write_json(kit/'NATIVE-INPUT.json',native)
        meta=json.loads((kit/'REC-INPUT.json').read_bytes())
        meta.update(payload=digest(kit/'NATIVE-INPUT.json'),exclusive_mib=size,boot=sha(boot),
                    pair_script=digest(HERE/'pair.py'))
        if args.selector:
            profile=runpy.run_path(str(HERE/'choice.py'))
            meta.update(profile['bind_release'](args.selector,args.kernel,kit))
        write_json(kit/'REC-INPUT.json',meta)
        manifest=kit/'sha256.installed'
        files=sorted(str(f.relative_to(kit)) for f in kit.rglob('*')
                     if f.is_file() and f not in (kit/'start.sh',manifest))
        check(files==[line.split('  ',1)[1] for line in manifest.read_text().splitlines()],'unexpected file')
        manifest.write_text(''.join(f'{digest(kit/n)}  {n}\n' for n in files))
        start=kit/'start.sh'
        start.write_text((L/'start.sh.in').read_text().replace('@MANIFEST@',digest(manifest)))
        sp.run(['sh','start.sh','--check'],cwd=kit,check=True)
        launcher=digest(start)
        revision='kit-'+launcher[:16]
        kit.rename(kit.with_name(revision))
        (out/'slot/active.conf').write_text(f'revision={revision}\nlauncher_sha256={launcher}\n')
        result=dict(boot=sha(boot),revision=revision,module=new,dma=CHECK['DMA_SHA'],notes=sha(notes),exclusive_mib=size,
                    original=key[2],kc=pins['firmware/kc.bin'],deployed=False)
        write_json(out/'candidate.json',result)
        out.rename(dest)
        print(json.dumps(result))
if __name__=='__main__':
    main()
