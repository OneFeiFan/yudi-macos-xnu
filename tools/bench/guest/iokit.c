// SPDX-License-Identifier: MIT
// The Mach traps and MIG helpers that IOKit.framework has from libSystem.
#include <mach/mach.h>
#include <mach/mig_errors.h>
#include <mach/ndr.h>
#include <mach/port.h>
#ifndef MPO_REPLY_PORT
#define MPO_REPLY_PORT 0x1000
#endif
#include "device.h"
#include "mach_host.h"
NDR_record_t NDR_record = {0, 0, 0, NDR_PROTOCOL_2_0, NDR_INT_LITTLE_ENDIAN, NDR_CHAR_ASCII, NDR_FLOAT_IEEE, 0};
static long trap(long n, long a, long b, long c, long d, long e, long f, long g, long h) {
    register long x16 __asm__("x16") = n, x0 __asm__("x0") = a, x1 __asm__("x1") = b, x2 __asm__("x2") = c, x3 __asm__("x3") = d, x4 __asm__("x4") = e, x5 __asm__("x5") = f, x6 __asm__("x6") = g, x7 __asm__("x7") = h;
    __asm__ volatile("svc #0x80" : "+r"(x0), "+r"(x1) : "r"(x16), "r"(x2), "r"(x3), "r"(x4), "r"(x5), "r"(x6), "r"(x7) : "memory", "cc");
    return x0; }
mach_port_t mach_task_self_;
mach_port_t mach_reply_port(void) { return trap(-26, 0, 0, 0, 0, 0, 0, 0, 0); }
mach_port_t task_self_trap(void) { return trap(-28, 0, 0, 0, 0, 0, 0, 0, 0); }
mach_port_t mach_host_self(void) { return trap(-29, 0, 0, 0, 0, 0, 0, 0, 0); }
static mach_port_t reply;
mach_port_t mig_get_reply_port(void) { if (!reply) { mach_task_self_ = task_self_trap(); mach_port_options_t o = {.flags = MPO_REPLY_PORT}; if (trap(-24, mach_task_self_, (long)&o, 0, (long)&reply, 0, 0, 0, 0)) reply = 0; } return reply; }
void mig_dealloc_reply_port(mach_port_t p) { reply = 0; }
void mig_put_reply_port(mach_port_t p) {}
int mach_msg_calls;
mach_msg_return_t mach_msg(mach_msg_header_t *m, mach_msg_option_t o, mach_msg_size_t s, mach_msg_size_t r, mach_port_name_t p, mach_msg_timeout_t t, mach_port_name_t n) {
    // mach_msg2_trap, the only one 26 and later let programs use. Every message here goes to the kernel.
    unsigned long desc = m->msgh_bits & MACH_MSGH_BITS_COMPLEX ? ((mach_msg_base_t *)m)->body.msgh_descriptor_count : 0;
    return trap(-47, (long)m, (unsigned long)(unsigned)o | 0x200000000ul, m->msgh_bits | (unsigned long)s << 32, m->msgh_remote_port | (unsigned long)m->msgh_local_port << 32,
                (unsigned long)(unsigned)m->msgh_id << 32, desc | (unsigned long)p << 32, r, t); }
int mig_strncpy(char *d, const char *s, int n) { int i = 0; for (; i < n; i++) { d[i] = s[i]; if (!s[i]) return i + 1; } d[n - 1] = 0; return n; }
int mig_strncpy_zerofill(char *d, const char *s, int n) { int r = mig_strncpy(d, s, n); for (int i = r; i < n; i++) d[i] = 0; return r; }
void voucher_dummy(void) {}
mach_port_t io_main(void) { static mach_port_t m; if (!m) { mig_get_reply_port(); if (host_get_io_main(mach_host_self(), &m)) m = 0; } return m; }
int voucher_mach_msg_set(mach_msg_header_t *m) { return 0; }
#undef mach_msg_destroy
void mach_msg_destroy(mach_msg_header_t *m) {}
