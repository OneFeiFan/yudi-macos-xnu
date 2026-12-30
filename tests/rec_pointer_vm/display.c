// SPDX-License-Identifier: GPL-3.0-or-later
// The projected REC display with its real main loop. Only the panel is fake:
// no frame is ever completed, so no DRM call is made.
#define main native_main
#include "native.c"
#undef main
int main(int argc, char **argv)
{
    struct panel p = {.fd = -1, .hz = 60, .count = YUDI_MIXERS};
    if (argc != 2) return 2;
    setvbuf(stdout, NULL, _IOLBF, 0);
    signal(SIGTERM, stop);
    for (unsigned i = 0; i < SLOTS; ++i) p.dma[i] = memfd_create("dma", MFD_CLOEXEC);
    return run(&p, argv[1], NULL);
}
