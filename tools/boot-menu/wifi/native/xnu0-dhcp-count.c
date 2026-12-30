// SPDX-License-Identifier: MIT
// Numeric DHCP boundaries for the local REC xnu0 virtual link only.
// Never enable promiscuous mode, copy a frame to userspace or send to xnu0.
#include <arpa/inet.h>
#include <errno.h>
#include <linux/filter.h>
#include <linux/if_packet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

static void check(int ok, const char *what)
{
    if (!ok) { perror(what); exit(1); }
}

// Match IPv4 UDP 68->67 or 67->68. Support variable IPv4 header length.
// A single truncated byte is queued by the kernel. recv copies zero bytes.
static void attach(int fd, unsigned from, unsigned to)
{
    struct sock_filter code[] = {
        BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 12),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, ETH_P_IP, 0, 13),
        BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 14),
        BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0x45, 0, 11),
        BPF_JUMP(BPF_JMP | BPF_JGE | BPF_K, 0x50, 10, 0),
        BPF_STMT(BPF_LD | BPF_B | BPF_ABS, 23),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, IPPROTO_UDP, 0, 8),
        BPF_STMT(BPF_LD | BPF_H | BPF_ABS, 20),
        BPF_JUMP(BPF_JMP | BPF_JSET | BPF_K, 0x1fff, 6, 0),
        BPF_STMT(BPF_LDX | BPF_B | BPF_MSH, 14),
        BPF_STMT(BPF_LD | BPF_H | BPF_IND, 14),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, from, 0, 3),
        BPF_STMT(BPF_LD | BPF_H | BPF_IND, 16),
        BPF_JUMP(BPF_JMP | BPF_JEQ | BPF_K, to, 0, 1),
        BPF_STMT(BPF_RET | BPF_K, 1),
        BPF_STMT(BPF_RET | BPF_K, 0)
    };
    struct sock_fprog prog = {sizeof code / sizeof *code, code};
    check(setsockopt(fd, SOL_SOCKET, SO_ATTACH_FILTER, &prog, sizeof prog) == 0, "filter");
}

static int counter(unsigned from, unsigned to)
{
    unsigned idx = if_nametoindex("xnu0");
    check(idx != 0, "xnu0");
    int fd = socket(AF_PACKET, SOCK_RAW | SOCK_CLOEXEC, 0);
    check(fd >= 0, "socket");
    attach(fd, from, to);
    struct sockaddr_ll addr = {.sll_family=AF_PACKET, .sll_protocol=htons(ETH_P_ALL),
                               .sll_ifindex=(int)idx};
    check(bind(fd, (struct sockaddr *)&addr, sizeof addr) == 0, "bind xnu0");
    return fd;
}

static unsigned count(int fd)
{
    unsigned n = 0;
    for (;;) {
        ssize_t size = recv(fd, NULL, 0, MSG_DONTWAIT | MSG_TRUNC);
        if (size < 0 && errno == EINTR) continue;
        if (size < 0 && errno == EAGAIN) return n;
        check(size == 1, "truncation");
        if (++n > 1024) { fputs("counter overflow\n", stderr); exit(1); }
    }
}

static unsigned drops(int fd)
{
    struct tpacket_stats stats = {0};
    socklen_t size = sizeof stats;
    check(getsockopt(fd, SOL_PACKET, PACKET_STATISTICS, &stats, &size) == 0, "stats");
    return stats.tp_drops;
}

// Test the same filters on Unix datagrams with synthetic headers only.
static int selftest(void)
{
    for (unsigned side=0; side<2; ++side) {
        int s[2];
        check(socketpair(AF_UNIX, SOCK_DGRAM, 0, s) == 0, "pair");
        attach(s[1], side ? 67 : 68, side ? 68 : 67);
        for (unsigned i=0; i<11; ++i) {
            unsigned char hdr[64]={0};
            hdr[12]=i==2 ? 0x86 : 8;
            hdr[14]=i==3 ? 0x44 : i==4 ? 0x65 : i==5 ? 0x46 : 0x45;
            hdr[23]=i==6 ? 6 : 17;
            hdr[21]=i==7 ? 1 : 0;
            unsigned k=i==5 ? 38 : 34;
            hdr[k+1]=i==1 ? 67 : i==8 ? 53 : 68;
            hdr[k+3]=i==1 ? 68 : i==9 ? 69 : 67;
            size_t len=i==10 ? 36 : sizeof hdr;
            check(send(s[0], hdr, len, 0) == (ssize_t)len, "fixture");
            unsigned expected = side ? i==1 : i==0 || i==5;
            if (count(s[1]) != expected) { fprintf(stderr, "case %u/%u\n", side,i); return 1; }
        }
        close(s[0]); close(s[1]);
    }
    puts("xnu0 counters: 22 synthetic filter checks passed");
    return 0;
}

int main(int argc, char **argv)
{
    if (argc==2 && !strcmp(argv[1],"--selftest")) return selftest();
    if (argc!=1) return 2;
    int q=counter(68,67), a=counter(67,68);
    unsigned req=0, rep=0, lost=0;
    for (unsigned i=0; i<=400; ++i) {
        unsigned x=count(q), y=count(a);
        req+=x; rep+=y;
        lost+=drops(q)+drops(a);
        if (i%20==0 || x || y || lost) {
            struct timespec t;
            check(clock_gettime(CLOCK_BOOTTIME,&t)==0, "clock");
            printf("xnu0 t=%ld.%03ld request=%u reply=%u drops=%u%s\n",
                   (long)t.tv_sec,t.tv_nsec/1000000,req,rep,lost,i==400?" finished":"");
            fflush(stdout);
        }
        if (lost) return 3;
        if (i!=400) usleep(250000);
    }
    return 0;
}
