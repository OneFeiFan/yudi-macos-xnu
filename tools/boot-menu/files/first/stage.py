#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""One optional, read-only first fetch. Never patch the paired FILE-9 tree in place."""
import argparse
import difflib
import hashlib
from pathlib import Path
import runpy
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
BASE=HERE.parent
FILES=BASE.parent/'rec-files.py'
XML='theme/portrait_hdpi/pages/reboot.xml'


def checked(file,digest):
    buf=file.read_bytes()
    if hashlib.sha256(buf).hexdigest()!=digest:
        raise ValueError('Unmatched FILE-9 source '+file.name)
    return buf.decode()


def edit(s,a,b):
    if s.count(a)!=1:
        raise ValueError('Expected one FILE-9 anchor')
    return s.replace(a,b)


def stage(src,dest,client=None):
    a=checked(src/'authorize.c','77776ce2636cf3e66dadf340c4af14d9ce1a9d4c654d395e76939202a700b6d2')
    x=checked(src/'exchange.c','91dddbdf2d975ff5b634fd3ea66ed123e0d6788c5206963b44e4a185fa8dc638')
    main='int main(int argc,char **argv) {'
    a=edit(a,main,main+'''
    if (argc==4 && !strcmp(argv[1],"first")) {
        first_only=true;
        argv[1]="send";
    }''')
    main='int main(int argc, char **argv) {'
    x=edit(x,main,'#include "read-only.h"\n\n'+main)
    before='    if (!request(receive, token, &bytes, hash)) goto done;'
    x=edit(x,before,'''    if (first_only) {
        if (!receive && first_download(file,token,hash,st.st_size)) rc=0;
        goto done;
    }
'''+before)
    data=runpy.run_path(str(FILES))['finder'](client)
    size=len(data)
    if not 0<size<=1048576:
        raise ValueError('Unexpected finder resource size')
    dest.mkdir()
    (dest/'authorize.c').write_text(a)
    (dest/'exchange.c').write_text(x)
    (dest/'archive.h').write_text(f'''#define FIRST_SIZE {size}
#define FIRST_LENGTH "{size}"
#define FIRST_SHA "{hashlib.sha256(data).hexdigest()}"
''')
    (dest/'Yudi-Exchange.zip').write_bytes(data)


def chooser(s):
    s=edit(s,'    bool sending=false,','    bool first=false, sending=false,')
    s=edit(s,'        sending=false; name.clear();','        first=false; sending=false; name.clear();')
    method='    bool visible() const {'
    s=edit(s,method,'''    bool choose_first() {
        // Generate the same short-lived, user-confirmed ticket as an export.
        if (!choose("")) return false;
        name="Yudi-Exchange.zip";
#ifdef YUDI_PICK_TEST
        int dir=folder("./runtime");
        uid_t owner=geteuid();
#else
        int dir=folder(runtime);
        uid_t owner=0;
#endif
        struct stat d{};
        if (dir>=0 && !fstat(dir,&d) && d.st_uid==owner && !(d.st_mode&0022))
            selected=openat(dir,name.c_str(),O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
        drop(dir);
        if (selected<0 || fstat(selected,&chosen) || !regular(chosen) ||
            chosen.st_uid!=owner || (chosen.st_mode&0777)!=0644 ||
            !chosen.st_size || chosen.st_size>1048576) { clear();return false; }
        first=sending=true;
        return true;
    }
'''+method)
    if s.count('sending?"send":"receive"')!=2:
        raise ValueError('Changed controller arguments')
    return s.replace('sending?"send":"receive"','first?"first":sending?"send":"receive"')


def menu(src,out):
    gui=src/'gui'
    before={k:(gui/k).read_text() for k in (XML,'gui.cpp','text.cpp','pick.hpp')}
    after=before.copy()
    after['pick.hpp']=chooser(before['pick.hpp'])
    driver=edit(before['gui.cpp'],'if (arg=="select" || arg=="inbox")',
                'if (arg=="select" || arg=="inbox" || arg=="first")')
    select='        if (arg=="select") {'
    after['gui.cpp']=edit(driver,select,'''        if (arg=="first") {
            if (!p.choose_first()) {
                gui_err("yudi_first_missing=Read-only Finder package unavailable.");
                return 1;
            }
            return gui_changePage("yudi_pick_review");
        }
'''+select)
    m=before[XML]
    begin='                <listitem name="macOS · 发送一份文档">'
    item=m[m.index(begin):]
    item=item[:item.index('</listitem>')+len('</listitem>')]
    first=edit(edit(item,'发送一份文档','首次领取助手'),'>select<','>first<')
    m=edit(m,item,first+'\n'+item)
    m=edit(m,'进入桌面后打开 Exchange.command','YUDI_PRIVATE_HELP')
    m=edit(m,'15 分钟内连接，传输限时 90 秒。','YUDI_PRIVATE_MORE')
    after[XML]=m
    ET.fromstring(m)
    marker='            p.sending ? "发送到 macOS" :'
    after['text.cpp']=edit(before['text.cpp'],marker,'''            mText=="YUDI_PRIVATE_HELP" ? (p.first ? "curl -q --noproxy '*' -fu yudi -OJ" : "进入桌面后打开 Exchange.command") :
            mText=="YUDI_PRIVATE_MORE" ? (p.first ? "http://192.168.77.4:8080/get" : "15 分钟内连接，传输限时 90 秒。") :
            p.first ? "15 分钟内在终端输入下方两行，用空格相连" :
'''+marker)
    with out.open('x') as patch:
        for k,new in after.items():
            patch.writelines(difflib.unified_diff(before[k].splitlines(True),new.splitlines(True),
                                                   'a/gui/'+k,'b/gui/'+k))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('operation',choices=('menu','stage'))
    cli.add_argument('source',type=Path)
    cli.add_argument('output',type=Path)
    cli.add_argument('--desktop-client',type=Path)
    args=cli.parse_args()
    if args.operation=='stage':
        stage(args.source,args.output,args.desktop_client)
    elif args.desktop_client:
        cli.error('client input is only for stage')
    else:
        menu(args.source,args.output)
