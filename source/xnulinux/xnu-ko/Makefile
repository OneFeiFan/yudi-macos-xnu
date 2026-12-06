# SPDX-License-Identifier: APSL-2.0
# xnu.ko: the APSL side. Out-of-tree, non-GPL module that only uses fki.h.
obj-m += xnu.o
xnu-y := xnu_main.o macho.o adt.o world.o
ccflags-y += -Wno-declaration-after-statement
# 5.10 builds C as gnu89 (C11 came with 5.18); xnu.ko is written in C99/C11 (for-loop declarations)
ccflags-y += -std=gnu11
# Newer Clang enables zero initialization without the old opt-in.
ccflags-remove-y += -enable-trivial-auto-var-init-zero-knowing-it-will-be-removed-from-clang
