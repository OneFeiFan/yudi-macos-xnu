// SPDX-License-Identifier: MIT
// Linux replay of exact cache input and reply boundaries using the pinned shader ABI.
#include "driver/StageCache.h"
#include <cassert>
#include <sys/wait.h>
#include <string>

using namespace yudi;
int main(int argc,char **argv) {
    assert(argc==2);
    Hash identity{31};
    uint8_t app[]={33,41};
    shader::CompileKey key{};
    key.stage=shader::Stage::Compute;
    size_t keyBytes=sizeof key+6;
    std::vector<uint8_t> request(keyBytes+24+sizeof keyBytes,7);
    memcpy(request.data(),&key,sizeof key);
    memcpy(request.data()+request.size()-sizeof keyBytes,&keyBytes,sizeof keyBytes);
    shader::CompiledStage reply{};
    reply.key=key;
    reply.codeBytes[0]=17;
    std::vector<uint8_t> data(sizeof reply+17,52);
    memcpy(data.data(),&reply,sizeof reply);
    StageCache reader;
    reader.openRoot(argv[1],identity,app);
    Hash id{};
    assert(reader.makeKey(request,id));
    std::vector<uint8_t> hit;
    assert(!reader.lookup(id,key,hit));
    pid_t child=fork();
    assert(child>=0);
    if (!child) {
        StageCache writer;
        writer.openRoot(argv[1],identity,app);
        Hash x{};
        assert(writer.makeKey(request,x) && x==id && writer.publish(x,key,data));
        _exit(0);
    }
    int status=-1;
    assert(waitpid(child,&status,0)==child && status==0);
    assert(reader.lookup(id,key,hit) && data==hit);
    for (size_t i : {size_t(0),sizeof key,keyBytes,request.size()-sizeof keyBytes}) {
        auto changed=request;
        changed[i]^=1;
        Hash x{};
        assert(reader.makeKey(changed,x) && x!=id && !reader.lookup(x,key,hit));
    }
    for(int i=0;i<2;i++) {
        StageCache other;
        if(i==0) identity[0]++;
        else {identity[0]--;app[0]++;}
        other.openRoot(argv[1],identity,app);
        Hash x{};
        assert(other.makeKey(request,x) && x!=id && !other.lookup(x,key,hit));
    }
    Hash clash=id;
    clash[3]^=1;
    assert(StageCache::slot(clash)==StageCache::slot(id) && !reader.lookup(clash,key,hit));
    auto wrong=key;
    wrong.stage=shader::Stage::Vertex;
    assert(!reader.lookup(id,wrong,hit) && !reader.publish(id,wrong,data));
    auto bad=data;
    bad.pop_back();
    assert(!reader.publish(id,key,bad));
    char name[16];
    snprintf(name,sizeof name,"%03x.bin",StageCache::slot(id));
    int dir=reader.dir.fd;
    File file(openat(dir,name,O_WRONLY));
    assert(file.valid());
    assert(pwrite(file.fd,"!",1,64)==1 && !reader.lookup(id,key,hit));
    assert(ftruncate(file.fd,9)==0 && !reader.lookup(id,key,hit));
    assert(unlinkat(dir,name,0)==0 && symlinkat("other",dir,name)==0);
    assert(!reader.lookup(id,key,hit) && reader.publish(id,key,data));
    assert(reader.lookup(id,key,hit) && hit==data);
    File lock(openat(dir,"write.lock",O_RDWR));
    assert(flock(lock.fd,LOCK_EX|LOCK_NB)==0);
    assert(!reader.publish(id,key,data) && reader.lookup(id,key,hit));
    assert(fchmod(dir,0777)==0);
    StageCache unsafe;
    unsafe.openRoot(argv[1],identity,app);
    assert(!unsafe.enabled() && !unsafe.publish(id,key,data));
    assert(fchmod(dir,0700)==0);
    assert(flock(lock.fd,LOCK_UN)==0 && fchmod(dir,0500)==0);
    assert(!reader.publish(id,key,data) && reader.lookup(id,key,hit));
    StageCache noPath;
    noPath.openRoot("/nonexistent/yudi",identity,app);
    assert(!noPath.enabled() && !noPath.makeKey(request,id));
    assert(fchmod(dir,0700)==0);
    puts("YUDI_CACHE_TEST cross_process=hit version_app_key_libraries_air=miss collision=miss tamper=miss busy=skip unsafe=off");
}
