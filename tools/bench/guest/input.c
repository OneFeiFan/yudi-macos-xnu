// SPDX-License-Identifier: MIT
#include "sys.h"
int main_(void) { int fd = S(sOPEN, "/dev/console", 2); if (fd >= 0) out_fd = fd; msleep(1500); put("BENCH: ready\n"); for (;;) msleep(60000); }
__asm__(".globl start\n.p2align 2\nstart:\n\tmov x29, #0\n\tb _main_\n");
