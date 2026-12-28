// SPDX-License-Identifier: GPL-3.0-or-later
// OrangeFox keeps the selection in process memory until one real guest SYN.
// Nothing secret is passed through DataManager, the shell or the filesystem.
#pragma once
#include <cerrno>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <ctime>
#include <cstdlib>
#include <fcntl.h>
#include <grp.h>
#include <poll.h>
#include <signal.h>
#include <string>
#include <sys/prctl.h>
#include <sys/random.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

namespace yudi_pick {
#ifdef YUDI_PICK_TEST
static constexpr const char *base = ".";
static constexpr const char *root = "./Download";
static constexpr const char *inbox = "./inbox";
#else
static constexpr const char *base = "/tmp/yudi-file-pick";
static constexpr const char *root = "/data/media/0/Download";
static constexpr const char *inbox = "/data/adb/yudi-macos/file-inbox";
#endif
inline uid_t actor() {
#ifdef YUDI_PICK_TEST
    return geteuid();
#else
    return 2000;
#endif
}
inline int64_t tick() {
    timespec t{};
    return clock_gettime(CLOCK_BOOTTIME,&t) ? -1 :
           static_cast<int64_t>(t.tv_sec)*1000+t.tv_nsec/1000000;
}
inline void wipe(char *s,size_t n) {
    volatile char *p=s;
    while(n--) *p++=0;
}
inline void drop(int &fd) {
    if(fd>=0) close(fd);
    fd=-1;
}
inline bool matched_actor_dir(int fd) {
    struct stat st{};
    return fd>=0 && !fstat(fd,&st) && S_ISDIR(st.st_mode) &&
           (st.st_mode&0777)==0700 && st.st_uid==actor() && st.st_gid==actor();
}

// Use descriptors for every component. Only direct children of the
// allowlisted download directory can be selected in this candidate.
inline int folder(const char *path,bool create_leaf=false) {
    int dir=open(*path=='/'?"/":".",O_RDONLY|O_DIRECTORY|O_CLOEXEC);
    const char *start=path+(*path=='/'?1:2);
    while(dir>=0) {
        const char *slash=strchr(start,'/');
        std::string part(start,slash?static_cast<size_t>(slash-start):strlen(start));
        if(part.empty()||part=="."||part=="..") {drop(dir);return -1;}
        bool created=create_leaf && !slash && mkdirat(dir,part.c_str(),0700)==0;
        int next=openat(dir,part.c_str(),O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_DIRECTORY);
        close(dir);
        if(created && next>=0 && fchown(next,actor(),actor())) drop(next);
        if(!slash) return next;
        dir=next;
        start=slash+1;
    }
    return -1;
}

inline bool valid_name(const std::string &name) {
    if(name.empty() || name[0]=='.' || name.size()>255 ||
       name.find_first_of("/\\")!=std::string::npos) return false;
    for(unsigned char c:name) if(c<32||c==127) return false;
    return true;
}
inline bool regular(const struct stat &st) {
    return S_ISREG(st.st_mode) && st.st_nlink==1 && st.st_size>=0 &&
           st.st_size<=64*1024*1024;
}
// A changed or missing Download must never fall back to its parent.
inline int download(const std::string &path) { return path==root ? folder(root) : -1; }
inline bool listable(int dir,const std::string &name,struct stat &st) {
    return valid_name(name) &&
           !fstatat(dir,name.c_str(),&st,AT_SYMLINK_NOFOLLOW) && regular(st);
}
inline bool live(pid_t session) {
    if(!session) return true; // isolated replay
    siginfo_t state{};
    int rc;
    do { rc=waitid(P_PID,session,&state,WEXITED|WNOHANG|WNOWAIT); }
    while(rc<0 && errno==EINTR);
    return !rc && !state.si_pid; // leave the recovery command waitable
}
// Inspect the actual staged runtime before handing off the display. An
// inherited root shell environment is not a substitute for these files.
inline bool installed(int dir,uid_t owner) {
    struct stat st{};
    if(dir<0 || fstat(dir,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=owner ||
       (st.st_mode&0022) || !(st.st_mode&(st.st_gid==actor()?0010:0001))) return false;
    for(const char *file:{"ld-linux-aarch64.so.1","libc.so.6","libcrypto.so.3","yudi-file-picked"}) {
        if(fstatat(dir,file,&st,AT_SYMLINK_NOFOLLOW) || !S_ISREG(st.st_mode) ||
           st.st_uid!=owner || (st.st_mode&0022)) return false;
        mode_t need=!strcmp(file,"ld-linux-aarch64.so.1")?5:4;
        if(st.st_gid==actor()) need<<=3;
        if((st.st_mode&need)!=need) return false;
    }
    return true;
}
static constexpr const char *runtime="/system/bin/yudi-files";
inline bool available() {
#ifdef YUDI_PICK_TEST
    return true;
#else
    int dir=open(runtime,O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    bool ok=installed(dir,0);
    drop(dir);
    return ok;
#endif
}

struct Pick {
    int selected=-1, listener=-1, work=-1;
    int result=-2; // retained only until OrangeFox has its display back
    int64_t until=0;
    struct stat chosen{};
    bool sending=false, committed=false, made=false, bound=false, work_created=false;
    std::string name;
    char code[17]{};
    Pick()=default;
    Pick(const Pick&)=delete;
    Pick& operator=(const Pick&)=delete;
    ~Pick(){clear();}
    void clear() {
        wipe(code,sizeof(code));
        drop(listener); drop(work); drop(selected);
        if(bound) unlink((std::string(base)+"/owner").c_str());
        if(work_created) rmdir((std::string(base)+"/work").c_str());
        if(made) rmdir(base);
        until=0; committed=made=bound=work_created=false;
        sending=false; name.clear();
    }
    bool choose(const std::string &path) {
        clear();
        int64_t now=tick();
        if(now<0) return false;
        sending=!path.empty();
        if(sending) {
            const auto prefix=std::string(root)+"/";
            if(path.compare(0,prefix.size(),prefix)) return false;
            name=path.substr(prefix.size());
            if(!valid_name(name)) return false;
            int dir=folder(root);
            if(dir<0) return false;
            selected=openat(dir,name.c_str(),O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
            close(dir);
            struct stat st{};
            if(selected<0 || fstat(selected,&st) || !regular(st)) { clear();return false; }
            chosen=st;
        } else {
            name="FromMac-"+std::to_string(now)+".bin";
        }
#ifdef YUDI_PICK_TEST
        memcpy(code,"0123456789abcdef",16);
#else
        unsigned char buf[8]{};
        if(getrandom(buf,sizeof(buf),0)!=static_cast<ssize_t>(sizeof(buf))) {
            wipe(reinterpret_cast<char*>(buf),sizeof(buf)); clear();return false;
        }
        for(unsigned i=0;i<16;i++)
            code[i]="0123456789abcdef"[(buf[i/2]>>(i%2?0:4))&15];
        wipe(reinterpret_cast<char*>(buf),sizeof(buf));
#endif
        until=now+120000;
        return true;
    }
    bool visible() const {
        int64_t now=tick();
        return !committed && code[0] && now>=0 && now<until;
    }
    bool confirm() {
        if(!visible()) { clear();return false; }
        int64_t now=tick();
        if(now<0 || now>=until) { clear();return false; }
        committed=true;
        result=-1;
        until=now+900000;
        return true;
    }
    bool arm() {
        if(!committed || listener>=0 || tick()<0 || tick()>=until) return false;
        if(!sending) {
            selected=folder(inbox,true);
            if(!matched_actor_dir(selected)) return false;
        }
#ifndef YUDI_PICK_TEST
        if(mkdir(base,0700)) return false;
        made=true;
#endif
        const std::string path=std::string(base)+"/work";
        if(mkdir(path.c_str(),0700)) return false;
        work_created=true;
        work=open(path.c_str(),O_DIRECTORY|O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
        if(work<0||fchown(work,actor(),actor())||!matched_actor_dir(work)) return false;
        sockaddr_un addr{};
        addr.sun_family=AF_UNIX;
        snprintf(addr.sun_path,sizeof(addr.sun_path),"%s/owner",base);
        listener=socket(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
        if(listener<0||::bind(listener,reinterpret_cast<sockaddr*>(&addr),sizeof(addr))) return false;
        bound=true;
        return !listen(listener,1);
    }
    bool waiting(int fd,pid_t session) const {
        for(;;) {
            int64_t now=tick();
            if(now<0||now>=until) return false;
            if(!live(session)) return false;
            pollfd p{fd,POLLIN,0};
            int rc=poll(&p,1,static_cast<int>(until-now<500?until-now:500));
            if(rc<0 && errno!=EINTR) return false;
            if(rc==1) return p.revents==POLLIN;
        }
    }
    int run_child(int client,pid_t session) {
        struct stat st{};
        if (sending && (fstat(selected,&st)||st.st_nlink!=1||st.st_size!=chosen.st_size||
            st.st_ctim.tv_sec!=chosen.st_ctim.tv_sec||st.st_ctim.tv_nsec!=chosen.st_ctim.tv_nsec))
            return -1;
        int allow[2]={-1,-1},secret[2]={-1,-1};
        if(pipe2(allow,O_CLOEXEC)||pipe2(secret,O_CLOEXEC)) {
            drop(allow[0]);drop(allow[1]);return -1;
        }
        // No file name or code goes in argv. Reserve high duplicates before
        // remapping descriptors so a GUI fd number cannot collide with 3..6.
        int fds[5]={allow[0],selected,secret[0],client,work};
        const int target[5]={0,3,4,5,6};
        std::string approval=sending?"ALLOW\n":"ALLOW "+name+"\n";
        bool ok=write(allow[1],approval.data(),approval.size())==static_cast<ssize_t>(approval.size()) &&
                write(secret[1],code,16)==16;
        wipe(code,sizeof(code));
        drop(secret[1]);
#ifdef YUDI_PICK_TEST
        const char *qemu=getenv("QEMU_AARCH64"),*userdir=getenv("YUDI_PICK_USER");
        ok=ok && qemu && userdir;
        std::string lib=userdir?userdir:"";
#else
        std::string lib=runtime;
#endif
        const std::string loader=lib+"/ld-linux-aarch64.so.1",agent=lib+"/yudi-file-picked";
        const pid_t parent=getpid();
        const int64_t started=tick();
        pid_t child=ok && started>=0 && started<until && live(session)?fork():-1;
        if(child==0) {
            for(auto &fd:fds) if((fd=fcntl(fd,F_DUPFD_CLOEXEC,10))<0) _exit(2);
            for(int i=0;i<5;i++) if(dup2(fds[i],target[i])!=target[i]) _exit(2);
            // Do not inherit the recovery logger, shell or open partition fds.
            int devnull=open("/dev/null",O_WRONLY|O_CLOEXEC);
            if(devnull<0 || dup2(devnull,1)!=1 || dup2(devnull,2)!=2) _exit(2);
#ifdef __NR_close_range
            if(syscall(__NR_close_range,7u,~0u,0))
#endif
            {
                long top=sysconf(_SC_OPEN_MAX);
                if(top<0) _exit(2);
                for(int i=7;i<top;i++) close(i);
            }
#ifndef YUDI_PICK_TEST
            if(prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0) || setgroups(0,nullptr) ||
               setgid(2000) || setuid(2000) || getuid()!=2000 || geteuid()!=2000 ||
               getgid()!=2000 || getegid()!=2000) _exit(2);
#endif
            // setuid clears the parent signal. Arm it only after dropping.
            if(prctl(PR_SET_PDEATHSIG,SIGTERM,0,0,0) || getppid()!=parent) _exit(2);
#ifndef YUDI_PICK_TEST
            char locale[]="LC_ALL=C",home[]="HOME=.";
            char *env[]={locale,home,nullptr};
            execle(loader.c_str(),"ld-linux-aarch64.so.1","--library-path",lib.c_str(),agent.c_str(),sending?"send":"receive",
                   "90","1",static_cast<char*>(nullptr),env);
#else
            execl(qemu,qemu,loader.c_str(),"--library-path",lib.c_str(),agent.c_str(),sending?"send":"receive","90","1",static_cast<char*>(nullptr));
#endif
            _exit(2);
        }
        drop(allow[0]);drop(secret[0]);drop(selected);
        int status=0;
        int64_t grace=0;
        bool signalled=false;
        while(child>0) {
            pid_t rc=waitpid(child,&status,WNOHANG);
            if(rc==child) {drop(allow[1]);return WIFEXITED(status)?WEXITSTATUS(status):-1;}
            if(rc<0) { if(errno==EINTR) continue;break; }
            // Only our own unreaped controller is cancellable. Close approval
            // first so it can drain ACKs and undo its own temporary output.
            int64_t now=tick();
            if(allow[1]>=0 && (!live(session) || now<started || now-started>=95000)) {
                drop(allow[1]);
                grace=now+2000;
            }
            if(allow[1]<0 && (now<started || now>=grace)) {
                kill(child,signalled?SIGKILL:SIGTERM);
                signalled=true;
                grace=now+2000;
            }
            poll(nullptr,0,50);
        }
        drop(allow[1]);
        return -1;
    }
    int serve(pid_t session) {
        if(listener<0 || !waiting(listener,session)) return -1;
        int client=accept4(listener,nullptr,nullptr,SOCK_CLOEXEC);
        drop(listener);
        if(client<0) return -1;
        ucred cred{};
        socklen_t n=sizeof(cred);
        char event[2]{};
        int rc=-1;
        if(!getsockopt(client,SOL_SOCKET,SO_PEERCRED,&cred,&n) && cred.uid==geteuid() &&
           waiting(client,session) && recv(client,event,sizeof(event),MSG_TRUNC)==1 &&
           event[0]=='P' && live(session)) rc=run_child(client,session);
        close(client);
        return rc;
    }
};
inline Pick& current() {static Pick one;return one;}
}
