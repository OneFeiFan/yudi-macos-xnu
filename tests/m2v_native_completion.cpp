// SPDX-License-Identifier: GPL-2.0-or-later
// Run with the project's xnu_m2v shared library and a Vulkan ICD.
#include "xnu_m2v.h"
#include <array>
#include <atomic>
#include <chrono>
#include <cstdlib>
#include <cstdio>
#include <thread>

#define CHECK(x) do { if (!(x)) { auto e=xm2v_last_error(); std::fprintf(stderr, "line %d: %s %s\n", __LINE__, #x, e?e:""); std::abort(); } } while (0)
struct Result {
    Xm2vCommandBuffer *cmd{};
    Xm2vBuffer *buffer{};
    unsigned index{};
    std::atomic<unsigned> scheduled{}, completed{}, disposed{}, unsched{};
};
static std::atomic<unsigned> ordered{};
static void scheduled(void *ctx) {
    auto &r=*static_cast<Result*>(ctx);
    CHECK(!r.scheduled++ && !r.completed);
}
static void unsched(void *ctx) { CHECK(!static_cast<Result*>(ctx)->unsched++); }
static void complete(void *ctx) {
    auto &r=*static_cast<Result*>(ctx);
    CHECK(r.scheduled==1 && !r.completed++ && !r.disposed);
    CHECK(xm2v_command_buffer_status(r.cmd)==4);
    CHECK(ordered++==r.index);
    if (r.buffer) {
        auto p=static_cast<unsigned char*>(xm2v_buffer_contents(r.buffer));
        CHECK(p && p[0]==r.index+1 && p[4095]==r.index+1);
    }
}
static void dispose(void *ctx) { CHECK(!static_cast<Result*>(ctx)->disposed++); }
int main(int argc, char **argv) {
    Result bad{};
    CHECK(!xm2v_command_buffer_add_completed_handler(nullptr,complete,&bad,dispose));
    CHECK(bad.disposed==1 && !bad.completed);
    auto d=xm2v_device_open(argc>1?argv[1]:nullptr, argc>2?argv[2]:nullptr, nullptr);
    CHECK(d);
    auto q=xm2v_queue_new(d);
    CHECK(q);
    std::array<Result,64> r{};
    for (unsigned i=0;i<r.size();i++) {
        Result &a=r[i];
        a.index=i;
        a.cmd=xm2v_command_buffer_new(q);
        CHECK(a.cmd);
        if (i%2) {
            a.buffer=xm2v_buffer_new(d,4096,0,nullptr);
            CHECK(a.buffer);
            auto enc=xm2v_blit_encoder_new(a.cmd);
            CHECK(enc && xm2v_blit_encoder_fill_buffer(enc,a.buffer,0,4096,i+1));
            CHECK(xm2v_blit_encoder_end(enc));
        }
        CHECK(xm2v_command_buffer_add_scheduled_handler(a.cmd,scheduled,&a,unsched));
        CHECK(xm2v_command_buffer_add_completed_handler(a.cmd,complete,&a,dispose));
        CHECK(xm2v_command_buffer_commit(a.cmd));
    }
    // Only observe callback delivery. A wait here would hide a lost wake.
    for (int i=0;i<15000 && !r.back().disposed;i++)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    CHECK(ordered==r.size());
    Result late{};
    CHECK(!xm2v_command_buffer_add_completed_handler(r.back().cmd,complete,&late,dispose));
    CHECK(late.disposed==1 && !late.completed);
    for (auto &a:r) {
        CHECK(a.scheduled==1 && a.completed==1 && a.disposed==1 && a.unsched==1);
        CHECK(xm2v_command_buffer_wait_until_completed(a.cmd,500));
        CHECK(a.completed==1 && a.disposed==1);
        xm2v_command_buffer_release(a.cmd);
        if(a.buffer) xm2v_buffer_release(a.buffer);
    }
    Result unused{};
    auto abandoned=xm2v_command_buffer_new(q);
    CHECK(abandoned && xm2v_command_buffer_add_completed_handler(abandoned,complete,&unused,dispose));
    xm2v_command_buffer_release(abandoned);
    CHECK(!unused.completed && unused.disposed==1);
    xm2v_queue_release(q);
    xm2v_device_release(d);
    puts("PASS 64 ordered native completions before any explicit wait, 32 real blits, no duplicate callbacks, exact release on success, rejection and abandonment");
}
