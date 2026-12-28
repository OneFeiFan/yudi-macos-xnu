// SPDX-License-Identifier: GPL-3.0-or-later
// Included once in gui.cpp. Only the pre-boot GUI owns actions and presses.
// The short-lived enumeration thread never opens PCM or receives touch input.
#pragma once
#include "yudi-usb/tools/boot-menu/audio-work/launch/local.h"

namespace yudi_audio {
enum class Phase { idle, listing, cancelled, empty, list, chosen, consumed };
static Phase phase=Phase::idle;
static std::mutex guard;
using Lock=std::lock_guard<std::mutex>;
static al_session *request;
static al_item rows[AL_LIMIT];
static int count,index;
static int64_t until;
static unsigned painted;
static bool dirty,shown,must_play;

static void changed() {
    painted=0;
    shown=false;
    dirty=true;
}
static void discard() {
    if (phase==Phase::listing) phase=Phase::cancelled;
    else if (phase!=Phase::cancelled) {
        al_close(request);
        request=nullptr;
        phase=Phase::idle;
    }
    count=index=0;
    memset(rows,0,sizeof rows);
    changed();
}
static bool stale() {
    auto t=yudi_pick::tick();
    return (phase==Phase::list || phase==Phase::chosen) && (t<0 || t>=until);
}
static void *enumerate(void *) {
    al_session *s=al_grant(true);
    al_item found[AL_LIMIT]{};
    int n=s?al_list(s,found):0;
    const auto now=yudi_pick::tick();
    Lock lock(guard);
    if (phase==Phase::cancelled || n<=0 || n>AL_LIMIT || now<0) {
        al_close(s);
        phase=phase==Phase::cancelled?Phase::idle:Phase::empty;
    } else {
        request=s;
        count=n;
        index=0;
        memcpy(rows,found,sizeof rows);
        phase=Phase::list;
        until=now+60000;
    }
    changed();
    return nullptr;
}
static bool begin() {
    Lock lock(guard);
    if (must_play || phase!=Phase::idle) return false;
    phase=Phase::listing;
    changed();
    pthread_t thread;
    if (pthread_create(&thread,nullptr,enumerate,nullptr)) {
        phase=Phase::idle;
        return false;
    }
    pthread_detach(thread);
    return true;
}
static bool choose(const std::string &arg) {
    Lock lock(guard);
    if (phase!=Phase::list || !shown) return false;
    if (stale()) {discard();return false;}
    if (arg=="audio_accept") {
        if (al_choose(request,rows[index].ticket)) {discard();return false;}
        phase=Phase::chosen;
        must_play=true;
        memset(rows,0,sizeof rows);
        count=index=0;
    } else if (arg=="audio_next" || arg=="audio_previous") {
        index=(index+(arg=="audio_next"?1:count-1))%count;
    } else return false;
    changed();
    return true;
}
// Never let an invalidated audio request fall through to ordinary startup.
static bool allowed() {
    Lock lock(guard);
    return must_play ? phase==Phase::chosen && !stale() : phase==Phase::idle;
}
static void finish() {
    Lock lock(guard);
    discard();
    must_play=false;
}

// Input and KMS have already moved to Native. Wait only for the script and
// for route state. No GUI, /dev/input or extra listener in this loop.
static bool supervise(al_session *s,int *code) {
    pid_t pid=al_start(s,true);
    if (pid<=0) {al_close(s);return false;}
    int status=0;
    for (;;) {
        pid_t n=waitpid(pid,&status,s?WNOHANG:0);
        if (n<0 && errno==EINTR) continue;
        if (n) {
            al_close(s);
            if (n!=pid || !WIFEXITED(status)) return false;
            *code=WEXITSTATUS(status);
            return *code==0;
        }
        auto state=al_step(s);
        if (state!=AL_STARTING && state!=AL_WAIT_DISPLAY && state!=AL_PENDING &&
            state!=AL_PREPARED) {
            al_close(s);
            s=nullptr;
            continue;
        }
        struct pollfd watch={al_fd(s),POLLIN,0};
        int t=al_timeout(s);
        // The shell can die while Native still holds the other endpoint.
        if (poll(&watch,1,t<0 || t>500?500:t)<0 && errno!=EINTR) {
            al_close(s);
            s=nullptr;
        }
    }
}
static bool command(bool check,int *code) {
    if (!allowed()) return false;
    al_session *take=nullptr;
    {
        Lock lock(guard);
        if (must_play && !check) {
            if (phase!=Phase::chosen || stale() || !request) return false;
            take=request;
            request=nullptr;
            phase=Phase::consumed;
        }
    }
    return take?supervise(take,code):yudi::recovery_command(check,code);
}
} // namespace yudi_audio

static bool yudi_audio_page() {
    return PageManager::GetCurrentPage()=="yudi_audio_review";
}
void yudi_audio_cancel() {
    yudi_audio::Lock lock(yudi_audio::guard);
    yudi_audio::discard();
}
static void yudi_audio_refresh() {
    if (!yudi_audio_page()) return;
    using namespace yudi_audio;
    const bool safe=yudi_wifi_menu::local();
    Lock lock(guard);
    if (!safe || stale()) {
        if (phase!=Phase::idle && phase!=Phase::cancelled) discard();
    }
    if (dirty) {gForceRender.set_value(1);dirty=false;}
}
static void yudi_audio_flipped() {
    if (!yudi_audio_page()) return;
    using namespace yudi_audio;
    Lock lock(guard);
    if (phase==Phase::list && painted==3 && !stale()) shown=true;
    painted=0;
}
std::string yudi_audio_text(bool detail) {
    using namespace yudi_audio;
    const bool safe=yudi_audio_page() && yudi_wifi_menu::local();
    Lock lock(guard);
    if (!safe || stale()) {
        if (phase!=Phase::idle && phase!=Phase::cancelled) discard();
    }
    if (phase==Phase::list) {
        const auto &row=rows[yudi_audio::index];
        painted|=detail?2u:1u;
        if (!detail) return row.label[0]?row.label:"USB Audio";
        return std::to_string(yudi_audio::index+1)+" / "+std::to_string(yudi_audio::count)+
               "    USB    C"+std::to_string(row.card)+" D"+std::to_string(row.device);
    }
    if (detail) return {};
    if (phase==Phase::listing) return "正在查找 USB 输出…";
    if (phase==Phase::empty) return "未找到可用输出，请接好耳机后返回重试";
    return "点按查找后核对设备，60 秒内滑动确认";
}
