// SPDX-License-Identifier: GPL-3.0-or-later
// Included after the real projected OrangeFox action and command definitions.
extern "C" {
void usb_hold(int);
int usb_seen(void);
void usb_expire(int);
extern int usb_calls;
int usb_peer(void);
}

static void await_audio(yudi_audio::Phase target) {
    for (int i=0;i<1000;i++) {
        { yudi_audio::Lock lock(yudi_audio::guard); if (yudi_audio::phase==target) return; }
        usleep(500);
    }
    assert(false);
}

static void draw_audio() {
    yudi_audio_refresh();
    assert(!yudi_audio_text(false).empty());
    assert(!yudi_audio_text(true).empty());
    yudi_audio_flipped();
}

int main(int argc,char**) {
    if (argc==2) return usb_peer();
    alarm(16);
    (void)TW_GUI_DONE;
    (void)&yudi_wifi_refresh;
    (void)&yudi_wifi_flipped;
    using yudi_audio::Phase;
    GUIAction a;
    YudiRecoveryHost host;
    auto list=[&]{
        gui_changePage("yudi_audio_review");
        assert(!a.yudiHost("audio_list") && yudi_audio_page());
        await_audio(Phase::list);
        assert(a.yudiHost("audio_accept") && !yudi_requested);
        assert(yudi_audio_text(false)=="First");
        yudi_audio_flipped();
        assert(a.yudiHost("audio_accept") && !yudi_requested);
        draw_audio();
        assert(!a.yudiHost("audio_next"));
        assert(a.yudiHost("audio_accept") && !yudi_requested);
        assert(yudi_audio_text(false)=="Second___" && yudi_audio_text(true)=="2 / 2    USB    C4 D2");
        yudi_audio_flipped();
    };
    auto finish=[]{
        yudi_audio::finish();
        yudi_requested=false;
        gui_changePage("main");
    };
    assert(a.yudiHost("audio_list") && !usb_seen());
    gui_changePage("yudi_audio_review");
    assert(!usb_seen() && !yudi_requested);
    a.simulate=1;
    assert(a.yudiHost("audio_list") && !usb_seen());
    a.simulate=0;
    usb_hold(1);
    assert(!a.yudiHost("audio_list"));
    for (int i=0;i<1000 && !usb_seen();i++) usleep(500);
    assert(usb_seen());
    gui_changePage("main");
    assert(!host.command(true));
    usb_hold(0);
    await_audio(Phase::idle);
    for (int i=0;i<6;++i) {
        list();
        if (i==0) blankTimer.off=true;
        if (i==1) Fox_Remote_State::capture=true;
        if (i==2) Fox_Remote_State::remote=true;
        if (i==3) gRecorder=4;
        if (i==4) yudi_audio::until=yudi_pick::tick()-1;
        if (i==5) yudi_audio_cancel();
        yudi_audio_refresh();
        assert(a.yudiHost("audio_accept") && !yudi_requested);
        blankTimer.off=Fox_Remote_State::capture=Fox_Remote_State::remote=false;
        gRecorder=-1;
        finish();
    }
    list();
    assert(!a.yudiHost("audio_accept"));
    yudi_audio_cancel();
    assert(!host.command(true) && !host.command(false) && !usb_calls && !yudi::runs);
    finish();
    list();
    assert(!a.yudiHost("audio_accept"));
    yudi::ok=false;
    assert(!host.command(true) && !usb_calls);
    finish();
    yudi::ok=true;
    for (const std::string mode: {"lost","reject","ok","failure","stale"}) {
        list();
        assert(!a.yudiHost("audio_previous"));
        draw_audio();
        assert(!a.yudiHost("audio_next"));
        draw_audio();
        assert(!a.yudiHost("audio_accept") && yudi_requested);
        int before=usb_calls;
        assert(host.command(true) && usb_calls==before);
        if (mode=="stale") usb_expire(1);
        setenv("USB_TEST",mode.c_str(),1);
        assert(host.command(false)==(mode!="failure"));
        assert(host.code==(mode=="failure"?72:0));
        assert(!host.command(false) && usb_calls==before+1 && !yudi::runs);
        if (mode=="failure" || mode=="stale") assert(access("selected",F_OK));
        else assert(!unlink("selected"));
        usb_expire(0);
        finish();
    }
    gui_changePage("yudi_native");
    assert(!a.yudiHost("start") && host.command(true) && host.command(false) && yudi::runs==1);
    assert(usb_calls==5);
    puts("offline page: paint gate, change page, local-only, expiry, check-only, no replay, "
         "real fd C4D2, unplug, reject, exit 72, stale device, ordinary path unchanged");
}
