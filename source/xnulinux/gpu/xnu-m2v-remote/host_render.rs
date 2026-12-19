// SPDX-License-Identifier: GPL-2.0-or-later
//! Linux renderer only. Consume the already published, contiguous part of
//! lane 0. A run stops before a control, a reply-bearing command, a short
//! record, a wrap or a change to the object table. Never wait for more data.
use std::ffi::c_void;
use std::mem::size_of;
use std::ptr;
use std::sync::atomic::{AtomicU32, AtomicU64, Ordering};

#[repr(C)]
#[derive(Clone, Copy)]
struct Header {
    op: u32,
    pad: u32,
    len: u64,
    req: u64,
}

// C owns this private snapshot. On lookahead, hand the existing header
// back to the C decoder, never redispatch by rereading a shared header.
#[repr(C)]
pub struct Run {
    header: Header,
    bytes: u64,
    calls: u64,
    ended: u64,
    error: i32,
    // Bit 0 reports a full pending legacy header. With the negotiated
    // render8 schema the upper bits count compact records in this run.
    progress: u32,
}

const HEADER: usize = size_of::<Header>();
const _: () = assert!(HEADER == 24 && size_of::<Run>() == 56);

// A raw payload can leave the next header or argument unaligned. A packed
// volatile read takes a private value without making a Rust slice over
// memory whose ownership returns to the guest during the call.
#[repr(C, packed)]
struct Wire<T>(T);

struct Input {
    id: u64,
    last_id: u64,
    last_encoder: *mut c_void,
    data: *const u8,
    objects: *const *mut c_void,
    kinds: *const u8,
    count: usize,
    consumer: *const AtomicU64,
    next: u64,
    published: u64,
    ended: u64,
}

impl Input {
    unsafe fn word(&self, i: usize) -> u64 {
        ptr::read_volatile(self.data.add(i * 8).cast::<Wire<u64>>()).0
    }

    unsafe fn object(&self, id: u64, kind: u8, nullable: bool) -> Option<*mut c_void> {
        if id == 0 {
            return nullable.then_some(ptr::null_mut());
        }
        if id >= self.count as u64 || *self.kinds.add(id as usize) != kind {
            return None;
        }
        let object = *self.objects.add(id as usize);
        (!object.is_null()).then_some(object)
    }

    // The single decoder cannot mutate its object table inside a run.
    // End consumes the encoder and terminates the run before ID reuse.
    unsafe fn encoder(&mut self, kind: u8) -> Option<*mut c_void> {
        if self.id == self.last_id && self.id != 0 {
            return Some(self.last_encoder);
        }
        let encoder = self.object(self.id, kind, false)?;
        self.last_id = self.id;
        self.last_encoder = encoder;
        Some(encoder)
    }

    // Ordinary render calls consume only this acquired prefix, never a
    // streamed tail or a reply. Return space in chunks (1/64 of lane 0),
    // before ending the encoder, and before control returns to C.
    #[inline]
    unsafe fn release(&mut self) {
        if self.ended != 0 || self.next.wrapping_sub(self.published) >= 4096 {
            self.publish(self.next);
        }
    }

    #[inline]
    unsafe fn publish(&mut self, end: u64) {
        (*self.consumer).store(end, Ordering::Release);
        self.published = end;
    }
}

include!("gen_render.rs");

// SAFETY: server.c supplies a private Run with the first header, and the
// acquired prefix [wire, wire + available) including that header. Only
// this renderer modifies the object table. An end consumes its encoder,
// so return immediately for the owner to retire that ID, even on failure.
#[no_mangle]
pub unsafe extern "C" fn yudi_host_render_v1(
    schema: u64,
    run: *mut Run,
    wire: *const u8,
    available: usize,
    pos: u64,
    consumer: *const AtomicU64,
    stopped: *const AtomicU32,
    objects: *const *mut c_void,
    kinds: *const u8,
    count: usize,
) {
    const RENDER8: u32 = 1 << 31;
    let negotiated = schema == yudi_host_render8_schema;
    if schema != SCHEMA && !negotiated {
        return;
    }
    let run = &mut *run;
    let mut input = Input {
        id: 0,
        last_id: 0,
        last_encoder: ptr::null_mut(),
        data: wire,
        objects,
        kinds,
        count,
        consumer,
        next: pos,
        published: pos,
        ended: 0,
    };
    while available - run.bytes as usize >= 8 {
        let offset = run.bytes as usize;
        let left = available - offset;
        let record = wire.add(offset);
        if offset != 0 {
            // Leave a short tail untouched for C. It may be either an
            // entire compact command or a split legacy header.
            if left < HEADER || (*stopped).load(Ordering::Acquire) != 0 {
                break;
            }
            let prefix = ptr::read_volatile(record.cast::<Wire<[u32; 2]>>()).0;
            run.header.op = prefix[0];
            run.header.pad = prefix[1];
            if !negotiated || prefix[0] & RENDER8 == 0 {
                run.header.len = ptr::read_volatile(record.add(8).cast::<Wire<u64>>()).0;
                run.header.req = ptr::read_volatile(record.add(16).cast::<Wire<u64>>()).0;
            }
            run.progress |= 1;
        }
        let h = run.header;
        let compact = negotiated && h.op & RENDER8 != 0;
        let (op, len, consumed) = if compact {
            // The op and encoder replace the old encoder word. Subsequent
            // arguments stay at the same offsets relative to that word.
            let op = h.op & !RENDER8;
            let Some(len) = (if op == VERTEX_DRAW { Some(40) } else { render_bytes(op) }) else { break };
            if len > left {
                break;
            }
            input.data = record;
            input.id = h.pad as u64;
            (op, len as u64, len)
        } else {
            if left < HEADER || h.req != 0 || h.len < 8 || h.len > (left - HEADER) as u64
                || render_bytes(h.op) != Some(h.len as usize)
            {
                break;
            }
            input.data = record.add(HEADER);
            input.id = input.word(0);
            (h.op, h.len, HEADER + h.len as usize)
        };
        let bytes = run.bytes + consumed as u64;
        input.next = pos.wrapping_add(bytes);
        let (error, op) = if compact && op == VERTEX_DRAW {
            vertex_draw(&mut input)
        } else {
            let Some(error) = execute(&mut input, op, len) else { break };
            (error, op)
        };
        if error > 0 {
            input.release();
        }
        run.progress = (run.progress & !1) + if compact { 2 } else { 0 };
        run.calls += 1;
        run.bytes = bytes;
        run.error = error;
        run.ended = input.ended;
        if error != 0 || run.ended != 0 {
            run.header.op = op;
            break;
        }
    }
    // A header held for C or a short body is not part of run.bytes.
    let consumed = pos.wrapping_add(run.bytes);
    if input.published != consumed {
        input.publish(consumed);
    }
}
