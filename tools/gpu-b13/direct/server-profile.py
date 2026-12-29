#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build an isolated subset from the paired decoder. Keep its record parsing,
object table, grants, answers and workers. Never install it as the desktop."""
from pathlib import Path
import re
import sys

source, out = map(Path, sys.argv[1:3])
if sys.argv[3:] not in ([], ["--paired-worker"]):
    sys.exit("expected [--paired-worker]")
manual = set("""device_open last_error device_name device_max_threads_per_threadgroup
buffer_release library_new_with_data render_pipeline_new command_buffer_new
command_buffer_release command_buffer_commit command_buffer_status
command_buffer_wait_until_completed render_encoder_new""".split())
generated = set("""device_supports_family device_supports_texture_sample_count
device_max_buffer_length device_max_viewports
buffer_new_iosurface_plane texture_release library_release library_function_count
library_new_function function_release function_type render_pipeline_release
queue_new queue_release command_buffer_wait_until_scheduled command_buffer_error_code
render_encoder_set_pipeline render_encoder_draw_primitives render_encoder_draw_indexed_primitives render_encoder_end
render_encoder_set_scissor render_encoder_set_viewport render_encoder_set_blend_color
sampler_new sampler_release render_encoder_set_fragment_texture render_encoder_set_fragment_sampler
blit_encoder_new blit_encoder_end
blit_encoder_copy_texture_to_buffer blit_encoder_copy_texture_to_texture
blit_encoder_copy_buffer_to_texture""".split())


def select(text, names, indent):
    cases = re.split(r'(?m)(?=^' + indent + r'case OP_)', text)
    keep = [cases[0]]
    missing = set(names)
    for case in cases[1:]:
        op = re.match(r'\s*case OP_(?:xm2v_)?(\w+):', case).group(1)
        if op in names:
            missing.remove(op)
            keep.append(case)
    if missing:
        raise ValueError(f"paired B13 profile lost cases {missing}")
    return ''.join(keep)


def change(text, before, after):
    if text.count(before) != 1:
        raise ValueError(f"unexpected B13 input around {before!r}")
    return text.replace(before, after)


# One request slab lives for the host endpoint, not for each renderer.
# Return it even on early open failure and the single-session CLOSE path.
h = (source / 'hostcall.c').read_text()
h = change(h, 'int main(int argc, char **argv) {',
           'static int endpoint(char **, struct frame *);\nint main(int argc, char **argv) {')
h = change(h, '    if (!msg) return 2;', """    if (!msg) return 2;
    int result = endpoint(argv, msg);
    free(msg);
    return result;
}

static int endpoint(char **argv, struct frame *msg) {""")
# All child renderers of one endpoint must see the same recovery generation.
# A new endpoint starts with no outstanding grants and a new monotonic stamp.
h = change(h, '    int ring = xr_maps_ring_fd(s->maps);', """    int ring = xr_maps_ring_fd(s->maps);
    static uint64_t epoch;
    if (!epoch) {
        struct timespec now;
        if (clock_gettime(CLOCK_BOOTTIME, &now) != 0) {
            int err = errno;
            posix_spawn_file_actions_destroy(&actions);
            return -err;
        }
        epoch = (uint64_t)now.tv_sec * 1000000000 + now.tv_nsec;
    }
    atomic_store_explicit(&xr_maps_ring(s->maps)->facts.generation, epoch, memory_order_release);""")
if sys.argv[3:]:
    # Keep the paired B13 server, client, maps and version unmodified.
    # Peek only in the already forked child, before closing its ring fd.
    h = change(h, 'static int renderer_main(char **args) {',
               '#include "tu-worker.h"\nstatic int renderer_main(char **args) {')
    h = change(h, '    close(3);\n    if (r == MAP_FAILED || r->magic != XR_RING_MAGIC || !r->token) return 2;',
               """    if (r == MAP_FAILED || r->magic != XR_RING_MAGIC || !r->token) return 2;
    if (tu_select(r, args) < 0) {
        xr_ring_stop(r);
        return 2;
    }
    close(3);""")
    (out / 'hostcall.c').write_text(h)
    sys.exit(0)
(out / 'hostcall.c').write_text(h)

s = (source / 'server.c').read_text()
# Never let an optional M2V callback interpret a direct renderer object.
s = change(s, '    f->has_generation = mirror_bound;', """    if (atomic_load_explicit(&f->generation, memory_order_acquire) == UINT64_MAX) _exit(2);
    f->has_generation = true;""")
s = change(s, 'yudi_host_recovery_mirror && yudi_host_recovery_mirror(dev, &f->generation)', 'false')
s = change(s, 'if (ready && yudi_host_render_v1 &&', 'if (false && ready && yudi_host_render_v1 &&')
s = change(s, 'return yudi_host_render_v1 && &yudi_host_render8_schema &&', 'return false &&')
s = change(s, 'yudi_xt10_id ? yudi_xt10_id(cb) : 0', '0')
s = change(s, 'if (yudi_host_commands_v1) yudi_host_commands_v1(start,seq,req,id,1);', '')
s = change(s, 'if (yudi_host_commands_v1) yudi_host_commands_v1(now,0,0,0,2);', '')
s = change(s, 'if (!yudi_host_recovery_mirror(sv_obj(1), NULL)) _exit(2);', '_exit(2);')
old = s[s.index('        case OP_xm2v_device_open:'):s.index('#include "gen_server.inc"')]
s = change(s, old, select(old, manual | {'BUFFER_SHARED'}, '        '))
# Commit is synchronous in this subset. Keep the stock client wait path.
s = change(s, s[s.index('        case XR_COMMIT_NOTIFY:'):s.index('        case XR_DRAIN:')], '')
s = change(s, 'uint64_t opened = d ? XR_NOTIFY_OPEN : 0;', 'uint64_t opened = d != NULL;')
# A partial renderer must not acknowledge any unsupported asynchronous state.
s = change(s, '            if (h.req) sv_answer_u64(h.req, 0);\n        }',
           '            _exit(2);\n        }')
s = change(s, '            sv_answer_u64(h.req, st_fail ? 0 : command_ring->token);',
           '''            for (size_t k = 2; k < nobj; ++k)
                if (obj[k] || sbufs[k]) _exit(2);
            xm2v_device_release(sv_obj(1));
            sv_set(1, NULL);
            sv_answer_u64(h.req, st_fail ? 0 : command_ring->token);''')
# No external shader libraries, event or compute support in this profile.
s = change(s, ' : xm2v_library_extern_function_name_at(o, i, s, sizeof s);', ' : 0;')
s = change(s, 'else sv_answer_u64(j->req, xm2v_shared_event_wait_until(j->ev, j->value, j->timeout));',
           'else _exit(2);')
(out / 'server.c').write_text(s)
inc = out / 'gen_server.inc'
inc.write_text(select(inc.read_text(), generated, ''))
# In the isolated Linux model pass the borrowed memfd from the original slot
# to the software Vulkan host-pointer importer. Device builds use DMA-BUF.
x = (source / 'xnu-map.c').read_text()
x = change(x, '    // Regular files are never advertised as hardware DMA-BUFs.\n'
           '    Xm2vBuffer *buf = xm2v_buffer_new_no_copy_dealloc(dev, b->va, bytes, 0, gpu_drop, b);',
           '''    extern Xm2vBuffer *yudi_model_grant(Xm2vDevice *, void *, uint64_t, int, uint64_t,
                                        Xm2vDeallocatorFn, void *);
    Xm2vBuffer *buf = yudi_model_grant(dev, b->va, bytes, b->fd, b->size, gpu_drop, b);''')
(out / 'xnu-map.c').write_text(x)
