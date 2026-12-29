// SPDX-License-Identifier: GPL-2.0-or-later
// Include only in the paired test build of the B13 host. Keep the original
// parent, PID, ring and grant socket. Never retry an OPEN on another renderer.
#include "proto.h"
#include "tu-profile.h"

static int tu_select(struct xr_ring *r, char **args) {
    const char *worker = getenv("YUDI_TU_WORKER");
    if (!worker || !*worker) return 0;
    // B13 publishes OPEN atomically in an empty v4 ring. Never advance
    // either index. The worker validates the complete request again.
    size_t n = xr_ring_available(r, &r->lane[0], 0, false, true);
    struct xr_hdr h;
    uint64_t version;
    if (n < sizeof h) return -1;
    memcpy(&h, r->bytes[0], sizeof h);
    if (h.op != OP_xm2v_device_open) return 0;
    if (h.pad || h.len != 16 || !h.req || h.req == XR_CALLBACK || n < sizeof h + 16) return -1;
    memcpy(&version, r->bytes[0] + sizeof h + sizeof(uint64_t), sizeof version);
    if (version == XR_VERSION) return 0;
    if (version != YUDI_TU_VERSION || worker[0] != '/') return -1;

    char *ld = getenv("YUDI_M2V_LD"), *lib = getenv("YUDI_M2V_LIB");
    if (!!ld != !!lib || fcntl(4, F_SETFD, 0)) return -1;
    // The executable and loader come from the host configuration only.
    char *cmd[] = {ld, "--library-path", lib, (char *)worker, "--renderer",
                   args[0], args[1], args[2], args[3], NULL};
    fprintf(stderr, "direct B13 OPEN token=%llu pid=%ld\n",
            (unsigned long long)r->token, (long)getpid());
    execv(ld ? ld : worker, ld ? cmd : cmd + 3);
    perror("direct B13 worker");
    return -1;
}
