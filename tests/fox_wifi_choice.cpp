// SPDX-License-Identifier: GPL-3.0-or-later
// Use only temporary private directories. No real system selection or station.
#include <cassert>
#include <fstream>
#include <iostream>
static long long fake_ms=130000;
#define YUDI_APPROVE_TEST
#include "yudi-approve.hpp"
namespace yudi_approve {
static const string id(64,'a');
static Source test{"00000000-0000-4000-8000-000000000001","7","021122334455","99 12",id};
static string rows="020102030405 74657374\n020102030406 e4b8ade69687\n020102030407 25000a\n";
bool identify(Source& out) { out=test; return true; }
bool scan_once(const string& key,string& data) { data=rows;return key==id; }
}
int main(int argc,char**){
    using namespace yudi_approve;
    assert(!mkdir(state,0700) && !mkdir(base,0700));
    std::ofstream("runtime/active.conf")<<"revision=kit-"<<id.substr(0,16)<<"\nlauncher_sha256="<<id<<"\n";
    Choice c;
    auto exists=[](){return !access("state/allow-once",F_OK);};
    assert(!c.arm() && !c.confirm() && !exists());
    assert(c.scan() && c.label()=="test" && c.detail()=="1/3  02:01:02:03:04:05");
    assert(c.next() && c.label()=="中文");
    assert(c.next() && c.label()=="\\x25\\x00\\x0a");
    assert(c.previous() && c.previous() && c.label()=="test");
    assert(!exists() && c.confirm() && !exists() && c.arm() && exists());
    assert(!c.arm());
    const auto claim=line("state/allow-once");
    assert(claim=="YWA1 "+test.boot+" 130 430 7 021122334455 020102030405 74657374");
    if (argc>1) { // A separate WPA replay can consume the actual live file.
        std::cout<<"READY"<<std::endl;
        std::cin.get();
        c.clear();
        return 0;
    }
    Fd peer(open("state/allow-once",O_RDONLY|O_NOFOLLOW|O_CLOEXEC));
    assert(peer.fd>=0 && flock(peer.fd,LOCK_EX|LOCK_NB)==-1 && errno==EWOULDBLOCK);
    assert(!unlink("state/allow-once"));
    assert(flock(peer.fd,LOCK_EX|LOCK_NB)==-1 && errno==EWOULDBLOCK);
    std::ofstream("state/allow-once")<<"unrelated\n";
    c.clear();
    assert(flock(peer.fd,LOCK_EX|LOCK_NB)==0);
    assert(line("state/allow-once")=="unrelated");
    assert(c.scan() && c.confirm() && !c.arm());
    c.clear();
    assert(line("state/allow-once")=="unrelated" && !unlink("state/allow-once"));
    assert(c.scan() && c.confirm() && c.arm());
    c.clear();
    assert(!exists());
    assert(c.scan());
    fake_ms+=60000;
    assert(!c.confirm() && !exists());
    assert(c.scan() && c.confirm());
    fake_ms+=300000;
    assert(!c.arm() && !exists());
    for(auto field : {&test.boot,&test.index,&test.mac,&test.station,&test.selection}) {
        assert(c.scan());
        field->push_back('1');
        assert(!c.confirm());
        field->pop_back();
        assert(c.scan() && c.confirm());
        field->push_back('1');
        assert(!c.arm());
        field->pop_back();
    }
    for(const auto& bad : {"","020102030405 6\n","030102030405 61\n","020102030405 61",
             "020102030405 61\n020102030405 62\n","020102030405 61\ntruncated","020102030405 0A\n"}) {
        rows=bad;
        assert(!c.scan() && !c.confirm() && !exists());
    }
    std::cout<<"PASS choice, duplicate, cancel, clock, state change, one grant, live lock and replacement\n";
}
