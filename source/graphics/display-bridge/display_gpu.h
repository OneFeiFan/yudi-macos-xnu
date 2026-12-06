#pragma once

#include "anland_device.h"
#include <stdbool.h>
#include <stdint.h>

struct gpu_display;
struct gpu_display *gpu_display_create(uint32_t width, uint32_t height, bool shared);
void gpu_display_destroy(struct gpu_display *gpu);
bool gpu_display_import(struct gpu_display *gpu, unsigned index,
                        const anland_device_fb_t *fb);
bool gpu_display_release(struct gpu_display *gpu);
/* Returns a sync-file FD owned by the caller, or -1 on failure.
 * A NULL source repeats the previous uploaded frame. */
int gpu_display_present(struct gpu_display *gpu, unsigned index,
                        const uint8_t *source);

bool gpu_display_import_source(struct gpu_display *, unsigned, const anland_device_fb_t *);
bool gpu_display_wait(struct gpu_display *);
/* Initializes an imported target to opaque black and gives back its sync-file FD. */
int gpu_display_clear_target(struct gpu_display *, unsigned);
int gpu_display_present_shared(struct gpu_display *, unsigned, unsigned);

bool gpu_display_release_direct(struct gpu_display *, unsigned);
bool gpu_display_import_direct(struct gpu_display *, unsigned, const anland_device_fb_t *);
int gpu_display_present_direct(struct gpu_display *, unsigned, unsigned);

bool gpu_display_import_render_source(struct gpu_display *, unsigned, const anland_device_fb_t *);
int gpu_display_render_source(struct gpu_display *, unsigned, const uint8_t rgb[4][3]);
bool gpu_display_drop_render_source(struct gpu_display *, unsigned);
