#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Derive a new REC desktop from the verified FKI_FOX1 pair. No device I/O."""
import argparse
from hashlib import sha256
import json
import os
import runpy
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
EXCLUSIVE = HERE.parent/'memory/exclusive'
LAUNCH = HERE.parents[1]/'gpu-native/launch'
BASE = 'a04be911459f16a0c6e6e25f7bc1ecc58ceb81af4eac76c7cb40ec278bed64a5'
REMOVE = {'bridge-runtime.sh','bin/display-bridge','share/freedreno_icd.json'}


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def need(ok, why):
    if not ok:
        raise ValueError(why)


def write(p, data):
    p.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')


def change(s,a,b):
    need(s.count(a)==1,'unexpected input around '+a[:40])
    return s.replace(a,b)


def amp_probe(probe, module, meta, *, required=False):
    """Use one selector for both a complete panel build and a CPU-only update."""
    if b'parmtype=yudi_amp:bool\0' not in module:
        need(not required, 'missing yudi AMP host module')
        return probe
    need(b'xnu: YUDI_AMP E=0-3 P=4-7' in module, 'incomplete AMP host module')
    need('yudi_amp=' not in probe, 'duplicate AMP selector')
    marker = 'echo "FKI_REC_CPU cpus=$rec_cpus cpu_first=$rec_first"\n'
    selector = (HERE.parent/'cpu-core/amp.sh').read_bytes()
    probe = change(probe, marker, marker + selector.decode())
    meta['amp_selector'] = sha256(selector).hexdigest()
    return probe


# What xnu.ko shares with one driver of macOS each: the memory for sound, the
# packets of the Bluetooth controller and those of a USB device.
SHARED=(('rec_audio','XnuShm','sound'),('rec_bt','XnuBluetooth','Bluetooth'),('rec_usb','XnuUsb','USB'))


def shared_probe(probe, module, guest):
    """Switch on what both sides know about."""
    marker = 'echo "FKI_REC_CPU cpus=$rec_cpus cpu_first=$rec_first"\n'
    options = ''
    for option, driver, what in SHARED:
        host = f'parmtype={option}:bool\0'.encode() in module
        need(host == (b'org.xnulinux.driver.'+driver.encode() in guest), what+' in only one of KC and xnu.ko')
        need(option+'=' not in probe, 'duplicate option for '+what)
        options += f'set -- "$@" {option}=1\n' if host else ''
    return change(probe, marker, marker + options) if options else probe


def bind_kernel(kit,slot,probe,meta,kernel,base_boot,selector):
    """Pair this exact kernel, recovery, module and new KC, including its bootstrap."""
    pair=runpy.run_path(str(EXCLUSIVE/'pair.py'))
    size=pair['CHECK']['verify'](kernel)
    pair['CHECK']['module'](kit/'modules/xnu.ko')
    need(size==12608 and (kernel/'exclusive-lean').is_file(), 'expected compact lean pool')
    need(digest(selector)==meta['recovery_sha256'], 'unexpected chooser image')
    profile=runpy.run_path(str(EXCLUSIVE/'choice.py'))
    meta.update(profile['bind_release'](selector,kernel,kit))
    boot=pair['assemble']((kernel/'out/dist/Image').read_bytes(),base_boot.read_bytes())
    (slot/'boot.img').write_bytes(boot)
    with tempfile.TemporaryDirectory(dir=slot.parent) as tmp:
        notes=pair['notes_for'](kernel/'out/dist/vmlinux',Path(tmp))
    meta.update(boot=sha256(boot).hexdigest(),exclusive_mib=size,
                pair_script=digest(EXCLUSIVE/'pair.py'),notes=sha256(notes).hexdigest())
    fit=pair['pairing'](meta['boot'],digest(kit/'modules/xnu.ko'),notes)
    mem=pair['PROBE']['MEM']
    with (kit/'firmware/kc.bin').open('rb') as f:
        n=mem['boot_bytes'](*mem['kc_span'](f),(kit/'firmware/trustcache.bin').stat().st_size)
    need(0<n<=256*mem['M'], 'unsupported bootstrap')
    mib=n//(mem['UNIT']*mem['M'])*mem['UNIT']
    budget=pair['render_budget'](size,str(mib),True)
    start=probe.index('# FIT1 is tied')
    end=probe.index('phase=memory',start)
    probe=change(probe,probe[start:end],fit)
    start=probe.index('# Desktop only.')
    end=probe.index('if [ "$check_memory" = 1 ]; then exit 0; fi',start)
    probe=change(probe,probe[start:end],budget)
    need('fki_loan=' not in probe and '@BOOT_' not in probe,'stale budget')
    # Use the current launchers. Retain the exclusive profile's guarded reclaim.
    owner=(LAUNCH/'yudi-recovery.sh').read_text()
    (kit/'rec/yudi-recovery.sh').write_text(pair['recovery_with_reclaim'](owner))
    (kit/'start-main.sh').write_text((LAUNCH/'start-main.sh').read_text())
    return probe


# Scripts that the current start-main.sh calls. The base kit's own are older.
SCRIPTS={'rec/yudi-bt.sh':HERE.parent/'bluetooth/yudi-bt.sh'}


def carry(kit,pins):
    for name,source in SCRIPTS.items():
        need(name in pins and (kit/name).is_file(),'missing in base '+name)
        shutil.copyfile(source,kit/name)
        pins[name]=digest(kit/name)
    need('"$action"' in (kit/'start-main.sh').read_text() and
         '|keep)' in (kit/'rec/yudi-bt.sh').read_text(),'Bluetooth script does not fit its launcher')


def usb(kit,pins,program):
    """New in the kit: who hands a USB device over, started like the keyboard."""
    need(program.is_file() and b'/dev/xnu-chan2' in program.read_bytes(),'need xnu-usb')
    for name,source in (('rec/yudi-usb.sh',HERE.parent/'usb/yudi-usb.sh'),('rec/xnu-usb',program)):
        need(name not in pins,'already there: '+name)
        shutil.copyfile(source,kit/name)
        pins[name]=digest(kit/name)
    (kit/'rec/xnu-usb').chmod(0o700)
    path=kit/'start-main.sh'
    path.write_text(change(path.read_text(),'    for accessory in keyboard bt; do\n','    for accessory in keyboard bt usb; do\n'))


def station(kit,pins,probe,source):
    """REC's half of the Wi-Fi fixes. The base kit has the program from before."""
    name='rec-wifi/wpa_supplicant'
    need(name in pins and (kit/name).is_file(),'missing in base '+name)
    need(source.is_file() and b'SCAN passive=1' in source.read_bytes(),'need the current wpa_supplicant')
    old,pins[name]=pins[name],digest(source)
    shutil.copyfile(source,kit/name)
    return probe.replace(old,pins[name])


def launch(kit):
    path=kit/'start-main.sh'
    s=change(path.read_text(),"""require 'display bridge' test -x "$here/bin/display-bridge" """.rstrip(),
             """require 'native panel' test -x "$here/rec/yudi-native-display" """.rstrip())
    s=s[:s.index('# A second KGSL opener')]+"""# Wait for the guest's first timestamp and coherency check before attachment.
"""+s[s.index('guest_gpu_state()'):]
    s=s[:s.index('stage=bridge')]+"""stage=panel
dev=$(cat /sys/class/misc/xnufb/dev)
if [ ! -e /dev/xnufb ]; then
    mknod -m 600 /dev/xnufb c "${dev%:*}" "${dev#*:}" || test -c /dev/xnufb || fail 'panel node'
fi
test -c /dev/xnufb && test ! -L /dev/xnufb || fail 'invalid panel node'
test "$(stat -c '%t:%T' /dev/xnufb)" = "$(printf '%x:%x' "${dev%:*}" "${dev#*:}")" || fail 'panel minor'
"$here/rec/yudi-native-display" --attach || fail 'panel attach'
"""+s[s.index('stage=ready\nrecord event=launcher_ready'):]
    path.write_text(change(s,'"$base.bridge.pid"','"$base.native.pid"'))
    path=kit/'rec/yudi-recovery.sh'
    s=change(path.read_text(),'        stop_worker bridge bin/display-bridge\n','')
    s=change(s,'"$native" "$socket" >','"$native" "$socket" "$state/input" "$base.frames.csv" >')
    s=change(s,'echo "$display" > "$work/native.pid"',"""echo "$display" > "$work/native.pid"
display_born=$(awk '{sub(/^[0-9]+ [(].*[)] /,"");print $20}' "/proc/$display/stat")
case "$display_born" in ''|*[!0-9]*) error native-identity ;; esac
echo "$display" > "$base.native.pid"
echo "$display_born" > "$base.native.starttime" """.rstrip())
    s=s[:s.index('# Both clocks use CLOCK_BOOTTIME')]+s[s.index('step=monitor\nif [ -z "$first_error" ]'):]
    s=change(s,'( verify_frames )','( verify_panel )').replace('$base.shared.log','$base.panel.log')
    path.write_text(change(s,'presented_after_share; then','panel_presented; then'))
    path=kit/'rec/yudi-frames.sh'
    s=path.read_text()
    s=s[:s.index('# A successful launcher')]+s[s.index('# A worker can exit'):s.index('verify_frames()')]
    path.write_text(change(s,'worker bridge bin/display-bridge','panel_live')+(HERE/'verify.sh').read_text())


def build(base,inputs,out,kernel,base_boot,selector):
    need(not os.path.lexists(out),'output exists')
    need(digest(base/'start.sh')==BASE,'expected current FKI_FOX1 pair')
    need(not any(f.is_symlink() for f in base.rglob('*')),'no symlinks in base')
    sp.run(['sh','start.sh','--check'],cwd=base,check=True)
    before={name:h for h,name in [line.split('  ') for line in (base/'sha256.installed').read_text().splitlines()]}
    need({str(f.relative_to(base)) for f in base.rglob('*') if f.is_file()}==
         set(before)|{'sha256.installed','start.sh'},'untracked inputs in base')
    kc=json.loads((inputs/'kc/verify.json').read_text())
    panel=json.loads((inputs/'display/panel.json').read_text())
    guest=(inputs/'kc/kc.bin').read_bytes()
    display=(inputs/'display/yudi-native-display').read_bytes()
    module=(inputs/'modules/xnu.ko').read_bytes()
    need(kc['vendor_corecrypto_text_measurement'] and kc['nfs'] and kc['fki_loans'] and
         kc['kc_sha256']==sha256(guest).hexdigest() and len(kc['driver_entries'])==10 and
         kc['driver_entries'][-3:]==['org.xnulinux.driver.'+n for n in ('XnuShm','XnuBluetooth','XnuUsb')] and
         b'YUDI_PANEL_READY ' in guest,'unverified guest')
    need(b'linux64: system sleep' in guest and b'XnuInput: battery ' in guest,
         'KC missing system sleep or battery support')
    need((b'XnuInput: trackpad ' in guest)==(b'YUDI_TRACKPAD_CLASSIC' in display),
         'the trackpad needs matching KC and display')
    need(b'xnu: FKI staging cleared' in module, 'module missing compact staging')
    need(panel['schema']=='rec-panel-v1' and panel['sha256']==sha256(display).hexdigest(),
         'unverified consumer')
    need(b'YUDI_PANEL_POWER ' in guest and b'YUDI_PANEL_SLEEP ' in display and
         b'YUDI_PANEL_WAKE ' in display,'missing sleep retirement support')
    need(b'yudi_panel_abi=0x59504434U\0' in module,'incompatible panel module')
    need((b'YUDI_PANEL_REVIEW ' in module)==(b'YUDI_PANEL_RESAMPLE ' in guest),
         'panel resampling needs matching host and guest')
    need(b'YUDI_PANEL_PAGES ' in guest and b'yudi_gpu_panel_file' in module and
         b'yudi_gpu_panel_file' in (inputs/'modules/yudi_gpu.ko').read_bytes() and
         b'YUDI_GPU_BATCH ' in (inputs/'service/yudi-gpu').read_bytes() and
         b'YUDI_PANEL_FENCE ' in display,
         'incomplete v3 GPU, panel and fence support')
    for name in ('yudi_scanout.ko','yudi_dma16.ko'):
        need(digest(inputs/'modules'/name)==before['modules/'+name],name+' drift')
    out.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        slot=Path(tmp)/'slot'
        kit=slot/'releases/new'
        for name,h in before.items():
            need(digest(base/name)==h,'changed input '+name)
            if name in REMOVE or name.startswith('lib/'):
                continue
            (kit/name).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy(base/name,kit/name)
        receipt=json.loads((kit/'NATIVE-INPUT.json').read_text())
        meta=json.loads((kit/'REC-INPUT.json').read_text())
        pins=receipt['components']
        del pins['bin/display-bridge']
        probe=(kit/'boot-probe.sh').read_text()
        for target,src,n in [('modules/xnu.ko','modules/xnu.ko',2),('firmware/kc.bin','kc/kc.bin',1),
                             ('modules/yudi_gpu.ko','modules/yudi_gpu.ko',0),
                             ('bin/yudi-gpu','service/yudi-gpu',0),
                             ('bin/yudi-gpu-probe','service/yudi-gpu-probe',0),
                             ('rec/yudi-bt','service/yudi-bt',0),
                             ('rec/yudi-native-display','display/yudi-native-display',0)]:
            old=pins[target]
            new=digest(inputs/src)
            need(probe.count(old)==n and old!=new,'unexpected pin '+target)
            probe=probe.replace(old,new)
            if target=="modules/xnu.ko":
                probe=change(probe,old[:16],new[:16])
            pins[target]=new
            shutil.copyfile(inputs/src,kit/target)
        need(b'YUDI_POWER percent=' in (kit/'rec/yudi-bt').read_bytes(),'missing power service')
        need(b'/dev/xiaomi-touch' in (kit/'rec/yudi-bt').read_bytes() and b'pen-state' in (kit/'rec/yudi-bt').read_bytes(),
             'need the current yudi-bt')
        probe=station(kit,pins,probe,inputs/'service/wpa_supplicant')
        probe=bind_kernel(kit,slot,probe,meta,kernel,base_boot,selector)
        probe=shared_probe(amp_probe(probe,module,meta),module,guest)
        (kit/'boot-probe.sh').write_text(change(probe,'yudi-shared-copy-only=1',
                                               'yudi-shared-copy-only=1 yudi-panel-direct=1 xnuusb=1'))
        receipt.update(kernel=kc['kernel_sha256'],scanout='panel-direct-v3',panel_abi='59504434')
        carry(kit,pins)
        usb(kit,pins,inputs/'service/xnu-usb')
        write(kit/'NATIVE-INPUT.json',receipt)
        launch(kit)
        need('name=power' in (kit/'start-main.sh').read_text() and
             'solo_trim /lib/modules' in (kit/'rec/yudi-recovery.sh').read_text(),
             'missing power or recovery service')
        for name,h in pins.items():
            need(digest(kit/name)==h,'component changed '+name)
        meta.update(payload=digest(kit/'NATIVE-INPUT.json'),kc_sha256=kc['kc_sha256'],
                    panel_script=digest(HERE/'assemble.py'),panel_receipt=digest(inputs/'display/panel.json'))
        write(kit/'REC-INPUT.json',meta)
        manifest=kit/'sha256.installed'
        files=sorted(str(f.relative_to(kit)) for f in kit.rglob('*') if f.is_file())
        manifest.write_text(''.join(f'{digest(kit/f)}  {f}\n' for f in files))
        start=kit/'start.sh'
        start.write_text(change((base/'start.sh').read_text(),digest(base/'sha256.installed'),digest(manifest)))
        start.chmod(0o700)
        for f in ('boot-probe.sh','start.sh','start-main.sh','rec/yudi-recovery.sh','rec/yudi-frames.sh','rec/yudi-bt.sh'):
            sp.run(['sh','-n',f],cwd=kit,check=True)
        sp.run(['sh','start.sh','--check'],cwd=kit,check=True)
        h=digest(start)
        rev='kit-'+h[:16]
        kit.rename(kit.with_name(rev))
        (slot/'active.conf').write_text(f'revision={rev}\nlauncher_sha256={h}\n')
        slot.rename(out)
        print(rev, len(files), 'files', 'removed', len(before)-len(files))


if __name__=='__main__':
    os.umask(0o077)
    cli=argparse.ArgumentParser(description=__doc__)
    for field in ('base','inputs','output'):
        cli.add_argument(field,type=Path)
    cli.add_argument('--kernel',type=Path,required=True)
    cli.add_argument('--base-boot',type=Path,required=True)
    cli.add_argument('--selector',type=Path,required=True)
    args=cli.parse_args()
    build(args.base,args.inputs,args.output,args.kernel,args.base_boot,args.selector)
