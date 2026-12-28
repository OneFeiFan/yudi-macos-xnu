// SPDX-License-Identifier: MIT
// Use the staged GUI handlers, real writer and lock, mock only GUI input,
// station identification, unaffiliated desktop checks and actual boot.
using namespace yudi_wifi_menu;
using namespace yudi_approve;

static void wait_for(Phase want) {
    for (int i=0;i<3000;++i) {
        { Lock lock(guard); if (phase==want) return; }
        usleep(500);
    }
    assert(false);
}

static void paint(bool complete=true) {
    yudi_wifi_refresh();
    assert(yudi_wifi_text(false)=="test");
    assert(!yudi_wifi_text(true).empty());
    assert(!yudi_switch_text("YUDI_SWITCH_FIRST").empty());
    assert(!yudi_switch_text("YUDI_SWITCH_ADDRESS").empty());
    if (complete) assert(!yudi_switch_text("YUDI_SWITCH_DECISION").empty());
    yudi_wifi_flipped();
}

int main() {
    (void)TW_GUI_DONE;
    assert(!mkdir(state,0700) && !mkdir(base,0700));
    const std::string id(64,'a');
    std::ofstream("runtime/active.conf")<<"revision=kit-"<<id.substr(0,16)<<"\nlauncher_sha256="<<id<<"\n";
    GUIAction a;
    YudiRecoveryHost host;
    auto absent=[](){return access("state/allow-once",F_OK)!=0;};
    auto fresh=[&](){
        yudi_wifi_cancel();
        require_both=require_switch=yudi_requested=false;
        gui_changePage("main");
        assert(absent() && !current().committed);
    };
    auto start=[&](){
        assert(PageManager::page=="main");
        assert(!a.yudiHost("switch_scan"));
        assert(PageManager::page=="yudi_switch_review");
        wait_for(Phase::ready);
    };
    auto first=[&](){
        start();
        paint(false);
        assert(a.yudiHost("switch_confirm")==1);
        paint();
        assert(!a.yudiHost("switch_confirm") && !yudi_requested && absent());
        assert(!current().committed && !host.command(true));
        paint();
        assert(yudi_switch_text("YUDI_SWITCH_ADDRESS")=="1/2  02:01:02:03:04:05");
        assert(a.yudiHost("switch_confirm")==1 && !yudi_requested);
        assert(!a.yudiHost("switch_next"));
        assert(a.yudiHost("switch_confirm")==1);
        paint();
        assert(yudi_wifi_text(true)=="2/2  02:01:02:03:04:06");
    };
    auto accept=[&](){
        first();
        assert(!a.yudiHost("switch_confirm") && yudi_requested && require_switch);
        assert(current().committed && absent());
        assert(host.command(true) && absent());
    };
    // Reboot is an overlay. It has been dismissed before this action.
    a.simulate=1;
    assert(a.yudiHost("switch_scan")==1 && !started);
    a.simulate=0;
    yudi::matched=false;
    assert(!a.yudiHost("switch_scan"));
    wait_for(Phase::empty);
    assert(!started && !yudi_switch_text("YUDI_SWITCH_FIRST").empty());
    assert(a.yudiHost("switch_confirm")==1 && absent());
    fresh();
    yudi::matched=true;
    onlyOne=true;
    assert(!a.yudiHost("switch_scan"));
    wait_for(Phase::empty);
    assert(!yudi_switch_text("YUDI_SWITCH_FIRST").empty());
    fresh();
    onlyOne=false;
    started=false;hold=true;
    assert(!a.yudiHost("switch_scan"));
    for (int i=0;!started && i<2000;i++) usleep(1000);
    assert(started);gui_changePage("main");hold=false;
    wait_for(Phase::idle);
    assert(absent() && !yudi_requested);
    for (int i=0;i<9;i++) {
        first();
        if (i==0) gui_changePage("main");
        if (i==1) { Lock lock(guard); expires=yudi_pick::tick()-1; }
        if (i==2) Fox_Remote_State::capture=true;
        if (i==3) Fox_Remote_State::remote=true;
        if (i==4) blankTimer.off=true;
        if (i==5) gRecorder=20;
        if (i==6) same=false;
        if (i==7) assert(a.yudiHost("wifi_accept")==1);
        if (i==8) yudi_wifi_cancel();
        yudi_wifi_refresh();
        assert(a.yudiHost("switch_confirm")==1 && absent() && !yudi_requested);
        Fox_Remote_State::remote=Fox_Remote_State::capture=blankTimer.off=false;
        gRecorder=-1;same=true;
        fresh();
    }
    accept(); yudi_wifi_cancel();
    assert(!host.command(false) && !yudi::runs && absent()); fresh();
    accept(); fake_ms+=300000;
    assert(!host.command(false) && absent()); fake_ms-=300000; fresh();
    accept(); yudi::matched=false;
    assert(!host.command(false) && absent() && !yudi::runs); yudi::matched=true; fresh();
    // Single approval and ordinary start neither depend on nor reuse the pair.
    yudi::matched=false;
    assert(!a.yudiHost("wifi_scan"));wait_for(Phase::ready);
    assert(!yudi_wifi_text(false).empty() && !yudi_wifi_text(true).empty());
    yudi_wifi_flipped();
    assert(!a.yudiHost("wifi_accept") && host.command(false));
    assert(line("state/allow-once").rfind("YWA1 ",0)==0);fresh();
    gui_changePage("yudi_native");
    assert(!a.yudiHost("start") && host.command(false) && absent());fresh();
    yudi::matched=true;
    accept();
    assert(host.command(false) && !absent());
    // Hold this actual GUI writer's flock while the separate WPA model reads.
    std::cout<<"READY"<<std::endl;
    std::string done;
    std::getline(std::cin,done);
    fresh();
}
