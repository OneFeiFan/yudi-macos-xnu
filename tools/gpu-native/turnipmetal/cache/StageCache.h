// SPDX-License-Identifier: MIT
// A direct-mapped cache of compiler replies. No handles, PSOs or GPU addresses.
#pragma once
#include "../shader_abi.h"
#include <algorithm>
#include <array>
#include <cerrno>
#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <span>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>
#ifdef __APPLE__
#include <CommonCrypto/CommonDigest.h>
#else
#include <openssl/sha.h>
#endif

namespace yudi {
using Bytes = std::span<const uint8_t>;
using Hash = std::array<uint8_t,32>;
inline Hash digest(Bytes b) {
    Hash h{};
#ifdef __APPLE__
    CC_SHA256(b.data(), static_cast<CC_LONG>(b.size()), h.data());
#else
    SHA256(b.data(), b.size(), h.data());
#endif
    return h;
}

struct File {
    int fd;
    explicit File(int f) : fd(f) {}
    ~File() { if (fd >= 0) close(fd); }
    File(const File &) = delete;
    File &operator=(const File &) = delete;
    bool valid(bool dir = false) const {
        struct stat st{};
        return fd >= 0 && fstat(fd,&st)==0 && st.st_uid==geteuid() &&
               !(st.st_mode & 0077) && (dir ? S_ISDIR(st.st_mode) :
               (S_ISREG(st.st_mode) && st.st_nlink==1));
    }
};
inline bool transfer(int fd, uint8_t *buf, size_t len, bool writing) {
    while (len) {
        ssize_t n = writing ? write(fd,buf,len) : read(fd,buf,len);
        if (n < 0 && errno == EINTR) continue;
        if (n <= 0) return false;
        buf += n;
        len -= n;
    }
    return true;
}
struct StageCache {
    static constexpr size_t limit = 256 * 1024;
    // At most 512 slots (128 MiB of payload) per cache root. Full key comparison
    // makes a conflicting slot an ordinary miss. No directory scans on a draw.
    struct Header { Hash id, checksum; };
    File dir{-1};
    Hash compiler{}, application{};
    StageCache() = default;
    void openRoot(const char *parent, Bytes identity, Bytes app) {
        if (dir.fd>=0 || !parent || identity.size()!=32 || app.empty() ||
            app.size()>4096 || getuid()!=geteuid() || getgid()!=getegid()) return;
        File base(open(parent,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC));
        struct stat st{};
        if (base.fd<0 || fstat(base.fd,&st)!=0 || st.st_uid!=geteuid() || st.st_mode & 0022) return;
        const char *name="org.yudi.TurnipMetal.1";
        if (mkdirat(base.fd,name,0700)<0 && errno!=EEXIST) return;
        int fd = openat(base.fd,name,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
        File check(fd);
        if (!check.valid(true)) return;
        std::copy(identity.begin(),identity.end(),compiler.begin());
        application=digest(app);
        dir.fd=fd;
        check.fd=-1;
    }
    bool enabled() const { return dir.fd>=0; }
    // request is exactly CompileKey || libraries || AIR || sizeof(key+libraries).
    bool makeKey(Bytes request, Hash &out) const {
        if (!enabled() || request.size() < sizeof(shader::CompileKey)+sizeof(size_t)+4 ||
            request.size()>32u*1024*1024) return false;
        size_t keyBytes;
        memcpy(&keyBytes,request.data()+request.size()-sizeof keyBytes,sizeof keyBytes);
        if (keyBytes<sizeof(shader::CompileKey) || keyBytes>request.size()-sizeof keyBytes-4) return false;
        struct Key {
            Hash compiler, app, request;
            uint32_t version, chip, abi, stageSize;
        } key{compiler,application,digest(request),1,shader::chipID,
              sizeof(shader::CompileKey),sizeof(shader::CompiledStage)};
        static_assert(sizeof(Key)==112);
        out=digest({reinterpret_cast<const uint8_t *>(&key),sizeof key});
        return true;
    }
    static bool matches(Bytes bytes, const shader::CompileKey &key) {
        using Stage = shader::CompiledStage;
        if (bytes.size()<=sizeof(Stage) || bytes.size()>limit ||
            memcmp(bytes.data()+offsetof(Stage,key),&key,sizeof key)!=0) return false;
        uint32_t n[3];
        memcpy(n,bytes.data()+offsetof(Stage,codeBytes),sizeof n);
        return n[0] && sizeof(Stage)+uint64_t(n[0])+n[1]+n[2]==bytes.size();
    }
    static unsigned slot(const Hash &id) { return (id[0]<<1) | (id[1]&1); }
    static constexpr int safe=O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK;
    bool lookup(const Hash &id, const shader::CompileKey &key, std::vector<uint8_t> &out) const {
        out.clear();
        if (!enabled()) return false;
        char name[16]; snprintf(name,sizeof name,"%03x.bin",slot(id));
        File file(openat(dir.fd,name,O_RDONLY|safe));
        Header h{};
        struct stat st{};
        if (!file.valid() || fstat(file.fd,&st)<0 || st.st_size<=off_t(sizeof h) ||
            st.st_size>off_t(sizeof h+limit) ||
            !transfer(file.fd,reinterpret_cast<uint8_t *>(&h),sizeof h,false) || h.id!=id) return false;
        std::vector<uint8_t> payload(st.st_size-sizeof h);
        if (!transfer(file.fd,payload.data(),payload.size(),false) ||
            h.checksum!=digest(payload) || !matches(payload,key)) return false;
        out.swap(payload);
        return true;
    }
    bool publish(const Hash &id, const shader::CompileKey &key, Bytes data) const {
        if (!enabled() || !matches(data,key)) return false;
        // Serialize only publication, never wait on another process. An interrupted
        // writer leaves one unused temp file which the next writer can reclaim.
        File guard(openat(dir.fd,"write.lock",O_CREAT|O_RDWR|safe,0600));
        if (!guard.valid() || flock(guard.fd,LOCK_EX|LOCK_NB)<0) return false;
        char name[16]; snprintf(name,sizeof name,"%03x.bin",slot(id));
        const char *tmp="current.tmp";
        unlinkat(dir.fd,tmp,0);
        File file(openat(dir.fd,tmp,O_CREAT|O_EXCL|O_WRONLY|safe,0600));
        if (!file.valid()) return false;
        Header h{id,digest(data)};
        if (transfer(file.fd,reinterpret_cast<uint8_t *>(&h),sizeof h,true) &&
            transfer(file.fd,const_cast<uint8_t *>(data.data()),data.size(),true) &&
            renameat(dir.fd,tmp,dir.fd,name)==0) return true;
        unlinkat(dir.fd,tmp,0);
        return false;
    }
};
} // namespace yudi
