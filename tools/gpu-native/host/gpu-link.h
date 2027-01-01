/* SPDX-License-Identifier: MIT */
/* Between xnu.ko and yudi_gpu.ko. Lending pages needs functions the kernel
 * keeps for GPL modules, which xnu.ko is not: as with yudi_dma16.ko, the GPL
 * side is a module of its own and this is all the two know of each other. */
#ifndef YUDI_GPU_LINK_H
#define YUDI_GPU_LINK_H
#include <linux/module.h>
#include <linux/types.h>

struct yg_guest {
	struct module *owner;			/* referenced while its memory is lent */
	void *(*ram)(u64 pa, u64 bytes);	/* the address of guest memory, NULL when it is not one piece of it */
	void (*poke)(int cpu);			/* interrupt the guest where yudi_gpu_bell(cpu) last came from. Any context. */
};
/* The guest begins. guest stays until yudi_gpu_end() was true. */
int yudi_gpu_start(const struct yg_guest *guest, int cpu);
/* From the guest, with interrupts off. */
int yudi_gpu_attach(u64 pa);
/* Caller owns one reference to this exact desktop job's sync_file. */
struct file *yudi_gpu_panel_file(u32 seq);
void yudi_gpu_bell(int cpu);
/* The guest is over. True once nobody has any of its pages: only then may they
 * be freed. A run is part of xnu.ko's init, whose failure no reference holds
 * up, so it has to ask. May sleep ten seconds. */
bool yudi_gpu_end(void);
#endif
