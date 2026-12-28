// SPDX-License-Identifier: MIT
// Use the staged poll loop, lease watcher, file guard and real ARM64 libslirp.
// The second synthetic flow terminates at another private AF_UNIX socket.
// No IP listener, external resolver, physical NIC or privileged operation.
#define _GNU_SOURCE
#include <fcntl.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>

static int resolver=-1;
static int fixture_lstat(const char *path,struct stat *st) {
    if (strcmp(path,"/etc/resolv.conf"))
        return lstat(path,st);
    int rc=fstatat(resolver,"resolv.conf",st,AT_SYMLINK_NOFOLLOW);
    if (!rc && st->st_uid==geteuid()) st->st_uid=0; // synthetic ramdisk owner
    if (send(STDIN_FILENO,rc?"OFF":"ON",rc?3:2,MSG_NOSIGNAL)<0) _exit(6);
    return rc;
}

#define YUDI_FILES_TEST
#define lstat fixture_lstat
#define main file_fixture_main
#include <xnu_net.c>
#undef main
#undef lstat

int main(void) {
    struct sockaddr_storage ss;
    socklen_t size=sizeof ss;
    if (getpeername(STDIN_FILENO,(void *)&ss,&size) || ss.ss_family!=AF_UNIX) return 2;
    link_fd=STDIN_FILENO;
    if (!pick_join()) return 3;
    resolver=open("resolver",O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    int watcher=inotify_init1(IN_CLOEXEC|IN_NONBLOCK);
    if (resolver<0 || watcher<0 || inotify_add_watch(watcher,"resolver",IN_MOVED_TO |
        IN_MOVED_FROM | IN_DELETE | IN_ATTRIB | IN_CLOSE_WRITE)<0) return 4;
    SlirpConfig cfg={.version=3,.in_enabled=true,.disable_host_loopback=true,
                     .disable_dns=true,.restricted=1,.vhostname="yudi"};
    struct in_addr ordinary;
    inet_pton(AF_INET,"192.168.77.0",&cfg.vnetwork);
    inet_pton(AF_INET,"255.255.255.0",&cfg.vnetmask);
    inet_pton(AF_INET,"192.168.77.1",&cfg.vhost);
    inet_pton(AF_INET,"192.168.77.3",&cfg.vnameserver);
    inet_pton(AF_INET,"192.168.77.16",&cfg.vdhcp_start);
    inet_pton(AF_INET,"192.168.77.5",&ordinary);
    SlirpCb cb={.send_packet=file_output,.guest_error=error,.clock_get_ns=now,
                .register_poll_fd=ignore_fd,.unregister_poll_fd=ignore_fd,.notify=notify};
    Slirp *guest=slirp_new(&cfg,&cb,NULL);
    // rf_attach changes cwd into the private work directory.
    char *endpoint=realpath("ordinary.sock",NULL);
    if (!guest || !endpoint || slirp_add_unix(guest,endpoint,&ordinary,8080)) return 5;
    int status=rec_serve(guest,true,watcher,false,true,xnu_alive);
    free(endpoint);
    close(resolver);
    return status;
}
