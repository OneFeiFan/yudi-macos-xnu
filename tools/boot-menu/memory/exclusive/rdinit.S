/* SPDX-License-Identifier: MIT */
/* Tiny QEMU rdinit. The sole payload is the above local diagnostic module. */
.global _start
.text
_start:
    adr x0, module
    adr x1, end
    sub x1, x1, x0
    adr x2, params
    mov x8, #105
    svc #0
    mov x8, #93
    svc #0
params:
    .byte 0
.section .rodata
.balign 16
module:
    .incbin "check.ko"
end:
