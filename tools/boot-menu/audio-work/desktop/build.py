#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link one offline desktop KC with XnuShm. Never author an installation receipt."""
import argparse
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory

HERE=Path(__file__).resolve().parent
MENU=HERE.parents[1]
ROOT=MENU.parents[1]
DESK=MENU/'wifi/desktop'
OWNER=ROOT/'tools/boot-native/audio-owner'
D=runpy.run_path(str(DESK/'paired.py'))
K=runpy.run_path(str(OWNER/'link-kc.py'))
PAIR,P,R=(D[n] for n in ('PAIR','P','R'))
sha,need,read,encoded=(R[n] for n in ('sha','require','read','encoded'))
OBJECT='8e0501aa1cb3c2d38309f27790f6147d794ccbe50f3f52283656825149aad9de'
PROBE='ba331465e358dc283cb5edd70baaeda597ff9d38310feb9563afc5964297b5fe'
SHM=K['SHM']


def inputs():
    names=[HERE/'build.py',MENU/'wifi/desktop/paired.lock.json',MENU/'wifi/route-guest.lock.json',
           MENU/'power-wake/pair.py',MENU/'power-wake/joint.lock.json',
           MENU/'wifi/build-scan-kc.py',ROOT/'tests/test_fox_audio_owner.py']
    names.extend(OWNER/x for x in ('link-kc.py','XnuShm.patch','audio-abi.h'))
    return {str(p.relative_to(ROOT)):sha(p) for p in names}


def require_eight(image):
    names=[R['PREFIX']+k for k in K['BASE']]
    need(len(image.entries)==83 and [n for n in image.entries if n.startswith(R['PREFIX'])]==names
         and SHM not in K['registrations'](image),'expected eight unmodified desktop drivers')


def check_base(a,parser):
    kernel=a.kit/'kernel'
    K['check_kit'](kernel,a.stock)
    route=R['verify'](kernel,a.route,a.pen,variant=R['RESUME'])
    power=PAIR['verify'](a.kit,a.power)
    lock=PAIR['desktop_pair'](a.desktop,a.ui)
    desktop=read(a.desktop/'desktop.json')
    need(desktop['inputs']==D['inputs']() and desktop['station']==D['STATION']
         and desktop['parent_kc']==power['kc'] and route['kc']==power['route']
         and route['pair']==power['pen'] and route['inputs']==R['_sources'](R['RESUME']),
         'inconsistent pinned sources')
    need(sha(a.recipe)==K['RECIPE'] and sha(a.object)==OBJECT,'wrong audio spec or object')
    for folder in (a.power,a.desktop):
        require_eight(parser((folder/'kc.bin').read_bytes()))
    need(R['inspect'](kernel,a.desktop,a.power,parser)==desktop['slots']==route['slot_checks'],
         'changed base slots')
    return route,power,desktop,lock


def projected_driver(work, name, spec, source, expected):
    obj=work/(name+'.o')
    obj.write_bytes(source.read_bytes())
    need(sha(obj)==expected,'wrong object '+name)
    objects=work/(name+'-objects.json')
    objects.write_bytes(encoded([str(obj)]))
    spec['objects']=str(objects)
    (work/(name+'.json')).write_bytes(encoded(spec))


def compile_desktop(a,work,route,power):
    kernel=a.kit/'kernel'
    (work/'input').mkdir()
    obj,driver=P['guest'](work/'input',a.tree,a.net)
    need(driver==power['input'],'power or HID changed')
    spec=read(kernel/'drivers/XnuInput.json')
    need(spec==read(P['INPUT']/'XnuInput.json') and spec['vtable'].pop('ignore_slots',[])==[16],
         'unreviewed HID vtable')
    projected_driver(work,'pen',spec,obj,driver['object'])
    projected_driver(work,'XnuShm',read(a.recipe),a.object,OBJECT)
    # Apply the full desktop overlay first. Add the ninth recipe only in
    # the disposable compiler, after its eight-driver and pen checks.
    folder=runpy.run_path(str(DESK/'stage.py'))['stage'](work/'tree')
    compiler=folder/'controller-abi.py'
    need(sha(compiler)==PROBE and compiler.resolve().is_relative_to(work),'changed desktop compiler')
    mark="    drivers[meta['drivers'].index('XnuInput')] = str(work/'pen.json')"
    compiler.write_text(P['replace'](compiler.read_text(),mark,
                                     mark+"\n    drivers.append(str(work/'XnuShm.json'))"))
    report=runpy.run_path(str(compiler))['compile_probe'](kernel,a.stock,a.tree,a.net,work,skywalk=True)
    expected={**route['objects'],'station-probe.o':D['STATION']}
    need(report['objects']==expected and report['transport']==route['transport']
         and report['prelink_count']==route['prelink_count']+1
         and report['prelink_personalities']==['XnuEthernet','YudiWifiAbi']
         and report['vtable_report']==route['vtable_report'],'desktop linking changed an earlier driver')
    return dict(probe=PROBE,projected_probe=sha(compiler),network=expected,
                power=driver['object'],audio=OBJECT)


def check_append(before,after):
    need(list(after.entries)==[*before.entries,SHM] and
         all(after.entries[k]==v for k,v in before.entries.items()),'changed fileset or driver order')
    rows=K['registrations'](after)
    need({k:v for k,v in rows.items() if k!=SHM}==K['registrations'](before),
         'previous registration changed')
    return rows


def compare(a,parser,kc,desktop,offsets):
    before=parser((a.desktop/'kc.bin').read_bytes())
    after=parser(kc.read_bytes())
    rows=check_append(before,after)
    recipe=read(a.recipe)
    segments=K['registration'](after,recipe,rows)
    # Compare all eight drivers, allowing only same-target chain extensions
    # from the last original driver into the newly appended driver.
    areas=[(seg['va'],seg['va']+seg['filesize']) for key in (R['PREFIX']+'XnuInput',SHM)
           for seg in after.macho(key)['segments'] if seg['name'] in ('__DATA','__DATA_CONST')]
    lo,hi=min(a for a,b in areas),max(b for a,b in areas)
    sites={s[0]:s for s in after.chained_sites() if lo<=s[0]<hi and any(a<=s[0]<b for a,b in areas)}
    edges,text,added=K['compare'](before,after,segments,sites)
    K['kmod'](segments,sites,offsets,recipe)
    need(R['slot_check'](after)==desktop['slots'],'network or HID slots changed')
    need(P['check_battery'](a.kit/'kernel',kc)==desktop['battery'],'battery ABI changed')
    return dict(entries=len(after.entries),prelink=len(rows),audio_fixups=len(added),
                input_chain_edges=edges,unchanged_text_exec=text,slots=desktop['slots'],
                battery=desktop['battery'],personality=recipe['personalities'],kpis=recipe['libraries'])


def build(a):
    output=a.output
    need(ROOT/'out' in output.parents and not output.exists()
         and all(not output.is_relative_to(p) for k,p in vars(a).items() if k!='output'),
         'fresh separate out/ directory required')
    output.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    recipe=inputs()
    kernel=a.kit/'kernel'
    R['kernel_info'](kernel)
    parser=runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
    route,power,desktop,lock=check_base(a,parser)
    imports,offsets=K['object_info'](kernel,a.object)
    with TemporaryDirectory(dir=output.parent) as td:
        work=Path(td)
        result=work/'result'
        result.mkdir(mode=0o700)
        objects=compile_desktop(a,work,route,power)
        kc=result/'kc.bin'
        (work/'test.kc').rename(kc)
        kc.chmod(0o600)
        evidence=compare(a,parser,kc,desktop,offsets)
        need(inputs()==recipe and PAIR['verify'](a.kit,a.power)==power
             and PAIR['desktop_pair'](a.desktop,a.ui)==lock and D['inputs']()==desktop['inputs']
             and R['_sources'](R['RESUME'])==route['inputs'] and sha(a.recipe)==K['RECIPE']
             and sha(a.object)==OBJECT and sha(a.stock)==route['stock'],'input changed during link')
        evidence.update(schema='audio-desktop-offline-v1',installable=False,deployed=False,
                        kc=sha(kc),desktop=lock,power=power['kc'],objects=objects,imports=imports,
                        kit=route['kit_manifest'],stock=route['stock'],recipe=K['RECIPE'],inputs=recipe)
        (result/'audio-desktop.json').write_bytes(encoded(evidence))
        result.rename(output)
        print('Offline desktop + XnuShm',evidence['kc'],'fileset',evidence['entries'],
              'prelink',evidence['prelink'],'unchanged executable sections',len(evidence['unchanged_text_exec']))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','desktop','ui','recipe','object','output'):
        cli.add_argument(name,type=Path)
    args=cli.parse_args()
    need(not args.output.is_symlink(),'symlinked destination')
    build(argparse.Namespace(**{k:p.resolve() for k,p in vars(args).items()}))
