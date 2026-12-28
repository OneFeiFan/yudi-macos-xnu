// SPDX-License-Identifier: GPL-3.0-or-later
// Built after the actual GUI handlers with stubs only for display state.
// YUDI_PICK_TEST restricts all test paths to this synthetic directory.
int main(int argc,char **argv) {
    assert(argc==2);
    (void)TW_GUI_DONE;
    GUIAction a;
    auto &pick=yudi_pick::current();
    if(!strcmp(argv[1],"blocked")) {
        assert(a.yudiHost("first")==1);
        assert(!pick.visible() && !pick.committed && pick.selected<0 && !pick.first);
        return 0;
    }
    assert(!a.yudiHost("first") && PageManager::page=="yudi_pick_review");
    assert(yudi_pick_visible() && pick.sending && pick.first && !pick.committed);
    gui_changePage("main");
    assert(!pick.visible() && !pick.first && pick.selected<0 && !yudi_requested);
    const char *mode=getenv("FIRST_MODE");
    if(mode && !strcmp(mode,"ordinary")) {
        assert(!a.yudiHost("select"));
        yudi_choose_file("./Download/draft");
        assert(!pick.first && pick.sending);
    } else {
        assert(!a.yudiHost("first") && pick.first);
    }
    assert(!a.yudiHost("pick") && yudi_requested && cleared==1);
    assert(pick.committed && !pick.visible() && pick.arm());
    puts("ready");
    fflush(stdout);
    int rc=pick.serve(0);
    pick.clear();
    return rc<0?4:rc;
}
