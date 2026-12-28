#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the pinned FILE-9 sources. No alteration of existing kits."""
import argparse
from hashlib import sha256
from pathlib import Path
import runpy
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
FILES = HERE.parents[1]/'files'
ROOT = FILES.parents[2]


def read(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest()!=digest:
        raise ValueError('rebase '+path.name)
    return data.decode()


def edit(s,a,b):
    if s.count(a)!=1:
        raise ValueError('wrong anchor '+a[:44])
    return s.replace(a,b)


def launcher(menu,out):
    # Reuse the existing stat, without a new path lookup. The shell retains
    # only the FS identity and strips it from normal preflight output.
    s=read(menu/'yudi-storage.sh','f17151acdad0234525b808b7f45bdfa8084537ab454b5a67da8e36fb7b49208c')
    s=edit(s,"stat -c '%s %b'", "stat -c '%s %b %d'")
    s=edit(s,'split(backing,b," ")==2','split(backing,b," ")==3')
    s=edit(s,'            hole=b[1]',"""            if (valid(b[3])) volume=b[3]
            hole=b[1]""")
    s=edit(s,"awk -v fs=",'''awk -v volume=0 -v opt="${YUDI_REC_SPACE_REQUEST:-0}" -v fs=''')
    s=edit(s,'        exit rc','''        if (rc==0 && opt=="1") printf "YUDI_VOLUME=%s\\n",volume
        exit rc''')
    (out/'yudi-storage.sh').write_text(s)
    r=read(menu/'yudi-recovery.sh','3f9e14d51463d1f8aa13e9221022ac278249fc5540ba29f310c512ed71548719')
    r=edit(r,'''sh "$bin/yudi-storage.sh" "$release" "$disk" || {
    case $? in''','''space_rc=0
space_report=$(YUDI_REC_SPACE_REQUEST=1 sh "$bin/yudi-storage.sh" "$release" "$disk") || space_rc=$?
YUDI_REC_VOLUME=$(printf '%s\\n' "$space_report" | sed -n 's/^YUDI_VOLUME=\\([0-9][0-9]*\\)$/\\1/p')
case "$YUDI_REC_VOLUME" in ''|*[!0-9]*) YUDI_REC_VOLUME=0 ;; esac
printf '%s\\n' "$space_report" | sed '/^YUDI_VOLUME=/d'
if [ "$space_rc" != 0 ]; then
    case "$space_rc" in''')
    r=edit(r,'''        *) error storage 74 ;;
    esac
}''','''        *) error storage 74 ;;
    esac
fi''')
    r=edit(r,'sh "$release/start.sh" "$tag" recovery 8>&-',
           'YUDI_REC_VOLUME=$YUDI_REC_VOLUME sh "$release/start.sh" "$tag" recovery 8>&-')
    for name in ('yudi-recovery.sh','yudi-storage.sh'):
        if name=='yudi-recovery.sh':
            (out/name).write_text(r)
        subprocess.run(['sh','-n',out/name],check=True)


def net(src):
    owner=read(FILES/'owner.h','b94a1391df3bad24740adccfe659d4195119721aa74e9c87349c5da37450577a')
    # Extend only the existing inherited 13/6 byte local record. No network
    # packet supplies either value. A volume mismatch returns zero, not low.
    owner=edit(owner,'''    if (b[0]=='G') {''','''    if (b[0]=='V') {
        if (!id || id!=loop->generation || s->phase!=RF_OPEN || !s->guest_fin ||
            s->host_fin || end<=0) goto fail;
        memmove(b+2,b+1,4);
        b[1]=((uint64_t)end==rec_work_volume);
        if (send(loop->control,b,6,MSG_DONTWAIT|MSG_NOSIGNAL)==6) return true;
        goto fail;
    }
    if (b[0]=='G') {''')
    (src/'owner.h').write_text(owner)
    n=read(src/'xnu_net.c','51443b9962ddf99f8b9fdf2a757616600b470a5ed926ddc116814829af143066')
    n=edit(n,'#include "owner.h"','''static uint64_t rec_work_volume;
#include "owner.h"''')
    n=edit(n,'    if (exchange && follow && !pick_join()) exchange=false;', '''    if (exchange && follow && !pick_join()) exchange=false;
    if (exchange && follow) {
        const char *v=getenv("YUDI_REC_VOLUME");
        if (v && *v && *v!='0' && strlen(v)<=10 && strspn(v,"0123456789")==strlen(v)) {
            uint64_t value=strtoull(v,NULL,10);
            if (value<=UINT32_MAX) rec_work_volume=value;
        }
    }''')
    (src/'xnu_net.c').write_text(n)


def server(src):
    w=read(HERE.parent/'host/wire.patch','e21cd9f96471d5d7cbc14e2a329fb00f6050618d35e7327b6b4ca7900edf5bab')
    level=w[w.index('+static unsigned ys_level('):w.index('+// The read-only XNU')]
    (src/'threshold.h').write_text('\n'.join(line[1:] for line in level.splitlines())+'\n')
    shutil.copyfile(HERE/'space.h',src/'space.h')
    x=read(src/'exchange.c','91dddbdf2d975ff5b634fd3ea66ed123e0d6788c5206963b44e4a185fa8dc638')
    x=edit(x,'// Single exact HTTP subset.', '#include "space.h"\n\n// Single exact HTTP subset.')
    x=edit(x,r'''    return !strcmp(p, "\r\nConnection: close\r\n\r\n");''',r'''    if (!receive && !strcmp(p, "\r\nX-Yudi-Space: 1\r\nConnection: close\r\n\r\n")) {
        ask_space=true;
        return true;
    }
    return !strcmp(p, "\r\nConnection: close\r\n\r\n");''')
    x=edit(x,'    char b[256];',r'''    char b[256];
    if (ask_space && !receive) {
        int count=snprintf(b,sizeof b,"HTTP/1.1 200 OK\r\nContent-Length: %zu\r\n" HASH_KEY
                           "%s\r\nX-Yudi-Space: %u\r\nConnection: close\r\n\r\n",bytes,digest,reading);
        return count>0 && count<(int)sizeof(b) && send_all(b,count);
    }''')
    x=edit(x,'get_bytes(&extra, 1) == 0 && reply(false,','get_bytes(&extra, 1) == 0 && (!ask_space || sample_space(file)) && reply(false,')
    (src/'exchange.c').write_text(x)
    a=read(src/'authorize.c','77776ce2636cf3e66dadf340c4af14d9ce1a9d4c654d395e76939202a700b6d2')
    a=edit(a,'static void revoke_grant(void) {',"""static int same_volume(uint64_t device) {
    if (!issued || lost || revoked) return -1;
    return command('V',serial,device);
}

static void revoke_grant(void) {""")
    (src/'authorize.c').write_text(a)


def client(dest):
    script=read(FILES/'choose.pl','e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64')
    script=edit(script,"sub transfer {",r'''my $space_note = '';
sub review_space {
    my ($level, $started) = @_;
    my $elapsed = time - $started;
    $level=0 if $elapsed<0 || $elapsed>5;
    if ($level==1) {
        $space_note = '收件开始时，平板工作盘所在分区可用空间大于 1 GiB。';
        return;
    }
    my $text = $level==3 ? '平板工作盘所在分区可用空间至多 256 MiB。建议取消，先保留原件。' :
               $level==2 ? '平板工作盘所在分区可用空间至多 1 GiB。请先保留原件。' :
                           '暂时无法测量平板工作盘所在分区的余量。';
    # Fixed prompts only. No file name, device ID or bytes from the network.
    my $reply = dialog('set d to display dialog "'.$text.
        '此项不能代替 macOS 用户卷余量。继续接收这份文件吗？" buttons {"取消","继续接收"} default button 1 giving up after 15' . "\n" .
        'if gave up of d then return "stop"' . "\n" .
        'if button returned of d is "继续接收" then return "proceed"' . "\n" .
        'return "stop"');
    die "space_cancel\n" unless $reply =~ /\Aproceed\n?\z/;
    $space_note = $text;
}
sub transfer {''')
    script=edit(script,"    my $method = $send ?",'''    my $space_start=time;
    my $method = $send ?''')
    script=edit(script,r'''($send ? "X-Yudi-SHA256: $hash\r\n" : '')''',
                       r'''($send ? "X-Yudi-SHA256: $hash\r\n" : "X-Yudi-Space: 1\r\n")''')
    script=edit(script,r'''    die unless $header =~ m{\AHTTP''',r'''    my $level;
    if (!$send) {
        die "space_pair\n" unless $header =~ s/\r\nX-Yudi-Space: ([0-3])\r\nConnection: close\r\n\r\n\z/\r\nConnection: close\r\n\r\n/;
        $level=$1;
    }
    die unless $header =~ m{\AHTTP''')
    script=edit(script,'''        receive($socket, $path, $leaf, $bytes, $digest);''',
                       '''        review_space($level,$space_start);
        receive($socket, $path, $leaf, $bytes, $digest);''')
    script=edit(script,'        return 6 if $reason',r'''        return 7 if $reason eq "space_cancel\n";
        return 8 if $reason eq "space_pair\n";
        return 6 if $reason''')
    script=edit(script,"        $rc == 6 ?",'''        $rc == 7 ? '本次未接收文件，原件保留。' :
        $rc == 8 ? '未收到配套的空间读数。请确认平板和收件助手版本。' :
        $rc == 6 ?''')
    script=edit(script,'    system \'/usr/bin/osascript\',','    $note .= $space_note if !$rc;\n    system \'/usr/bin/osascript\',')
    dest.mkdir()
    (dest/'choose.pl').write_text(script)
    command=read(FILES/'Exchange.command','95c478e326bc4e2c0931b9b431a59fefda5e2f3c32d31f9a7ea888689e0ff8e6')
    path=dest/'Space-Exchange.command'
    path.write_text(command)
    path.chmod(0o755)
    shutil.copyfile(ROOT/'LICENSE',dest/'LICENSE')
    subprocess.run(['perl','-c',dest/'choose.pl'],check=True)


def main(image,out):
    if out.resolve()!=out or not out.is_relative_to(ROOT/'out') or out.exists() or out.is_symlink():
        raise ValueError('new output under out/ required')
    out.mkdir(mode=0o700)
    src=out/'sources'
    read(FILES/'pick-stage.py','75de567dc7aa329fb44ff0df8d07f634f8509c6db92e14d66256de8bda577fab')
    runpy.run_path(str(FILES/'pick-stage.py'))['stage'](src)
    launcher(image/'kit/device/xiaomi/yudi/recovery/root/system/bin',out)
    server(src)
    net(src)
    client(out/'Yudi-Space')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    main(args.image.absolute(),args.out.absolute())
