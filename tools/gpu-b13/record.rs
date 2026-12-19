// SPDX-License-Identifier: GPL-2.0-or-later
#![allow(unused_variables)]
mod xm2v_render_encoder_set_pipeline { pub fn run(
    enc: *mut std::ffi::c_void,
    pso: *mut std::ffi::c_void,
) -> bool { true } }
mod xm2v_render_encoder_set_depth_stencil { pub fn run(
    enc: *mut std::ffi::c_void,
    ds: *mut std::ffi::c_void,
) -> bool { true } }
mod xm2v_render_encoder_set_color_store_action { pub fn run(
    enc: *mut std::ffi::c_void,
    action: u64, index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_depth_store_action { pub fn run(
    enc: *mut std::ffi::c_void,
    action: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_stencil_store_action { pub fn run(
    enc: *mut std::ffi::c_void,
    action: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_stencil_reference_values { pub fn run(
    enc: *mut std::ffi::c_void,
    front: u32,
    back: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_blend_color { pub fn run(
    enc: *mut std::ffi::c_void,
    r: f32,
    g: f32,
    b: f32,
    a: f32,
) -> bool { true } }
mod xm2v_render_encoder_set_viewport { pub fn run(
    enc: *mut std::ffi::c_void,
    x: f64,
    y: f64,
    w: f64,
    h: f64,
    znear: f64,
    zfar: f64,
) -> bool { true } }
mod xm2v_render_encoder_set_scissor { pub fn run(
    enc: *mut std::ffi::c_void,
    x: u64,
    y: u64,
    w: u64,
    h: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_cull_mode { pub fn run(
    enc: *mut std::ffi::c_void,
    mode: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_front_facing_winding { pub fn run(
    enc: *mut std::ffi::c_void,
    winding: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_vertex_buffer { pub fn run(
    enc: *mut std::ffi::c_void,
    buf: *mut std::ffi::c_void,
    offset: u64,
    index: u32,
) -> bool { unsafe {
   super::SEEN[0]+=1;
   for (i,x) in [enc as u64, buf as u64,offset,index as u64].iter().enumerate(){super::SEEN[0+1+i]=*x;}
   super::SEEN[12]=super::SEEN[12]*10+1;
   super::FAIL != 1
 } } }
mod xm2v_render_encoder_set_vertex_texture { pub fn run(
    enc: *mut std::ffi::c_void,
    tex: *mut std::ffi::c_void,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_vertex_sampler { pub fn run(
    enc: *mut std::ffi::c_void,
    samp: *mut std::ffi::c_void,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_fragment_buffer { pub fn run(
    enc: *mut std::ffi::c_void,
    buf: *mut std::ffi::c_void,
    offset: u64,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_fragment_texture { pub fn run(
    enc: *mut std::ffi::c_void,
    tex: *mut std::ffi::c_void,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_vertex_sampler_lod { pub fn run(
    enc: *mut std::ffi::c_void,
    samp: *mut std::ffi::c_void,
    lod_min: f32,
    lod_max: f32,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_fragment_sampler { pub fn run(
    enc: *mut std::ffi::c_void,
    samp: *mut std::ffi::c_void,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_set_fragment_sampler_lod { pub fn run(
    enc: *mut std::ffi::c_void,
    samp: *mut std::ffi::c_void,
    lod_min: f32,
    lod_max: f32,
    index: u32,
) -> bool { true } }
mod xm2v_render_encoder_use_buffer { pub fn run(
    enc: *mut std::ffi::c_void,
    buf: *mut std::ffi::c_void,
    usage: u64,
    stages: u64,
) -> bool { true } }
mod xm2v_render_encoder_use_texture { pub fn run(
    enc: *mut std::ffi::c_void,
    tex: *mut std::ffi::c_void,
    usage: u64,
    stages: u64,
) -> bool { true } }
mod xm2v_render_encoder_draw_primitives { pub fn run(
    enc: *mut std::ffi::c_void,
    prim: u64,
    vertex_start: u64,
    vertex_count: u64,
    instance_count: u64,
    base_instance: u64,
) -> bool { unsafe {
   super::SEEN[5]+=1;
   for (i,x) in [enc as u64,prim,vertex_start,vertex_count,instance_count,base_instance].iter().enumerate(){super::SEEN[5+1+i]=*x;}
   super::SEEN[12]=super::SEEN[12]*10+2;
   super::FAIL != 2
 } } }
mod xm2v_render_encoder_draw_indexed_primitives { pub fn run(
    enc: *mut std::ffi::c_void,
    prim: u64,
    index_count: u64,
    index_type: u64,
    index_buf: *mut std::ffi::c_void,
    index_offset: u64,
    instance_count: u64,
    base_vertex: i64,
    base_instance: u64,
) -> bool { true } }
mod xm2v_render_encoder_memory_barrier_scope { pub fn run(
    enc: *mut std::ffi::c_void,
    scope: u64,
    after_stages: u64,
    before_stages: u64,
) -> bool { true } }
mod xm2v_render_encoder_update_fence { pub fn run(
    enc: *mut std::ffi::c_void,
    fence: *mut std::ffi::c_void,
    after_stages: u64,
) -> bool { true } }
mod xm2v_render_encoder_wait_fence { pub fn run(
    enc: *mut std::ffi::c_void,
    fence: *mut std::ffi::c_void,
    before_stages: u64,
) -> bool { true } }
mod xm2v_render_encoder_end { pub fn run(enc: *mut std::ffi::c_void) -> bool { true } }
mod xm2v_render_encoder_draw_indexed_primitives_indirect { pub fn run(
    enc: *mut std::ffi::c_void,
    prim: u64,
    index_type: u64,
    index_buf: *mut std::ffi::c_void,
    index_offset: u64,
    indirect: *mut std::ffi::c_void,
    indirect_offset: u64,
) -> bool { true } }
mod xm2v_render_encoder_draw_primitives_indirect { pub fn run(
    enc: *mut std::ffi::c_void,
    prim: u64,
    indirect: *mut std::ffi::c_void,
    indirect_offset: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_depth_bias { pub fn run(
    enc: *mut std::ffi::c_void,
    depth_bias: f32,
    slope_scale: f32,
    clamp: f32,
) -> bool { true } }
mod xm2v_render_encoder_set_depth_clip_mode { pub fn run(
    enc: *mut std::ffi::c_void,
    mode: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_triangle_fill_mode { pub fn run(
    enc: *mut std::ffi::c_void,
    mode: u64,
) -> bool { true } }
mod xm2v_render_encoder_set_visibility_result_mode { pub fn run(
    enc: *mut std::ffi::c_void,
    mode: u64,
    offset: u64,
) -> bool { true } }
mod host_render;

#[no_mangle]
static mut SEEN: [u64;14] = [0;14];
#[no_mangle]
static mut FAIL: u64=0;
