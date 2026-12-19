#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
# Reads xnu_m2v.h and writes the regular functions' two ends: gen_client.inc (the call as a message) and gen_server.inc
# (the message as a call). What it cannot do by rule is listed in MANUAL and written by hand in client.c / server.c.
import hashlib, os, re, sys
HERE = os.path.dirname(os.path.abspath(__file__))
# usage: gen.py [xnu_m2v.h [output-directory]]; defaults to writing beside itself
src = open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, '../xnu-cpu-metal/src/xnu-m2v-bridge/include/xnu_m2v.h')).read()
os.chdir(sys.argv[2] if len(sys.argv) > 2 else HERE)
src = re.sub(r'/\*.*?\*/', '', src, flags=re.S)
src = re.sub(r'//[^\n]*', '', src)
HANDLES = re.findall(r'typedef struct (Xm2v\w+) \1;', src)
BLOBS = ['Xm2vTextureDesc', 'Xm2vSamplerDesc', 'Xm2vDepthStencilDesc']
SCALARS = {'uint64_t', 'uint32_t', 'int64_t', 'bool', 'uint8_t', 'size_t', 'float', 'double'}
# These records go over the wire by value. Refuse new pointer or opaque
# members, including in the nested stencil descriptor.
for blob in BLOBS + ['Xm2vStencilDesc']:
    record = re.search(r'typedef\s+struct\s+' + blob + r'\s*{([^{}]*)}\s*' + blob + r'\s*;', src)
    if not record:
        sys.exit(f'missing descriptor: {blob}')
    for field in record[1].split(';'):
        if not field.strip(): continue
        match = re.fullmatch(r'\s*(\w+)\s+\w+\s*', field)
        if not match or match[1] not in SCALARS | {'Xm2vStencilDesc'}:
            sys.exit(f'unsupported wire field: {blob}: {field.strip()}')
MANUAL = set('''xm2v_last_error xm2v_device_open xm2v_device_open_direct xm2v_device_release xm2v_device_name
xm2v_device_max_threads_per_threadgroup xm2v_buffer_new xm2v_buffer_new_page_aligned xm2v_buffer_new_no_copy
xm2v_buffer_new_no_copy_dealloc xm2v_buffer_release xm2v_buffer_contents xm2v_buffer_length xm2v_buffer_did_modify_range
xm2v_texture_replace_region xm2v_texture_get_bytes xm2v_library_new_with_data xm2v_library_function_name_at
xm2v_library_extern_function_name_at xm2v_library_new_function_specialized xm2v_library_new_function_specialized_zero_rest
xm2v_library_new_function_with_descriptor xm2v_argument_encoder_constant_data xm2v_compute_pipeline_new_with_linked
xm2v_render_pipeline_new xm2v_command_buffer_commit xm2v_command_buffer_wait_until_completed xm2v_command_buffer_error
xm2v_render_encoder_new xm2v_compute_encoder_set_bytes xm2v_render_encoder_set_vertex_bytes xm2v_render_encoder_set_fragment_bytes
xm2v_render_encoder_set_viewports xm2v_render_encoder_set_scissor_rects
xm2v_shared_event_notify xm2v_shared_event_wait_until xm2v_pixel_format_is_ycbcr xm2v_command_buffer_status xm2v_command_buffer_new xm2v_command_buffer_release xm2v_texture_gpu_resource_id xm2v_sampler_gpu_resource_id xm2v_buffer_gpu_address
xm2v_argument_encoder_set_argument_buffer xm2v_argument_encoder_set_argument_buffer_array_element xm2v_argument_encoder_set_buffer
xm2v_argument_encoder_set_texture xm2v_argument_encoder_set_sampler xm2v_argument_encoder_set_compute_pipeline
xm2v_argument_encoder_set_render_pipeline'''.split())
# These calls consume a guest context even on refusal. Handle them locally; neither function pointers nor context addresses are IDs.
OWNED_CONTEXT = set('''xm2v_buffer_new_seeded_host_copy xm2v_buffer_new_seeded_retained_host_copy
xm2v_buffer_new_versioned_retained_host_copy xm2v_command_buffer_add_scheduled_handler
xm2v_command_buffer_add_completed_handler xm2v_command_buffer_keep_failed_external_backing'''.split())
MANUAL |= OWNED_CONTEXT | {'xm2v_render_encoder_new_with_target', 'xm2v_render_encoder_memory_barrier_resources'}
# creations answered (ok or not): rare, and their callers act on a failure
SYNC_NEW = set('''xm2v_library_new_function xm2v_library_new_extern_function xm2v_compute_pipeline_new xm2v_function_new_argument_encoder
xm2v_argument_encoder_new_nested xm2v_shared_event_new_with_handle xm2v_shared_event_new_handle'''.split())
SYNC_NEW.update({'xm2v_buffer_new_iosurface_plane', 'xm2v_buffer_new_texture_with_iosurface_ycbcr'})
SYNC_BOOL = set('''xm2v_device_supports_family xm2v_device_supports_texture_sample_count
xm2v_buffer_iosurface_plane_has_policy_shadow xm2v_command_buffer_wait_until_scheduled'''.split())
# Zero is a valid generation; an unavailable device must not look current.
FAILURE = {'xm2v_device_recovery_generation': 'UINT64_MAX', 'xm2v_device_max_viewports': '1'}
# buffers the GPU may write: (function, parameter)
WRITES = {('xm2v_blit_encoder_copy_buffer_to_buffer', 'dst'), ('xm2v_blit_encoder_copy_texture_to_buffer', 'dst'),
          ('xm2v_blit_encoder_fill_buffer', 'buf'), ('xm2v_blit_encoder_synchronize_buffer', 'buf'),
          ('xm2v_compute_encoder_set_buffer', 'buf'), ('xm2v_compute_encoder_use_buffer', 'buf'), ('xm2v_render_encoder_use_buffer', 'buf')}
# textures the GPU may write (a texture over a buffer: its bytes are the buffer's); the rest are only read
TEX_WRITES = {('xm2v_blit_encoder_copy_buffer_to_texture', 'dst'), ('xm2v_blit_encoder_copy_texture_to_texture', 'dst'),
              ('xm2v_blit_encoder_copy_texture', 'dst'), ('xm2v_blit_encoder_copy_texture_slices', 'dst'),
              ('xm2v_blit_encoder_generate_mipmaps', 'tex'), ('xm2v_blit_encoder_synchronize_texture', 'tex'),
              ('xm2v_blit_encoder_synchronize_texture_slice_level', 'tex'),
              ('xm2v_compute_encoder_set_texture', 'tex')}
ENDS = lambda n: n.endswith('_encoder_end')
protos = re.findall(r'^\s*((?:const\s+)?[A-Za-z_][\w ]*?[\s\*]+)(xm2v_\w+)\s*\(([^;{]*?)\)\s*;', src, flags=re.M | re.S)
declared = [name for _, name, _ in protos]
if len(set(declared)) != len(declared) or declared != re.findall(r'\b(xm2v_\w+)\s*\(', src):
    sys.exit('duplicate or unparsed xm2v declaration')
missing = (MANUAL | SYNC_NEW | SYNC_BOOL | FAILURE.keys()) - set(declared)
if missing:
    sys.exit('missing yudi bridge declarations: ' + ', '.join(sorted(missing)))
ops, cl, sv, manual, names = [], [], [], [], []
fixed = []
render = []
results = {"BUFFER_SHARED": "Xm2vBuffer"}
def parse_param(p):
    p = ' '.join(p.split())
    # Only a hand-written
    # function may take this callback, never the regular wire encoder.
    callback = re.fullmatch(r'void\s*\(\s*\*\s*(\w+)\s*\)\s*\(\s*void\s*\*\s*\)', p)
    if callback:
        return 'void (*)(void *)', callback[1], None
    m = re.fullmatch(r'([^()]+?)(\w+)(\[\d+\])?', p)
    if not m:
        sys.exit(f'unsupported parameter: {p}')
    t, n = m.group(1).strip(), m.group(2)
    return t, n, m.group(3)
for ret, name, params in protos:
    ret = ' '.join(ret.split()); names.append(name)
    ps = [] if params.strip() in ('', 'void') else [parse_param(p) for p in params.split(',')]
    ops.append(name)
    obj_type = ret.removesuffix('*').strip()
    if obj_type in HANDLES and ret.endswith('*'): results[name] = obj_type
    if name in MANUAL: manual.append(name); continue
    kinds = []; ok = True
    for t, n, arr in ps:
        base = re.sub(r'^const\s+', '', t).removesuffix('*').strip()
        if arr: ok = False
        elif base in HANDLES and t.endswith('*'): kinds.append(('h', base, n))
        elif base in BLOBS and t.endswith('*'): kinds.append(('b', base, n))
        elif base in SCALARS and '*' not in t: kinds.append(('s', base, n))
        elif t.replace(' ', '') == 'constchar*': kinds.append(('z', base, n))
        else: ok = False
    rbase = ret.removesuffix('*').strip()
    if not ok or not (ret in ('void', 'bool', 'uint64_t', 'uint32_t', 'size_t') or (rbase in HANDLES and '*' in ret)):
        sys.exit(f'cannot generate {name}: {ret} {ps}; define its protocol explicitly')
    isnew = rbase in HANDLES
    sync = (ret in ('uint64_t', 'uint32_t', 'size_t')) or name in SYNC_NEW or name in SYNC_BOOL
    release = name.endswith('_release'); end = ENDS(name)
    sig = ', '.join(f'{t} {n}' for t, n, _ in ps) or 'void'
    c = [f'{ret} {name}({sig}) {{']
    first = kinds[0] if kinds and kinds[0][0] == 'h' else None
    c.append('    xr_lock();')
    fact = {'xm2v_device_recovery_generation': ('has_generation', 'atomic_load_explicit(&f->generation, memory_order_acquire)'),
            'xm2v_device_max_buffer_length': ('max_buffer', 'f->max_buffer'),
            'xm2v_device_max_viewports': ('viewports', 'f->viewports')}.get(name)
    cap = {'xm2v_device_supports_family': 'family', 'xm2v_device_supports_texture_sample_count': 'count'}.get(name)
    if fact or cap:
        c += ['#ifdef XR_RING', '    struct xr_facts *f = xr_device_facts(dev);']
        if fact:
            c += [f'    if (f && f->{fact[0]}) {{', f'        {ret} v = {fact[1]};']
        else:
            c += ['    bool v;', f'    if (f && xr_cap_lookup(OP_{name}, (uint64_t){cap}, &v)) {{']
        c += [f'        xr_hit(f, OP_{name}); xr_unlock(); return v;', '    }', '#endif']
    if isnew: c.append(f'    struct xh *nh = xr_new(K_{rbase}, {"(struct xh *)" + first[2] if first else "0"});')
    is_render = name.startswith('xm2v_render_encoder_')
    if is_render:
        if sync or ret != 'bool' or not first or first[1] != 'Xm2vRenderEncoder' or any(k not in ('h','s') for k,_,_ in kinds):
            sys.exit(f'unsupported direct render signature: {name}')
        render.append((len(ops), name, kinds, end))
        if name == 'xm2v_render_encoder_draw_primitives':
            assert [a[2] for a in kinds] == ['enc','prim','vertex_start','vertex_count','instance_count','base_instance']
            c += ['#ifdef XR_RING',
                  '    if (xr_join_vertex_draw(XID(enc), prim, vertex_start, vertex_count, instance_count, base_instance)) {',
                  '        xr_unlock(); return true;', '    }', '#endif']
        c.append(f'    uint8_t *m = xr_render_begin(OP_{name}, XID({first[2]}));')
    else:
        c.append(f'    uint8_t *m = xr_begin(OP_{name}, {"xr_req()" if sync else "0"});')
    if sync: c.append('    uint64_t req = xr_cur_req;')
    if isnew: c.append('    m = xr_u64(m, nh->id);')
    for k, base, n in (kinds[1:] if is_render else kinds):
        if k == 'h':
            c.append(f'    m = xr_u64(m, XID({n}));')
            if base == 'Xm2vBuffer' and first and first[1] in ('Xm2vComputeEncoder', 'Xm2vRenderEncoder', 'Xm2vBlitEncoder', 'Xm2vCommandBuffer'):
                w = '1' if (name, n) in WRITES else '0'
                if name == 'xm2v_render_encoder_use_buffer': w = '(usage & 2) != 0'
                c.append(f'    xr_ref_buffer((struct xh *){first[2]}, (struct xh *){n}, {w});')
            if base == 'Xm2vTexture' and first and first[1] in ('Xm2vComputeEncoder', 'Xm2vRenderEncoder', 'Xm2vBlitEncoder', 'Xm2vCommandBuffer'):
                w = '1' if (name, n) in TEX_WRITES else '0'
                if name in ('xm2v_render_encoder_use_texture', 'xm2v_compute_encoder_use_texture'): w = '(usage & 2) != 0'
                c.append(f'    xr_ref_texture((struct xh *){first[2]}, (struct xh *){n}, {w});')
        elif k == 'b': c.append(f'    m = xr_bytes(m, {n}, sizeof *{n});')
        elif k == 'z': c.append(f'    m = xr_str(m, {n});')
        elif base in ('float', 'double'): c.append(f'    m = xr_f64(m, {n});')
        else: c.append(f'    m = xr_u64(m, (uint64_t){n});')
    c.append('    xr_render_end(m);' if is_render else '    xr_end(m);')
    if name == 'xm2v_render_encoder_set_vertex_buffer':
        assert [a[2] for a in kinds] == ['enc','buf','offset','index']
        c += ['#ifdef XR_RING', '    if (!xr_msg && buf) xr_batch.vertex_end = xr_outn;', '#endif']
    if isnew and rbase == 'Xm2vTexture':   # its pixel format, for the size of its regions' rows
        desc = [n for k, base, n in kinds if k == 'b' and base == 'Xm2vTextureDesc']
        if desc: c.append(f'    nh->fmt = {desc[0]}->pixel_format;')
        elif any(n == 'pixel_format' for k, base, n in kinds): c.append(f'    nh->fmt = pixel_format ? pixel_format : ((struct xh *){first[2]})->fmt;')
        # A view inherits its texture's buffer. A plane (including YCbCr)
        # holds the first argument's buffer, not the device or a raw pointer.
        if first and first[1] == 'Xm2vBuffer': c.append(f'    nh->buf = (struct xh *){first[2]}; xr_retain(nh->buf);')
        if first and first[1] == 'Xm2vTexture': c.append(f'    nh->buf = ((struct xh *){first[2]})->buf; if (nh->buf) xr_retain(nh->buf);')
    if release or end: c.append(f'    xr_free((struct xh *){first[2]});')
    if sync:
        if cap:
            c += ['#ifdef XR_RING', f'    if (f) return xr_cap_reply(req, OP_{name}, (uint64_t){cap});', '#endif']
        if name in FAILURE:
            c.append(f'    uint64_t len, r = {FAILURE[name]}; uint8_t *data = xr_wait(req, &len);')
            c.append('    if (data && len == sizeof r) memcpy(&r, data, sizeof r);')
            c.append('    free(data);')
        else:
            c.append('    uint64_t r = xr_wait_u64(req);')   # drops the lock
        if isnew: c.append(f'    if (!r) {{ xr_lock(); xr_free(nh); xr_unlock(); return 0; }}\n    return ({ret})nh;')
        elif ret == 'bool': c.append('    return r != 0;')
        else: c.append(f'    return ({ret})r;')
    else:
        c.append('    xr_unlock();')
        if isnew: c.append(f'    return ({ret})nh;')
        elif ret == 'bool': c.append('    return true;')
    c.append('}')
    cl.append('\n'.join(c))
    # These are the only records that never lend a wire address to the runtime.
    direct = kinds and all(k in ('h', 's') for k, _, _ in kinds)
    if direct:
        fixed.append((name, (len(kinds) + int(isnew)) * 8))
    s = [f'case OP_{name}: {{']
    args = []
    failure = FAILURE.get(name, '0')
    rejected = ('sv_set(nid, 0); ' if isnew else '') + (f'sv_answer_u64(h.req, {failure}); ' if sync else '')
    if isnew: s.append('    uint64_t nid = sv_u64(&m);')
    for i, (k, base, n) in enumerate(kinds):
        # a null handle after the first is the caller's (it unbinds, or the bridge says what is wrong with it); an id
        # that names nothing is not
        if k == 'h': s.append(f'    uint64_t i{i} = sv_u64(&m); {base} *a{i} = sv_obj(i{i}); if (!a{i}{" && i%d" % i if i else ""}) {{ sv_null(h.op, {i}); {rejected}break; }}'); args.append(f'a{i}')
        elif k == 'b': s.append(f'    {base} *a{i} = sv_blob(&m, sizeof({base}));'); args.append(f'a{i}')
        elif k == 'z': s.append(f'    const char *a{i} = sv_str(&m);'); args.append(f'a{i}')
        elif base in ('float', 'double'): s.append(f'    double a{i} = sv_f64(&m);'); args.append(f'({base})a{i}')
        else: s.append(f'    uint64_t a{i} = sv_u64(&m);'); args.append(f'({base})a{i}')
    if direct: s += ['#ifdef XR_RING', '    sv_unpin();', '#endif']
    call = f'{name}({", ".join(args)})'
    s.append(f'    if (sv_bad) {{ sv_short(h.op); {rejected}break; }}')
    if isnew:
        s.append(f'    void *o = {call}; sv_set(nid, o); if (!o) sv_fail(h.op);')
        if sync: s.append('    sv_answer_u64(h.req, o != 0);')
    # Keep the ordinary request and validation. Only the host reply is deferred.
    elif name == 'xm2v_command_buffer_wait_until_scheduled':
        s.append('    wait_scheduled(h.req, a0);')
    elif sync: s.append(f'    sv_answer_u64(h.req, (uint64_t){call});')
    elif ret == 'bool': s.append(f'    if (!{call}) sv_fail(h.op);')
    else: s.append(f'    {call};')
    if release or end: s.append('    sv_set(i0, 0);')
    s.append('    break; }')
    sv.append('\n'.join(s))
open('gen_ops.h', 'w').write('enum {\n    OP_NONE,\n' + ''.join(f'    OP_{n},\n' for n in ops) + '    OP_BUFFER_WRITE, OP_BUFFER_READ, OP_GET_BYTES_CHANGED, OP_BUFFER_SHARED, OP_COUNT\n};\n' +
    'static const char *const op_names[] = { "none", ' + ', '.join(f'"{n[5:]}"' for n in ops) + ', "buffer_write", "buffer_read", "get_bytes_changed", "buffer_shared" };\n' +
    'enum { K_NONE, ' + ', '.join('K_' + h for h in HANDLES) + ' };\n')
with open('gen_ops.h', 'a') as out:
    out.write('#ifdef XR_RING\nstatic inline unsigned xr_fixed_bytes(unsigned op) {\n')
    out.write('    static const unsigned short size[OP_COUNT] = {\n')
    for name, size in fixed:
        out.write(f'        [OP_{name}] = {size},\n')
    out.write('    };\n    return op < OP_COUNT ? size[op] : 0;\n}\n#endif\n')
open('gen_client.inc', 'w').write('\n'.join(cl) + '\n')
open('gen_server.inc', 'w').write('\n'.join(sv) + '\n')
# Only the Linux host consumes these files. The two native components
# may be upgraded separately, so bind op numbers, kinds and signatures
# together without changing any guest protocol constants or record sizes.
schema = hashlib.sha256(repr((HANDLES, render)).encode()).hexdigest()[:16]
compact = hashlib.sha256(repr(('render8-vertex-draw-40-v1', HANDLES, render)).encode()).hexdigest()[:16]
with open('gen_ops.h', 'a') as out:
    out.write(f'#ifdef XR_RING\n#define XR_RENDER8_SCHEMA UINT64_C(0x{compact})\n#define XR_VERTEX_DRAW UINT32_C(0x40000000)\n#endif\n')
with open('gen_render.h', 'w') as out:
    out.write(f'#define XR_RENDER_SCHEMA UINT64_C(0x{schema})\n')
    out.write('static inline bool xr_is_render(uint32_t op) {\n    switch (op) {\n')
    out.write('    case XR_VERTEX_DRAW:\n')
    for _, name, _, _ in render:
        out.write(f'    case OP_{name}:\n')
    out.write('        return true;\n    default: return false;\n    }\n}\n')
    out.write('static inline uint8_t xr_result_kind(uint32_t op) {\n')
    out.write('    static const uint8_t kinds[OP_COUNT] = {\n')
    for name, kind in results.items():
        out.write(f'        [OP_{name}] = K_{kind},\n')
    out.write('    };\n    return op < OP_COUNT ? kinds[op] : K_NONE;\n}\n')
with open('gen_render.rs', 'w') as out:
    out.write(f'const SCHEMA: u64 = 0x{schema};\n')
    out.write(f'#[no_mangle]\npub static yudi_host_render8_schema: u64 = 0x{compact};\n')
    # Only render8 negotiates this record. Never accept it as a v4 op.
    binding = next(i for i,r in enumerate(render) if r[1].endswith('_set_vertex_buffer'))
    drawing = next(i for i,r in enumerate(render) if r[1].endswith('_draw_primitives'))
    assert len(render[binding][2]) == 4 and len(render[drawing][2]) == 6
    out.write(f'''const VERTEX_DRAW: u32 = 0x40000000;
const BIND_OP: u32 = {render[binding][0]};
const DRAW_OP: u32 = {render[drawing][0]};
''')
    out.write('''unsafe fn vertex_draw(input: &mut Input) -> (i32, u32) {
    let Some(enc) = input.encoder(ENC_KIND) else { return (1, BIND_OP) };
    let id = input.word(1);
    let buffer = input.object(id, BUF_KIND, false);
    let offset = input.word(2);
    let options = input.word(3);
    let vertices = input.word(4);
    let slot = (options & 255) as u32;
    let prim = options >> 8 & 255;
    let instances = options >> 16 & 65535;
    let base = options >> 32;
    let first = vertices & 0xffff_ffff;
    let count = vertices >> 32;
    // Snapshot every argument before returning any ring storage.
    input.release();
    let bound = buffer.is_some_and(|buf|
        super::xm2v_render_encoder_set_vertex_buffer::run(enc.cast(), buf.cast(), offset, slot));
    // The two independent dispatches used to continue after a failed bind.
    // Keep that order and attribute the first failure to its original op.
    let drawn = super::xm2v_render_encoder_draw_primitives::run(enc.cast(), prim, first, count, instances, base);
TRACE    if !bound { (if buffer.is_none() { 2 } else { -1 }, BIND_OP) }
    else if !drawn { (-1, DRAW_OP) }
    else { (0, VERTEX_DRAW) }
}
'''.replace('ENC_KIND',str(HANDLES.index('Xm2vRenderEncoder')+1)).replace('BUF_KIND',str(HANDLES.index('Xm2vBuffer')+1)).replace('TRACE',''))
    out.write('fn render_bytes(op: u32) -> Option<usize> {\n    match op {\n')
    for op, _, kinds, _ in render:
        out.write(f'        {op} => Some({len(kinds)*8}),\n')
    out.write('        _ => None,\n    }\n}\n')
    out.write('unsafe fn execute(input: &mut Input, op: u32, len: u64) -> Option<i32> {\n')
    out.write('    let ok = match (op, len) {\n')
    for op, name, kinds, end in render:
        out.write(f'        ({op}, {8*len(kinds)}) => {{\n')
        args = []
        for i, (kind, base, _) in enumerate(kinds):
            read = f'input.word({i})'
            if kind == 'h':
                tag = HANDLES.index(base) + 1
                if i == 0:
                    if end: out.write('            let id0 = input.id;\n')
                    out.write(f'            let Some(a0) = input.encoder({tag}) else {{ return Some(1) }};\n')
                else:
                    out.write(f'            let Some(a{i}) = input.object({read}, {tag}, true) else {{ return Some({i+1}) }};\n')
                args.append(f'a{i}.cast()')
            else:
                scalar = {'uint64_t':'u64','uint32_t':'u32','int64_t':'i64','uint8_t':'u8','size_t':'usize'}
                if base in ('float', 'double'):
                    read = f'f64::from_bits({read})' + (' as f32' if base == 'float' else '')
                elif base == 'bool':
                    read += ' != 0'
                elif base != 'uint64_t':
                    read += f' as {scalar[base]}'
                out.write(f'            let a{i} = {read};\n')
                args.append(f'a{i}')
        if end: out.write('            input.ended = id0;\n')
        out.write(f'            input.release();\n            super::{name}::run({", ".join(args)})\n        }}\n')
    out.write('        _ => return None,\n    };\n    Some(if ok { 0 } else { -1 })\n}\n')
print(len(ops), 'functions,', len(cl), 'generated,', len(manual), 'by hand:', ' '.join(m[5:] for m in manual))
