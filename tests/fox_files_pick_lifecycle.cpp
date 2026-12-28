// SPDX-License-Identifier: GPL-3.0-or-later
// File menu fault injection in a synthetic per-test current directory.
#define YUDI_PICK_TEST
#include "pick.hpp"
#include <cassert>

static int open_dir(const char *path) {
    return open(path,O_CLOEXEC|O_DIRECTORY|O_RDONLY|O_NOFOLLOW);
}

static void permission_fixture(const char *stage) {
    using namespace yudi_pick;
    // A real FILE-8 build is owned by the builder before ramdisk assembly.
    // The production call instead requires root ownership.
    if(stage) {
        int fd=open_dir(stage);
        assert(installed(fd,geteuid()));
        close(fd);
    }
    assert(!mkdir("bin",0755));
    int dir=open_dir("bin");
    assert(dir>=0 && !fchmod(dir,0755) && !installed(dir,geteuid()));
    for(const char *input:{"ld-linux-aarch64.so.1","libc.so.6","libcrypto.so.3","yudi-file-picked"}) {
        int fd=openat(dir,input,O_CREAT|O_EXCL|O_WRONLY,0600);
        assert(fd>=0 && !fchmod(fd,0644));
        close(fd);
    }
    assert(!installed(dir,geteuid())); // loader lacks execute
    assert(!fchmodat(dir,"ld-linux-aarch64.so.1",0755,0));
    assert(installed(dir,geteuid()) && !installed(dir,0));
    assert(!fchmod(dir,0700) && !installed(dir,geteuid()));
    assert(!fchmod(dir,0777) && !installed(dir,geteuid()));
    assert(!fchmod(dir,0755));
    assert(!fchmodat(dir,"libcrypto.so.3",0600,0) && !installed(dir,geteuid()));
    assert(!fchmodat(dir,"libcrypto.so.3",0666,0) && !installed(dir,geteuid()));
    assert(!unlinkat(dir,"libcrypto.so.3",0));
    assert(!symlinkat("libc.so.6",dir,"libcrypto.so.3") && !installed(dir,geteuid()));
    close(dir);
}

static void directory_fixture() {
    using namespace yudi_pick;
    struct stat st{};
    assert(download(root)<0 && download(".")<0);
    assert(!mkdir("Else",0700));
    assert(!symlink("Else","Download") && download(root)<0);
    assert(!unlink("Download") && !mkdir("Download",0700));
    int dir=download(root);
    assert(dir>=0);
    for(const char *name:{"draft","hidden","big","hard",".hidden","unsafe\n","\\separator"}) {
        int fd=openat(dir,name,O_CREAT|O_EXCL|O_RDWR,0600);
        assert(fd>=0);
        if(!strcmp(name,"big")) assert(!ftruncate(fd,64*1024*1024+1));
        close(fd);
    }
    assert(!symlinkat("draft",dir,"alias") && !linkat(dir,"hard",dir,"duplicate",0));
    assert(!mkdirat(dir,"folder",0700) && !mkfifoat(dir,"pipe",0600));
    for(const char *fail:{"alias","folder","pipe",".","..",".hidden","unsafe\n","\\separator",
                          "hard","duplicate","big","../draft","missing"}) {
        assert(!listable(dir,fail,st));
    }
    assert(listable(dir,"draft",st));
    assert(!rename("Download","Saved") && !symlink("Else","Download"));
    Pick pick;
    assert(download(root)<0 && !pick.choose("./Download/draft"));
    assert(!unlink("Download") && !rename("Saved","Download"));
    close(dir);
}

static int fake_controller(const char *mode) {
    // The recovery child execs this same test executable. Never read fd 4.
    int death=0;
    assert(!prctl(PR_GET_PDEATHSIG,&death) && death==SIGTERM);
    struct stat st{};
    assert(!fstat(0,&st) && S_ISFIFO(st.st_mode));
    assert(!fstat(3,&st) && S_ISREG(st.st_mode));
    assert(!fstat(4,&st) && S_ISFIFO(st.st_mode));
    assert(!fstat(5,&st) && S_ISSOCK(st.st_mode));
    assert(yudi_pick::matched_actor_dir(6));
    assert(fcntl(45,F_GETFD)<0 && errno==EBADF);
    if(!strcmp(mode,"stuck")) signal(SIGTERM,SIG_IGN);
    assert(send(5,"R",1,MSG_NOSIGNAL)==1);
    if(!strcmp(mode,"stuck")) for(;;) pause();
    for(int i=0;i<150;++i) {
        pollfd cancel{0,0,0};
        if(poll(&cancel,1,10)==1 && (cancel.revents&POLLHUP)) return 23;
    }
    return 1;
}

static void shutdown_fixture(const char *self,const char *mode) {
    using namespace yudi_pick;
    Pick pick;
    assert(pick.choose("./Download/draft") && pick.confirm() && pick.arm());
    assert(!setenv("QEMU_AARCH64",self,1) && !setenv("YUDI_PICK_USER",mode,1));
    int sockets[2];
    assert(!socketpair(AF_UNIX,SOCK_SEQPACKET|SOCK_CLOEXEC,0,sockets));
    pid_t session=fork();
    assert(session>=0);
    if(!session) {
        close(sockets[0]);
        char ready;
        if(strcmp(mode,"early") && (recv(sockets[1],&ready,1,0)!=1 || ready!='R')) _exit(1);
        _exit(42);
    }
    close(sockets[1]);
    if(!strcmp(mode,"early")) {
        siginfo_t st{};
        assert(!waitid(P_PID,session,&st,WEXITED|WNOWAIT));
        assert(pick.serve(session)==-1);
    } else {
        assert(dup2(pick.work,45)==45);
        int result=pick.run_child(sockets[0],session);
        assert(result==(!strcmp(mode,"stuck")?-1:23));
        close(45);
    }
    close(sockets[0]);
    int status;
    assert(waitpid(session,&status,0)==session && WIFEXITED(status) && WEXITSTATUS(status)==42);
    pick.clear();
    assert(access("owner",F_OK)<0 && access("work",F_OK)<0);
    assert(waitpid(-1,&status,WNOHANG)<0 && errno==ECHILD);
}

int main(int argc,char **argv) {
    if(argc==8) return fake_controller(argv[3]);
    assert(argc==1 || argc==2);
    assert(geteuid()!=0 && argv[0][0]=='/');
    permission_fixture(argc==2?argv[1]:nullptr);
    directory_fixture();
    puts("OK runtime ownership and modes, confined listing, directory replacement");
    for(const char *mode:{"early","cooperative","stuck"}) shutdown_fixture(argv[0],mode);
    puts("OK early exit, cooperative revoke, stalled child, session status preserved");
}
