// SPDX-License-Identifier: GPL-2.0-or-later
// These names match the paired xnu_m2v.h ABI. Each incoming library is
// decoded once. Function keeps its parent alive across client ID recycling.
use super::*;
use metal2vulkan::library::{Function, FunctionStage};
use std::ffi::{c_char, CStr};
use std::ptr::{copy_nonoverlapping, null_mut};

fn object<T>(new: impl FnOnce() -> Option<T> + std::panic::UnwindSafe) -> *mut T {
    std::panic::catch_unwind(new)
        .ok()
        .flatten()
        .map_or(null_mut(), |value| Box::into_raw(Box::new(value)))
}

#[no_mangle]
unsafe extern "C" fn xm2v_library_new_with_data(
    device: *mut c_void,
    bytes: *const u8,
    len: usize,
) -> *mut Library {
    if device.is_null() || bytes.is_null() || !(4..=(16 << 20)).contains(&len) {
        return null_mut();
    }
    object(|| Library::parse(slice::from_raw_parts(bytes, len)).ok())
}

#[no_mangle]
unsafe extern "C" fn xm2v_library_release(lib: *mut Library) {
    if !lib.is_null() {
        drop(Box::from_raw(lib));
    }
}

#[no_mangle]
unsafe extern "C" fn xm2v_library_function_count(lib: *const Library) -> usize {
    lib.as_ref().map_or(0, |v| v.len() as usize)
}

#[no_mangle]
unsafe extern "C" fn xm2v_library_function_name_at(
    lib: *const Library,
    index: usize,
    dst: *mut u8,
    size: usize,
) -> usize {
    let Some(library) = lib.as_ref() else {
        return 0;
    };
    let Some(info) = library.functions().nth(index) else {
        return 0;
    };
    let name = info.name.as_bytes();
    if !dst.is_null() && size > 0 {
        let n = name.len().min(size - 1);
        copy_nonoverlapping(name.as_ptr(), dst, n);
        *dst.add(n) = 0;
    }
    name.len()
}

#[no_mangle]
unsafe extern "C" fn xm2v_library_new_function(
    lib: *const Library,
    name: *const c_char,
) -> *mut Function {
    object(|| {
        if name.is_null() {
            return None;
        }
        let entry = CStr::from_ptr(name).to_str().ok()?;
        if entry.len() > 1024 {
            return None;
        }
        let function = lib.as_ref()?.function(entry).ok()?;
        match function.info().stage {
            FunctionStage::Vertex | FunctionStage::Fragment => Some(function),
            _ => None,
        }
    })
}

#[no_mangle]
unsafe extern "C" fn xm2v_function_release(f: *mut Function) {
    if !f.is_null() {
        drop(Box::from_raw(f));
    }
}

#[no_mangle]
unsafe extern "C" fn xm2v_function_type(f: *const Function) -> u32 {
    match f.as_ref().map(|v| v.info().stage) {
        Some(FunctionStage::Vertex) => 1,
        Some(FunctionStage::Fragment) => 2,
        _ => 0,
    }
}

#[no_mangle]
unsafe extern "C" fn yudi_air_link(
    v: *const Function,
    f: *const Function,
    ctx: *mut c_void,
    cb: Option<Consume>,
) -> bool {
    let (Some(v), Some(f), Some(cb)) = (v.as_ref(), f.as_ref(), cb) else {
        return false;
    };
    guarded(|| {
        compile(
            FunctionDescriptor::new(v.clone()),
            FunctionDescriptor::new(f.clone()),
            ctx,
            cb,
            true,
        )
    })
}
