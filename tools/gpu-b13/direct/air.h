// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

// Borrowed only until yudi_air_compile returns. No data crosses the ring in
// this format. The plugin still sends OP_xm2v_library_new_with_data.
struct air_source {
    const void *bytes;
    size_t len;
    const char *name;
    size_t name_len;
};
struct air_module {
    const uint32_t *words;
    size_t count;
    const char *entry;
    // Set 0, binding 0. Indices refer to Metal fragment argument slots.
    uint32_t combined, texture_slot, sampler_slot;
};
typedef bool (*air_pair)(void *, const struct air_module *, const struct air_module *);
bool yudi_air_compile(const struct air_source *, const struct air_source *, void *, air_pair);

// One owner, one pipeline, sequential draws. No retained guest pointer.
// Keep the grant alive for the call. On failure close the pass without
// publishing its buffer. On success the fence and GPU import are retired.
struct yudi_tu_pass;
struct yudi_tu_pass *yudi_tu_prepare(uint32_t width, uint32_t height, uint32_t pitch,
                                     const struct air_source *vs, const struct air_source *fs);
bool yudi_tu_surface(struct yudi_tu_pass *pass, int fd);
void yudi_tu_release(struct yudi_tu_pass *pass);
int yudi_air_test(int argc, char **argv);
#ifdef __cplusplus
}
#endif
