// SPDX-License-Identifier: MIT
// Interfaces, as ifconfig and ipconfigd use them.
#pragma once
#include "sys.h"
struct ifreq_ { char name[16]; union { short flags; u8 b[16]; int i; u32 u[4]; } u; };
#define IOC(d, g, n, t) ((u32)(d) | ((sizeof(t) & 0x1fff) << 16) | ((g) << 8) | (n))
enum { IOW = 0x80000000u, IOR = 0x40000000, IOWR = 0xc0000000u, IOV = 0x20000000 };
static int ctl_s = -1;
static int ctl(void) { if (ctl_s < 0) ctl_s = S(sSOCKET, 2, 2, 0); return ctl_s; }
static void setname(char *d, const char *s) { memset(d, 0, 16); for (int i = 0; s[i] && i < 15; i++) d[i] = s[i]; }
static int if_flags(const char *n) { struct ifreq_ r; memset(&r, 0, sizeof r); setname(r.name, n); long e = S(sIOCTL, ctl(), IOC(IOWR, 'i', 17, struct ifreq_), &r); return e < 0 ? (int)e : (u16)r.u.flags; }
static int if_up(const char *n) { struct ifreq_ r; int f = if_flags(n); if (f < 0) return f; memset(&r, 0, sizeof r); setname(r.name, n); r.u.flags = f | 1; return S(sIOCTL, ctl(), IOC(IOW, 'i', 16, struct ifreq_), &r); }
static int if_mac(const char *n, u8 *mac) {   // SIOCGIFLLADDR
    struct ifreq_ r; memset(&r, 0, sizeof r); setname(r.name, n); long e = S(sIOCTL, ctl(), IOC(IOWR, 'i', 158, struct ifreq_), &r); if (e < 0) return e; memcpy(mac, r.u.b + 2, 6); return 0; }
static int if_addr(const char *n, u32 ip) {   // SIOCAIFADDR
    struct { char name[16]; u8 a[16], b[16], m[16]; } r; memset(&r, 0, sizeof r); setname(r.name, n);
    r.a[0] = r.b[0] = r.m[0] = 16; r.a[1] = r.b[1] = r.m[1] = 2; memcpy(r.a + 4, &ip, 4); r.m[4] = r.m[5] = r.m[6] = 255; u32 bc = ip | 0xff000000; memcpy(r.b + 4, &bc, 4);
    return S(sIOCTL, ctl(), (u32)IOW | (64 << 16) | ('i' << 8) | 26, &r); }
static void if_list(char *out, int max) {     // names from the routing sysctl: link entries only
    int mib[6] = {4, 17, 0, 18, 3, 0}; static u8 b[16384]; u64 n = sizeof b; int k = 0; out[0] = 0;
    if (S(sSYSCTL, mib, 6, b, &n, 0, 0) < 0) return;
    for (u64 o = 0; o + 4 < n;) { u16 l = *(u16 *)(b + o); if (!l) break; if (b[o + 3] == 0xe) { u8 *sdl = b + o + 112; int nl = sdl[5]; if (k + nl + 2 < max) { memcpy(out + k, sdl + 8, nl); k += nl; out[k++] = ' '; out[k] = 0; } } o += l; } }
