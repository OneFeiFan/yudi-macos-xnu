#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Classify passive REC exit samples. Never authorises, stops or starts a guest."""
import argparse
import json
from pathlib import Path
import re

MODULES = {'xnu','yudi_gpu','yudi_scanout','yudi_dma16'}
WORKERS = {'insmod','bridge','host','pool','watch','kernel'}
FAULTS = ('XNU took a fault','XNU panic:', 'guest requested restart','CPU did not leave XNU',
          'linux64_cpu_entry returned','arm_init returned')
HALT = 'guest halted, run ended'


def require(ok,reason):
    if not ok:
        raise ValueError(reason)


def fields(items):
    result = {}
    for item in items:
        k,sep,v = item.partition('=')
        require(sep and k not in result and v,'malformed fields')
        result[k] = v
    return result


def sample(raw):
    lines = raw.splitlines()
    require(lines and lines[-1]=='REC_EXIT_END' and lines[0].startswith('REC_EXIT_V1 '),'incomplete sample')
    h = fields(lines[0].split()[1:])
    require(re.fullmatch(r'[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}-[1-9]\d*',h['session'])
            and re.fullmatch('[0-9a-f]{64}',h['launcher']) and re.fullmatch(r'\d+\.\d+',h['uptime']),
            'identity unavailable')
    modules,workers,mem,events,one,notes,busy = {},{},{},{},{},[],[]
    armed = False
    for line in lines[1:-1]:
        tag,_,row = line.partition(' ')
        if tag in ('MODULE','WORKER','MEM'):
            group = {'MODULE':modules,'WORKER':workers,'MEM':mem}[tag]
            key,*values = row.split()
            require(key not in group and values,'duplicate record')
            group[key] = values
        elif tag=='INS':
            values = fields(row.split())
            name = values['event']
            require(name not in events,'mixed supervisor events')
            events[name] = values
        elif tag=='CAPTURE':
            require(not armed,'second capture in sample')
            armed = row=='1'
        elif tag=='KERNEL':
            require(armed,'unscoped kernel messages')
            notes.append(row)
        elif tag=='BUSY':
            busy.append('trace' if row.startswith('zero-diag-') else row)
        else:
            require(tag in ('KTHREADS','LOAN','GUEST','FIRMWARE') and tag not in one,'ambiguous sample')
            one[tag] = row
    require(set(modules)==MODULES and set(workers)==WORKERS and armed,'missing modules, workers or capture')
    require(one['FIRMWARE'] in ('detached','selected','residual') and one['KTHREADS'].isdigit(),'incomplete residuals')
    require(all(len(items)==2 and (items==['absent','-'] or items[0] in ('coming','live','going','NA'))
                for items in modules.values()),'invalid module state')
    require(events['supervisor_start']['boot_id']==h['session'].rsplit('-',1)[0],'different boot')
    init = events['worker_start']
    require(workers['insmod'][1:]==[init['pid'],init['starttime']],'different loader')
    for w in workers.values():
        require(w==['unknown'] or (len(w)==3 and w[0] in ('present','absent','reused') and
                all(s.isdigit() and int(s)>0 for s in w[1:])),'bad worker')
    counts = [int(x.split()[-1],16) for x in notes if x.startswith('XNU CPUs ')]
    starts = [int(x.split()[-1],16) for x in notes if x.startswith('XNU CPU starts on Linux CPU ')]
    owned = [int(x.split()[-1],16) for x in notes if x.startswith('FKI owned ')]
    require(counts in ([4],[8]) and sorted(starts)==list(range(1,counts[0])) and
            len(owned)==1 and owned[0]>0,'missing session CPU or ownership evidence')
    if 'GUEST' in one:
        params = fields(one['GUEST'].split())
        require(params==dict(cpus=str(counts[0]),first=str(8-counts[0]),park='0'),'guest profile mismatch')
    loan = {}
    if one.get('LOAN','NA')!='NA':
        loan = {k:int(v) for k,v in fields(one['LOAN'].split()).items()}
        require(all(k in loan and loan[k]>=0 for k in ('enabled','stopped','pages','owner','wait_mask','failed')),
                'loan fields missing')
    kib = {k.rstrip(':'):int(v[0]) for k,v in mem.items()}
    require(set(kib)=={'MemAvailable','MemFree'} and min(kib.values())>=0,'memory sample unavailable')
    return dict(h=h,modules=modules,workers=workers,events=events,notes=notes,busy=busy,
                fw=one['FIRMWARE'],threads=int(one['KTHREADS']),loan=loan,kib=kib,
                cpus=counts[0],owned=owned[0],profile='GUEST' in one)


def classify(before,after=None):
    b = before
    a = before if after is None else after
    if after is not None:
        for key in ('launcher','session'):
            require(a['h'][key]==b['h'][key],'different boot, release or owner')
        require(float(a['h']['uptime'])>float(b['h']['uptime']),'clock reset or snapshots reversed')
        require(a['cpus']==b['cpus'] and a['owned']==b['owned'] and
                a['notes'][:len(b['notes'])]==b['notes'],'different kernel lifetime')
        require(all(a['workers'][role][1:]==b['workers'][role][1:] for role in WORKERS),
                'worker identity changed')
    notes = a['notes']
    events = a['events']
    halt = notes.count(HALT)==1
    hooks = [i for i,s in enumerate(notes) if s.startswith('run ended by stage hook')]
    # This is the common return path on clean halt AND on abort.
    joined = len(hooks)==1
    require(not hooks or (joined and (not halt or hooks[0]>notes.index(HALT))),'ambiguous kernel ending')
    exitrow = events.get('worker_exit',{})
    loader = exitrow.get('pid')==events['worker_start']['pid'] and exitrow.get('exit_code')=='0'
    supervisor = events.get('supervisor_exit',{}).get('exit_code')=='0'
    modules = sorted(k for k,v in a['modules'].items() if v[0]!='absent')
    workers = sorted(k for k,v in a['workers'].items() if v[0]=='present')
    unknown = sorted(k for k,v in a['workers'].items() if v[0]=='unknown')
    held = a['loan']
    returned = (a['h']['step'],a['h']['status'],a['h']['reason'])==('return','returned','none')
    faults = [key for key in FAULTS if any(s.startswith(key) for s in notes)]
    result = dict(restart='blocked',cpus=a['cpus'],owned_bytes=a['owned'],halt=halt,
                  loader_zero=loader,supervisor_zero=supervisor,hook_return=joined,
                  returned_receipt=returned,modules=modules,workers=workers,unknown_workers=unknown,
                  kthreads=a['threads'],busy=a['busy'],firmware=a['fw'],loan=held,faults=faults,
                  reclamation='unproven')
    if after is not None:
        result['delta_kib'] = {k:v-b['kib'][k] for k,v in a['kib'].items()}
    if not after and a['profile']:
        result['module_refs'] = {k:v[1] for k,v in a['modules'].items()}
    if faults or a['h']['status']=='failed' or held.get('failed') or b['loan'].get('failed'):
        state = 'fault'
    elif not halt:
        state = ('guest_present' if 'xnu' in modules and 'insmod' in workers and
                 not joined and not exitrow and not returned else 'halt_unconfirmed')
    elif a['threads'] or 'insmod' in workers or held.get('stopped')==0:
        state = 'partial_exit'
    elif modules or workers or a['busy'] or held or a['fw']!='detached' or a['profile']:
        state = 'residual'
    elif not (returned and loader and supervisor and joined) or unknown:
        state = 'incomplete'
    elif after is None or not (b['profile'] and b['workers']['insmod'][0]=='present'
                               and b['fw']=='selected' and
                               all(b['modules'][m][0] in ('coming','live') for m in MODULES) and
                               b['h']['status']=='presented' and HALT not in b['notes'] and
                               not b['events'].get('worker_exit') and b['threads']>=b['cpus']-1):
        state = 'missing_baseline'
    else:
        state = 'exit_complete'
        result.update(restart='requires_original_preflight',reclamation='module_unloaded_bytes_unmeasured')
    return dict(state=state,**result)


def stop_record(text,before,after):
    lines = text.splitlines()
    require(lines.count('REC_HALT_REQUESTED')==1 and lines.count('YUDI_GUEST_HALTED')==1 and
            lines.count('YUDI_RECOVERY_RETURN status=0')==1 and
            lines.index('REC_HALT_REQUESTED')<lines.index('YUDI_GUEST_HALTED')<
            lines.index('YUDI_RECOVERY_RETURN status=0'),'missing positive stop receipt')
    identity = fields(line for line in lines if re.match(r'^(format|launcher_sha256|session|status|step|reason)=',line))
    require(identity==dict(format='YUDI_REC1',launcher_sha256=after['h']['launcher'],
                            session=after['h']['session'],status='returned',step='return',reason='none'),
            'different stop session or failed ownership return')
    stamps = [int(round(float(s.split()[0])*1000)) for s in lines
              if re.fullmatch(r'\d+\.\d+ +\d+\.\d+',s)]
    require(len(stamps)==2 and float(before['h']['uptime'])*1000<=stamps[0]<stamps[1]
            <=float(after['h']['uptime'])*1000,'stop timestamps outside interval')
    return stamps


def resident(text):
    files = {}
    for row in text.splitlines():
        if row.startswith('REC_FILE_CACHE '):
            value = fields(row.split()[1:])
            size = int(value['size_bytes'])
            current = int(value['resident_kib'])
            require(size not in files and value['changed']=='0' and value['page_bytes']=='4096'
                    and 0<=current<=(size+4095)//4096*4,'changed or ambiguous file sample')
            files[size] = (int(value['boot_ms']),current)
    mem = {}
    for key,n in re.findall(r'(?m)^(MemTotal|MemFree|MemAvailable|Cached|AnonPages): +([0-9]+) kB$',text):
        require(key not in mem,'duplicate memory sample')
        mem[key] = int(n)
    require(files and len(mem)==5,'missing residency or memory sample')
    return files,mem


def residency(live,returned,stamps):
    files,mem = resident(live)
    final,after = resident(returned)
    require(mem['MemTotal']==after['MemTotal'] and files.keys()==final.keys() and
            max(v[0] for v in files.values())<=stamps[0] and min(v[0] for v in final.values())>=stamps[1],
            'mismatched file samples or order')
    # These two existing logs do not carry a boot ID or file identity.
    return dict(scope='time_and_size_only',by_size_delta_kib={k:final[k][1]-v[1] for k,v in files.items()},
                system_delta_kib={k:after[k]-v for k,v in mem.items() if k!='MemTotal'})


def historical(text):
    """Legacy records cannot prove identity, worker teardown or reclamation."""
    free = [int(v) for v in re.findall(r'(?m)^MemFree:\s+(\d+) kB',text)]
    return dict(state='unpaired_history',restart='blocked',halt='xnu: '+HALT in text,
                stop_receipt='YUDI_GUEST_HALTED' in text,
                loader_zero=bool(re.search(r'event=worker_exit pid=\d+ exit_code=0\b',text)),
                fault=any('xnu: '+k in text for k in FAULTS),
                free_delta_kib=free[1]-free[0] if len(free)==2 else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('before',type=Path)
    parser.add_argument('after',type=Path,nargs='?')
    parser.add_argument('--history',action='store_true')
    parser.add_argument('--stop',type=Path,help='matching explicit stop receipt')
    parser.add_argument('--resident',nargs=2,type=Path,metavar=('LIVE','RETURNED'))
    args = parser.parse_args()
    try:
        data = args.before.read_text(errors='replace')
        if args.history:
            require(not (args.after or args.stop or args.resident),'history expects one log')
            result = historical(data)
        else:
            before = sample(data)
            after = sample(args.after.read_text()) if args.after else None
            result = classify(before,after)
            require(not args.resident or args.stop,'residency needs matching stop timestamps')
            if args.stop:
                require(after,'stop receipt requires an after snapshot')
                stamps = stop_record(args.stop.read_text(),before,after)
                result['stop_window_ms'] = stamps[1]-stamps[0]
            if args.resident:
                result['memory_context'] = residency(*(p.read_text() for p in args.resident),stamps)
    except (KeyError,ValueError,IndexError,OSError) as exc:
        result = dict(state='incomplete',restart='blocked',reason=str(exc))
    print(json.dumps(result,sort_keys=True,indent=2))
    return 0 if result['state']=='exit_complete' else 2


if __name__=='__main__':
    raise SystemExit(main())
