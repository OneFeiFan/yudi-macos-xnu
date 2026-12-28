// SPDX-License-Identifier: MIT
#include <cassert>
#include "wcl-scan.h"
#include "menu-open.inc"
#include "menu.inc"

int main()
{
    yw_bss a{};
    a.name_len=1; a.name[0]='a'; a.addr[0]=2; a.addr[5]=1;
    a.update=20; a.capabilities=0x401; a.mhz=2432;
    a.ie_len=3; a.ie[1]=1; a.ie[2]='a';
    yw_target want{{2,0,0,0,0,1},1,{'a'}};
    yw_filter low{}, high{};
    low.limited=high.limited=1;
    low.channels[5]=1; high.channels[36]=1;
    yw_message msg{};
    YwMenu before{};
    YwSegments menu{};
    auto push=[&](const yw_bss &b,const yw_filter &f) {
        unsigned bytes=yw_beacon(&f,&b,&msg);
        before.record(b,bytes);
        menu.record(b,bytes,f,msg);
        return bytes!=0;
    };
    auto begin=[&] {
        menu.clear(); before.clear();
        assert(push(a,low) && before.permits(want,1));
        assert(menu.visible(want,1,100)==100);
        before.clear();
        menu.begin(100);
    };
    auto next=a;
    ++next.update;
    begin();
    assert(!push(next,high) && !before.permits(want,1));
    assert(!menu.emitted && menu.visible(want,1,108)==100);
    assert(!menu.visible(want,1,99) && !menu.visible(want,2,108));
    auto other=want; other.addr[5]=2;
    assert(!menu.visible(other,1,108));
    other=want; other.name[0]='b';
    assert(!menu.visible(other,1,108));

    menu.begin(108);
    ++next.update;
    assert(!push(next,high) && !menu.visible(want,1,111)); // no rolling renewal
    begin(); assert(!push(a,high) && !menu.visible(want,1,108)); // cached
    begin(); assert(push(next,low) && menu.visible(want,1,108)==108);
    menu.clear(); assert(!menu.visible(want,1,109));
    begin(); menu.begin(0); assert(!push(next,high) && !menu.visible(want,1,108));
    begin(); push(next,high); push(next,high);
    assert(!menu.visible(want,2,108));
    begin(); auto newer=next; ++newer.addr[5]; ++newer.update;
    push(next,high); push(newer,high);
    assert(!menu.visible(want,2,108));
    begin(); auto changed=next; changed.capabilities|=16;
    assert(!push(changed,high) && !menu.visible(want,1,108));
    begin(); changed=next; changed.ie[3]=48; changed.ie_len=5;
    assert(!push(changed,high) && !menu.visible(want,1,108));
    begin(); changed=next; changed.ie[1]=2;
    assert(!push(changed,high) && !menu.visible(want,1,108));
    begin(); changed=next; changed.name[0]=changed.ie[2]='b';
    assert(!push(changed,high) && !menu.visible(want,1,108));
    begin(); auto filtered=high; filtered.name_len=1; filtered.name[0]='b';
    assert(!push(next,filtered) && !menu.visible(want,1,108));
    begin(); filtered=high; filtered.directed=1; filtered.addr[0]=4;
    assert(!push(next,filtered) && !menu.visible(want,1,108));
    menu.clear(); push(a,low); push(a,low);
    menu.begin(100); push(next,high);
    assert(!menu.visible(want,1,108));
    menu.clear(); push(a,high);
    menu.begin(100); push(next,high);
    assert(!menu.visible(want,1,108));
}
