// SPDX-License-Identifier: MIT
// Raw Darwin system calls for programs without libSystem.
#pragma once
typedef unsigned char u8; typedef unsigned short u16; typedef unsigned int u32; typedef unsigned long u64; typedef long i64;
static inline i64 sys(long n, long a, long b, long c, long d, long e, long f) {
    register long x16 __asm__("x16") = n, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c, x3 __asm__("x3") = d, x4 __asm__("x4") = e, x5 __asm__("x5") = f;
    long bad;
    __asm__ volatile("svc #0x80\n\tcset %1, cs" : "+r"(x0), "=r"(bad), "+r"(x1) : "r"(x16), "r"(x2), "r"(x3), "r"(x4), "r"(x5) : "memory", "cc");
    return bad ? -x0 : x0;
}
#define S(n, ...) S_(n, ##__VA_ARGS__, 0, 0, 0, 0, 0, 0)
#define S_(n, a, b, c, d, e, f, ...) sys(n, (long)(a), (long)(b), (long)(c), (long)(d), (long)(e), (long)(f))
enum { sEXIT = 1, sREAD = 3, sWRITE = 4, sOPEN = 5, sCLOSE = 6, sGETPID = 20, sMOUNT = 167, sIOCTL = 54, sREBOOT = 55, sDUP2 = 90, sSELECT = 93, sSOCKET = 97, sBIND = 104, sSETSOCKOPT = 105, sGETTIMEOFDAY = 116, sSENDTO = 133, sRECVFROM = 29, sSYSCTL = 202, sSYSCTLBYNAME = 274, sSYNC = 36, sGETFSSTAT = 347 };
void *memcpy(void *, const void *, u64); void *memset(void *, int, u64);
static inline u64 len(const char *s) { u64 n = 0; while (s[n]) n++; return n; }
static inline void *memset_(void *p, int v, u64 n) { for (u64 i = 0; i < n; i++) ((volatile u8 *)p)[i] = v; return p; }
static inline void *memcpy_(void *d, const void *s, u64 n) { for (u64 i = 0; i < n; i++) ((volatile u8 *)d)[i] = ((const u8 *)s)[i]; return d; }
static inline int memcmp(const void *a, const void *b, u64 n) { for (u64 i = 0; i < n; i++) if (((u8 *)a)[i] != ((u8 *)b)[i]) return 1; return 0; }
static int out_fd = 1;
static void vput(const char *f, __builtin_va_list v) {
    char b[512]; int n = 0;
    for (; *f && n < 480; f++) {
        if (*f != '%') { b[n++] = *f; continue; }
        f++; int w = 0; while (*f >= '0' && *f <= '9') w = w * 10 + *f++ - '0';
        if (*f == 's') { const char *s = __builtin_va_arg(v, const char *); while (s && *s && n < 480) b[n++] = *s++; }
        else if (*f == 'd') { long x = __builtin_va_arg(v, long); char t[24]; int k = 0; u64 y = x < 0 ? -x : x; if (x < 0) b[n++] = '-'; do t[k++] = '0' + y % 10; while (y /= 10); while (k) b[n++] = t[--k]; }
        else if (*f == 'x') { u64 y = __builtin_va_arg(v, u64); char t[24]; int k = 0; do t[k++] = "0123456789abcdef"[y & 15]; while (y >>= 4); while (k < w) t[k++] = '0'; while (k) b[n++] = t[--k]; }
        else b[n++] = *f;
    }
    S(sWRITE, out_fd, b, n);
}
static void put(const char *f, ...) { __builtin_va_list v; __builtin_va_start(v, f); vput(f, v); __builtin_va_end(v); }
static u64 now_ms(void) { long t[2] = {0}; S(sGETTIMEOFDAY, t, 0); return t[0] * 1000 + (int)t[1] / 1000; }
static void msleep(u32 ms) { long t[2] = {ms / 1000, (ms % 1000) * 1000}; S(sSELECT, 0, 0, 0, 0, t); }
