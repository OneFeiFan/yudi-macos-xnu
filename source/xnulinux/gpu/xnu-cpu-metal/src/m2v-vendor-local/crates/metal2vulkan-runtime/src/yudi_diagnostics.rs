// SPDX-License-Identifier: GPL-2.0-or-later
use std::ffi::{c_char, CString};
use std::sync::atomic::{AtomicUsize, Ordering};

// The bridge and its sink are loaded together, and outlive every Device.
static SINK: AtomicUsize = AtomicUsize::new(0);

pub fn set_sink(sink: extern "C" fn(*const c_char)) {
    SINK.store(sink as usize, Ordering::Release);
}

pub fn emit(make_message: impl FnOnce() -> String) {
    let raw = SINK.load(Ordering::Acquire);
    if raw != 0 {
        let sink = unsafe {
            std::mem::transmute::<usize, extern "C" fn(*const c_char)>(raw)
        };
        if let Ok(message) = CString::new(make_message()) {
            sink(message.as_ptr());
        }
    }
}
