# SPDX-License-Identifier: GPL-3.0-or-later
"""Read the final full REC kit, never execute or select it."""
from hashlib import sha256
import re
import tarfile


def require(test, error):
    if not test:
        raise ValueError(error)


def read_kit(archive, work):
    # Read each regular member once. Materialise only the two fixed names
    # needed for ELF and Mach-O analysis; never extract tar-supplied paths.
    files = {}
    text = {}
    fixed = {'modules/xnu.ko':'xnu.ko', 'firmware/kc.bin':'kc.bin'}
    with tarfile.open(archive,'r|gz') as stream:
        for member in stream:
            name = member.name.removeprefix('./')
            if member.isdir() and name=='.':
                continue
            require(name and not name.startswith('/') and all(
                p not in ('','.','..') for p in name.split('/')), 'invalid kit member')
            if member.isdir():
                continue
            require(member.isfile() and name not in files and name!='COPY-FROM',
                    'need a complete kit with unique regular members')
            inp = stream.extractfile(member)
            h = sha256()
            if name in fixed:
                with (work/fixed[name]).open('xb') as f:
                    for block in iter(lambda:inp.read(262144),b''):
                        h.update(block)
                        f.write(block)
            elif name in ('start.sh','start-main.sh','boot-probe.sh','sha256.installed'):
                require(member.size<=1048576,'oversized launcher metadata')
                raw = inp.read()
                text[name] = raw.decode('utf8')
                h.update(raw)
            else:
                for block in iter(lambda:inp.read(262144),b''):
                    h.update(block)
            files[name] = h.hexdigest()
    return files,text


def binding(files,text,launcher,config):
    require(files['start.sh']==launcher, 'wrong launcher')
    first = text['start.sh'].splitlines()
    require(first.count('test "$(sha256sum sha256.installed | cut -d \' \' -f1)" = '+
                        files['sha256.installed'])==1 and
            'sha256sum -c sha256.installed >/dev/null' in first and
            'exec /system/bin/sh "$here/start-main.sh" "$@"' in first, 'unbound manifest or main')
    covered = {}
    for line in text['sha256.installed'].splitlines():
        value,sep,key = line.partition('  ')
        require(sep and key not in covered and re.fullmatch('[0-9a-f]{64}',value),'bad manifest row')
        covered[key] = value
    require(covered=={k:v for k,v in files.items() if k not in ('start.sh','sha256.installed')},
            'archive and manifest differ')
    main = text['start-main.sh'].splitlines()
    require('repair=$here' in main and
            main.count('launch insmod "$base.boot.log" sh "$repair/boot-probe.sh" desktop')==1,
            'desktop does not launch the expected probe')
    probe = text['boot-probe.sh']
    for k in ('modules/xnu.ko','firmware/kc.bin'):
        pin = 'test "$(sha256sum "$here/'+k+'" | cut -d \' \' -f1)" = '+files[k]+' || fail '
        require(sum(line.startswith(pin) for line in probe.splitlines())==1,'probe mismatch '+k)
    require('    desktop) single= ;;' in probe and '    install|restore) single=-s ;;' in probe,
            'unknown desktop selection')
    loads = [s for s in probe.splitlines() if s.startswith('exec insmod ')]
    require(len(loads)==1 and loads[0].startswith('exec insmod "$here/modules/xnu.ko" ') and
            ' "$@" image=kc.bin ' in loads[0], 'unrecognised module or image selection')
    profile = '''rec_cpus=4
rec_first=4
if [ -z "$single" ]; then
    rec_cpus=8
    rec_first=0
fi'''
    if ' cpus="$rec_cpus" cpu_first="$rec_first" park_secondaries=0 "$@" ' in loads[0]:
        require(probe.count(profile)==1 and len(re.findall(r'(?m)^ *rec_(?:cpus|first)=',probe))==4,
                'unexpected REC CPU profile')
        desktop = (8,0)
    else:
        require(' cpus=4 cpu_first=4 "$@" ' in loads[0],'unknown CPU arguments')
        desktop = (4,4)
    # Only the reviewed probe layout is supported. A second module argument
    # elsewhere in the argument block or forwarded via set -- needs review.
    args = probe[probe.index('set -- '):]
    for key in ('cpus','cpu_first','park_secondaries','monitor_cpu','cpumask'):
        require(len(re.findall(r'(?<!\w)'+key+r'=',args.replace(
            'echo "FKI_REC_CPU cpus=$rec_cpus cpu_first=$rec_first"','')))==
            int(' '+key+'=' in loads[0]),'multiple or unexpected '+key+' arguments')
    require(desktop==(config['cpus'],config['cpu_first']), 'packed desktop does not match requested CPUs')
    return dict(launcher=launcher,manifest=files['sha256.installed'],members=len(files),
                checked=len(covered),probe=files['boot-probe.sh'],main=files['start-main.sh'],
                module=files['modules/xnu.ko'],kc=files['firmware/kc.bin'],
                desktop=list(desktop),install_restore=[4,4])


def read(prepared,work,config,digest):
    match = re.fullmatch(r'revision=(kit-[0-9a-f]{16})\nlauncher_sha256=([0-9a-f]{64})\n?',
                         (prepared/'candidate.conf').read_text())
    require(match and match[1]=='kit-'+match[2][:16],'invalid kit identity')
    archive = prepared/(match[1]+'.tar.gz')
    require(archive.is_file() and not archive.is_symlink(),'need regular prepared archive')
    files,text = read_kit(archive,work)
    result = binding(files,text,match[2],config)
    result.update(archive=digest(archive),revision=match[1])
    return result
