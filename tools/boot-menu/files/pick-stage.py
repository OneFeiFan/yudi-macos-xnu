#!/usr/bin/env python3
"""Apply FILE-8 only in a fresh staging directory, never over a paired source."""
from pathlib import Path
import hashlib
import subprocess
import sys

HERE = Path(__file__).resolve().parent
NET = HERE.parents[1]/'installer/network'
WIFI = HERE.parent/'wifi'


def read(path, digest=None):
    content=path.read_bytes()
    if digest and hashlib.sha256(content).hexdigest()!=digest:
        raise ValueError('Unmatched source: '+path.name)
    return content.decode()


def edit(s, key, new):
    if s.count(key)!=1:
        raise ValueError('Unsupported source anchor')
    return s.replace(key,new)


def patch(folder, source):
    subprocess.run(['patch','-s','--batch','--fuzz=0','--no-backup-if-mismatch','-p1'],
                   input=source.read_bytes(),cwd=folder,check=True)


def stage(out):
    out.mkdir()
    (out/'xnu_net.c').write_text(read(NET/'xnu_net.c',
        '3cb06df7d1f88679ccf9ba69a83b266321ebf319ebbd3913d2cfb0569125cad7'))
    (out/'rec-files-route.h').write_text(read(NET/'rec-files.h'))
    patch(out,HERE/'xnu-net-flow.patch')
    patch(out,WIFI/'xnu-net-route.patch')
    patch(out,HERE/'rec-files-route.patch')
    p=out/'xnu_net.c'
    s=edit(read(p),'#include "owner.h"','#include "owner.h"\n#include "pick-net.h"')
    s=edit(s,'    if (follow) {\n#ifdef YUDI_FILES_TEST', '''    if (exchange && follow && !pick_join()) exchange=false;
    if (follow) {
#ifdef YUDI_FILES_TEST''')
    # Fallback must never turn an unavailable exchange into the DHCP fixture.
    s=edit(s,'fixture = argc == 4 && !exchange;', 'fixture = argc == 4 && !strcmp(argv[3], "--dhcp-fixture");')
    s=edit(s,'        slirp_pollfds_poll(guest, 0, ready, NULL);',
           '        pick_dispatch(&files,guest);\n        slirp_pollfds_poll(guest, 0, ready, NULL);')
    s=edit(s,'                if (!rf_admit(&files, frame, size,', '''                if (pick_hold(&files,frame,size)) continue;
                if (!rf_admit(&files, frame, size,''')
    # rf_attach registers the alias last. If the private owner directory
    # is no longer safe, leave the file guard closed and keep DHCP alive.
    s=edit(s,'            slirp_cleanup(guest);\n            return 3;',
           '            close(3);\n            fprintf(stderr, "YUDI_FILE_UNAVAILABLE\\n");')
    p.write_text(s)
    # Only this variant receives the one code already displayed and approved
    # in the local UI. No key material in arguments, process logs or files.
    s=read(HERE/'exchange.c','b9ecbbd5c819520714a620c9c0d2ec7b7fac599af3811fff535b4b94c7e010a6')
    a=s.index('    unsigned char rnd[8];')
    b=s.index('    close(4);',a)
    s=s[:a]+'''    char token[17] = {0};
    if (!wait_io(4,POLLIN) || read(4,token,16)!=16 ||
        strspn(token,"0123456789abcdef")!=16 || !issue_grant()) goto done;
'''+s[b:]
    (out/'exchange.c').write_text(s)
    s=read(HERE/'authorize.c','7c6f8c0aaecdb60da2dfa94b2546d0946b4298aaa7c35e934cb0f13783075c6e')
    (out/'authorize.c').write_text(edit(s,'pipe_end(4,O_WRONLY)','pipe_end(4,O_RDONLY)'))
    s=read(WIFI/'guest.sh','0d7674f745487bb1a0a6c718f87cf453efb33e73d1d1bda80a5cc2a4015f844b')
    command='"$PWD/ld-linux-aarch64.so.1" --library-path "$PWD" "$here/xnu-net" 192.168.77.3 --rec-dns'
    # One program, one network loop with an optional local one-shot grant.
    (out/'guest.sh').write_text(edit(s,command,'''set --
if [ -S /tmp/yudi-file-pick/owner ]; then set -- --file-flow; fi
'''+command+' "$@"'))


if __name__=='__main__':
    stage(Path(sys.argv[1]))
