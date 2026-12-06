// SPDX-License-Identifier: GPL-2.0-or-later
use std::ffi::{c_char, CString};
use std::sync::OnceLock;

// The bridge and its sink are loaded together, and outlive every Device.
static SINK: OnceLock<extern "C" fn(*const c_char)> = OnceLock::new();

pub fn set_sink(sink: extern "C" fn(*const c_char)) {
    let _ = SINK.set(sink);
}

pub fn emit(make_message: impl FnOnce() -> String) {
    if let Some(sink) = SINK.get() {
        if let Ok(message) = CString::new(make_message()) {
            sink(message.as_ptr());
        }
    }
}
