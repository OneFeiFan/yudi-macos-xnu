// SPDX-License-Identifier: MIT
// This process owns the real exclusive lock while the reader consumes it.
#include <cassert>
#include <fstream>
#include <iostream>
static long long fake_ms=130000;
#define YUDI_APPROVE_TEST
#include "yudi-approve.hpp"

namespace yudi_approve {
static const string id(64,'a');
static Source test{"00000000-0000-4000-8000-000000000001","7","021122334455","99 12",id};
bool identify(Source& out) { out=test; return true; }
bool scan_once(const string& key,string& data)
{
    data="020102030405 74657374\n020102030406 74657374\n";
    return key==id;
}
}
int main(int argc,char **argv)
{
    using namespace yudi_approve;
    assert(argc==2);
    assert(!mkdir(state,0700) && !mkdir(base,0700));
    std::ofstream("runtime/active.conf")<<"revision=kit-"<<id.substr(0,16)<<"\nlauncher_sha256="<<id<<"\n";
    Choice c;
    auto exists=[](){return !access("state/allow-once",F_OK);};
    assert(c.scan() && c.confirmFirst() && !c.confirm() && !c.arm() && !exists());
    assert(!c.confirmSecond() && !c.arm() && !exists());
    assert(c.scan() && c.confirmFirst() && c.next());
    test.station+="1"; assert(!c.confirmSecond() && !c.arm());test.station.pop_back();
    assert(c.scan() && c.confirmFirst() && c.next());
    fake_ms+=60000; assert(!c.confirmSecond() && !exists());fake_ms-=60000;
    assert(c.scan() && c.label()=="test");
    if (!strcmp(argv[1],"single")) {
        assert(c.confirm() && c.arm());
        assert(line("state/allow-once")=="YWA1 "+test.boot+" 130 430 7 021122334455 020102030405 74657374");
    } else {
        assert(c.confirmFirst() && !c.arm() && !exists());
        fake_ms+=11000;
        assert(c.next() && c.label()=="test" && c.detail()=="2/2  02:01:02:03:04:06");
        assert(c.confirmSecond() && !exists() && c.arm() && exists());
        assert(line("state/allow-once")=="YWA2 "+test.boot+
               " 130 430 7 021122334455 020102030405 74657374 020102030406 74657374");
    }
    assert(!c.arm());
    std::cout<<"READY"<<std::endl;
    std::string wait;
    std::getline(std::cin,wait);
    c.clear();
    assert(!exists());
}
