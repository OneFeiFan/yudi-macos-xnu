// SPDX-License-Identifier: GPL-3.0-or-later
// One explicit choice. The ordinary boot path never scans or writes a permit.
#pragma once
#include <cerrno>
#include <cstdio>
#include <cstdint>
#include <cstring>
#include <ctime>
#include <fcntl.h>
#include <poll.h>
#include <signal.h>
#include <string>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>
#include <vector>

namespace yudi_approve {
using std::string;
struct Offer { string bssid, name; };
struct Source {
    string boot, index, mac, station, selection;
    bool operator==(const Source& v) const {
        return boot==v.boot && index==v.index && mac==v.mac &&
               station==v.station && selection==v.selection;
    }
};
struct Fd {
    int fd;
    explicit Fd(int n):fd(n) {}
    ~Fd(){ if (fd>=0) close(fd); }
    Fd(const Fd&)=delete;
    Fd& operator=(const Fd&)=delete;
};
inline bool hex(const string& s) {
    return !s.empty() && !(s.size()%2) && s.find_first_not_of("0123456789abcdef")==string::npos;
}
inline bool mac(const string& s) {
    return s.size()==12 && hex(s) && s!="000000000000" && std::strchr("02468ace",s[1]);
}
inline bool number(const string& s) {
    return !s.empty() && s.size()<=10 && s[0]!='0' && s.find_first_not_of("0123456789")==string::npos;
}
inline bool offers(const string& bytes, std::vector<Offer>& rows) {
    rows.clear();
    size_t pos=0;
    while (pos<bytes.size()) {
        size_t end=bytes.find('\n',pos);
        if (end==string::npos || end-pos<15 || end-pos>77 || rows.size()>=128 ||
            bytes[pos+12]!=' ') return false;
        Offer v{bytes.substr(pos,12),bytes.substr(pos+13,end-pos-13)};
        if (!mac(v.bssid) || !hex(v.name)) return false;
        for(const auto& r:rows) if(r.bssid==v.bssid) return false;
        rows.push_back(v);
        pos=end+1;
    }
    return !rows.empty();
}
inline string printable(const string& s) {
    // Never pass control characters, invisible formatting, or OrangeFox
    // variable expansion through an attacker-controlled SSID.
    string bytes,result;
    for(size_t i=0;i<s.size();i+=2) {
        auto val=[](char c){ return c<='9'?c-'0':c-'a'+10; };
        bytes+=static_cast<char>(val(s[i])*16+val(s[i+1]));
    }
    for(size_t i=0;i<bytes.size();) {
        unsigned char c=bytes[i];
        if (c>=33 && c<=126 && !std::strchr("%$@{}\\<>",c))
            result+=bytes[i++];
        else if (c==' ' && i && i+1<bytes.size()) result+=bytes[i++];
        else if (c>=0xe3 && c<=0xe9 && i+2<bytes.size() &&
                 (bytes[i+1]&192)==128 && (bytes[i+2]&192)==128 &&
                 (c>0xe3 || (bytes[i+1]&255)>=0x90)) {
            result+=bytes.substr(i,3);
            i+=3;
        } else {
            result+="\\x"+s.substr(i*2,2);
            ++i;
        }
    }
    return result;
}
inline long long clock_ms(){
#ifdef YUDI_APPROVE_TEST
    return fake_ms;
#else
    timespec ts{};
    if(clock_gettime(CLOCK_BOOTTIME,&ts)) return -1;
    return static_cast<long long>(ts.tv_sec)*1000 + ts.tv_nsec/1000000;
#endif
}
inline string line(const string& p) {
    Fd f(open(p.c_str(),O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK));
    struct stat st{};
    if (f.fd<0 || fstat(f.fd,&st) || !S_ISREG(st.st_mode)) return {};
    char buf[2048];
    ssize_t n=read(f.fd,buf,sizeof buf);
    if(n<=0 || n==static_cast<ssize_t>(sizeof buf) || memchr(buf,0,n)) return {};
    if(buf[n-1]=='\n') --n;
    return string(buf,n);
}
#ifndef YUDI_APPROVE_TEST
static constexpr const char *state="/tmp/yudi-wifi";
static constexpr const char *base="/data/adb/yudi-macos";
#else
static constexpr const char *state="state";
static constexpr const char *base="runtime";
#endif
inline bool directory(int fd) {
    struct stat st{};
    return fd>=0 && !fstat(fd,&st) && S_ISDIR(st.st_mode) && st.st_uid==geteuid() &&
           st.st_gid==getegid() && (st.st_mode&07777)==0700;
}
inline string selected() {
    string s=line(string(base)+"/active.conf");
    if(s.size()!=110 || s.compare(0,13,"revision=kit-") ||
       s.compare(29,17,"\nlauncher_sha256=")) return {};
    auto d=s.substr(46);
    return d.size()==64 && hex(d) && d.substr(0,16)==s.substr(13,16) ? d : string();
}
#ifndef YUDI_APPROVE_TEST
inline bool identify(Source& owner) {
    if(geteuid() || getegid() || access("/sys/module/xnu",F_OK)==0) return false;
    owner.boot=line("/proc/sys/kernel/random/boot_id");
    owner.index=line("/sys/class/net/wlan0/ifindex");
    auto addr=line("/sys/class/net/wlan0/address");
    auto pid=line("/tmp/yudi-wifi/wpa.pid");
    if(!number(pid) || !number(owner.index) || addr.size()!=17 ||
       owner.boot.size()!=36 || owner.boot.find_first_not_of("0123456789abcdef-")!=string::npos) return false;
    owner.mac.clear();
    for(size_t i=0;i<17;++i) {
        if(i%3!=2) owner.mac+=addr[i];
        else if(addr[i]!=':') return false;
    }
    const auto stat=line("/proc/"+pid+"/stat");
    auto field=stat.rfind(") ");
    if(field==string::npos || stat.size()<=field+2 || stat[field+2]=='Z') return false;
    field+=2;
    for(int f=3;f<22;++f){
        field=stat.find(' ',field);
        if(field==string::npos) return false;
        ++field;
    }
    auto born=stat.substr(field,stat.find(' ',field)-field);
    owner.station=pid+" "+born;
    owner.selection=selected();
    if(!mac(owner.mac) || !number(born) || owner.selection.empty()) return false;
    char run[256];
    ssize_t len=readlink("/tmp/yudi-wifi/run",run,sizeof run);
    string actual=string(base)+"/releases/kit-"+owner.selection.substr(0,16)+"/rec-wifi";
    return len>0 && string(run,len)==actual;
}
// A checked, foreground scan. The shell and scanner inherit no UI handles.
// WPA redirects its own descriptors. Never copy rows to REC logs or argv.
inline bool scan_once(const string& id,string& data) {
    const string script=string(base)+"/releases/kit-"+id.substr(0,16)+"/rec-wifi/auto.sh";
    int fds[2];
    if(pipe2(fds,O_CLOEXEC)) return false;
    Fd reader(fds[0]),writer(fds[1]);
    pid_t child=fork();
    if(!child) {
        int sink=open("/dev/null",O_RDWR);
        if(setsid()<0 || sink<0 || dup2(sink,0)<0 || dup2(sink,2)<0 || dup2(writer.fd,1)<0) _exit(125);
        for(int i=3;i<1024;++i) close(i);
        execl("/system/bin/sh","sh","-ec",
              "sh /system/bin/yudi-recovery.sh check >/dev/null && exec sh \"$1\" offers",
              "scan",script.c_str(),static_cast<char *>(nullptr));
        _exit(126);
    }
    if(child<0) return false;
    close(writer.fd);
    writer.fd=-1;
    const auto start=clock_ms();
    bool eof=false;
    for(;;) {
        const auto now=clock_ms();
        if(start<0 || now<start || now-start>=90000 || data.size()>128*78) break;
        int status=0;
        if(eof) {
            pid_t done=waitpid(child,&status,WNOHANG);
            if(done==child) return WIFEXITED(status) && WEXITSTATUS(status)==0;
            if(done<0 && errno!=EINTR) return false;
            usleep(10000);
            continue;
        }
        pollfd p{reader.fd,POLLIN,0};
        int ready=poll(&p,1,200);
        if(!ready || (ready<0 && errno==EINTR)) continue;
        if(ready<0 || (p.revents&(POLLERR|POLLNVAL))) break;
        char chunk[2048];
        ssize_t n=read(reader.fd,chunk,sizeof chunk);
        if(n<0 && errno==EINTR) continue;
        if(n<0) break;
        if(!n) eof=true;
        else data.append(chunk,n);
    }
    // Only this unreaped child and its private session can be targets.
    if(waitpid(child,nullptr,WNOHANG)!=0) return false;
    if(getpgid(child)==child) kill(-child,SIGKILL);
    else kill(child,SIGKILL);
    while(waitpid(child,nullptr,0)<0 && errno==EINTR) {}
    return false;
}
#else
bool identify(Source&);
bool scan_once(const string&,string&);
#endif
struct Choice {
    bool committed=false;
    bool scan() {
        clear();
        Fd root(open(base,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_DIRECTORY));
        if(!directory(root.fd)) return false;
        Fd lock(openat(root.fd,".select.lock",O_RDWR|O_CLOEXEC|O_CREAT|O_NOFOLLOW|O_NONBLOCK,0600));
        if(lock.fd<0 || flock(lock.fd,LOCK_SH|LOCK_NB)) return false;
        auto id=selected();
        string data;
        if(id.empty() || !scan_once(id,data) || !identify(source) || source.selection!=id ||
           !offers(data,rows)) {
            clear();
            return false;
        }
        scanned=clock_ms();
        return scanned>0;
    }
    string label() const {
        return valid() ? printable(rows[index].name) : string();
    }
    string detail() const {
        if(!valid()) return {};
        const auto& b=rows[index].bssid;
        string r=std::to_string(index+1)+"/"+std::to_string(rows.size())+"  ";
        for(size_t n=0;n<b.size();n+=2) {
            if(n) r+=':';
            r+=b.substr(n,2);
        }
        return r;
    }
    bool next(){ return step(1); }
    bool previous(){ return step(-1); }
    bool confirm() {
        Source current;
        if(!valid() || !identify(current) || !(current==source)) {
            clear();
            return false;
        }
        issued=clock_ms()/1000;
        committed=issued>0;
        return committed;
    }
    bool arm(){
        Source current;
        auto now=clock_ms()/1000;
        if(!committed || held>=0 || now<issued || now>=issued+300 ||
           !identify(current) || !(current==source)) return false;
        committed=false;
        const auto& item=rows[index];
        string row="YWA1 "+source.boot+" "+std::to_string(issued)+" "+
            std::to_string(issued+300)+" "+source.index+" "+source.mac+" "+
            item.bssid+" "+item.name+"\n";
        // The temporary file and its lock belong only to this live handoff.
        // A crash closes the fd and makes the old ticket unusable.
        Fd dir(open(state,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC));
        if(!directory(dir.fd)) return false;
        const string tmp=".offer-"+std::to_string(getpid());
        Fd f(openat(dir.fd,tmp.c_str(),O_CREAT|O_EXCL|O_RDWR|O_CLOEXEC|O_NOFOLLOW,0600));
        if(f.fd<0) return false;
        struct stat st{};
        if(flock(f.fd,LOCK_EX|LOCK_NB) || fchmod(f.fd,0600) ||
           fstat(f.fd,&st) || st.st_uid!=geteuid() || st.st_gid!=getegid() ||
           write(f.fd,row.data(),row.size())!=static_cast<ssize_t>(row.size()) ||
           syscall(SYS_renameat2,dir.fd,tmp.c_str(),dir.fd,"allow-once",1 /* RENAME_NOREPLACE */)) {
            unlinkat(dir.fd,tmp.c_str(),0);
            return false;
        }
        held=f.fd;
        f.fd=-1;
        rows.clear();
        scanned=0;
        source={};
        return true;
    }
    void clear(){
        if(held>=0) {
            Fd dir(open(state,O_DIRECTORY|O_RDONLY|O_NOFOLLOW|O_CLOEXEC));
            struct stat a{},b{};
            if(directory(dir.fd) && !fstat(held,&a) &&
               !fstatat(dir.fd,"allow-once",&b,AT_SYMLINK_NOFOLLOW) &&
               a.st_dev==b.st_dev && a.st_ino==b.st_ino)
                unlinkat(dir.fd,"allow-once",0);
            close(held);
            held=-1;
        }
        rows.clear();
        index=0;
        source={};
        scanned=issued=0;
        committed=false;
    }
private:
    Source source{};
    std::vector<Offer> rows;
    size_t index=0;
    long long scanned=0,issued=0;
    int held=-1;
    bool valid() const {
        auto t=clock_ms();
        return !committed && index<rows.size() && scanned>0 && t>=scanned && t-scanned<60000;
    }
    bool step(int d) {
        if(!valid()) return false;
        index=(index+rows.size()+d)%rows.size();
        return true;
    }
};
inline Choice& current(){
    static Choice selection;
    return selection;
}
} // namespace yudi_approve
