// SPDX-License-Identifier: GPL-3.0-or-later
// Isolated OrangeFox substitute. It never opens a real data or control path.
#define YUDI_PICK_TEST
#include "pick.hpp"
#include <cassert>

int main(int argc,char **argv) {
    if(argc!=2) return 2;
    yudi_pick::Pick pick;
    if(!strcmp(argv[1],"cancel")) {
        assert(!pick.choose("./Download/../other"));
        assert(!pick.choose("./Download/alias"));
        assert(pick.choose("./Download/draft"));
        int selected=pick.selected;
        assert(pick.visible());
        pick.clear();
        assert(!pick.visible() && fcntl(selected,F_GETFD)<0 && !pick.arm());
        assert(pick.choose("") && pick.visible());
        pick.until=yudi_pick::tick()-1;
        assert(!pick.confirm() && !pick.arm());
        assert(!pick.committed && pick.selected<0);
        assert(pick.choose("") && pick.confirm());
        pick.until=yudi_pick::tick()-1;
        assert(!pick.arm());
        return 0;
    }
    if(!pick.choose(!strcmp(argv[1],"receive")?"":"./Download/draft") ||
        !pick.confirm() || pick.visible() || !pick.arm()) return 3;
    // Accelerate the pending clock only. The authorized transaction gets
    // its own real 90 seconds when the first approved client SYN arrives.
    pick.until-=180000;
    puts("ready");
    fflush(stdout);
    int status=pick.serve(0);
    return status<0 ? 4 : status;
}
