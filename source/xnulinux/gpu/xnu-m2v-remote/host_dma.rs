// SPDX-License-Identifier: GPL-2.0-or-later
// Included only in the Linux host build. No change to the plugin's C ABI.
mod yudi_dma16 {
    use super::*;
    use metal2vulkan_runtime::{DmaBufChunk, DmaBufSource};
    use std::io::{self, ErrorKind};
    use std::os::fd::{BorrowedFd, OwnedFd};

    fn chunk(file: &Arc<OwnedFd>, base: usize, capacity: u64, start: usize, length: u64,
             alignment: u64, shared: bool) -> io::Result<DmaBufChunk> {
        let invalid = || io::Error::from(ErrorKind::InvalidInput);
        let offset = start.checked_sub(base).ok_or_else(invalid)? as u64;
        if !alignment.is_power_of_two() || offset % alignment != 0 || length == 0 ||
            (length | offset) & 4095 != 0 || offset > capacity || length > capacity - offset {
            return Err(invalid());
        }
        // A dedicated image must own its Arc and cover a complete file at
        // offset zero. A subimage must fall back to the runtime's shadow.
        let file = if shared {
            Arc::clone(file)
        } else if offset == 0 && length == capacity {
            Arc::new(file.try_clone()?)
        } else {
            return Err(io::Error::from(ErrorKind::Unsupported));
        };
        Ok(DmaBufChunk { file, offset, length })
    }

    // The host map table alone calls this with a live DMA16 fd, a shared
    // mapping at offset zero and the original logical length. The caller
    // keeps them alive through the last M2V reference.
    #[no_mangle]
    pub unsafe extern "C" fn yudi_host_buffer_dma16(
        dev: *mut Device, ptr: *mut c_void, length: u64, fd: i32, capacity: u64,
        release: Xm2vDeallocatorFn, ctx: *mut c_void,
    ) -> *mut Buffer {
        guard(std::ptr::null_mut(), || {
            let device = get(dev)?;
            let nn = NonNull::new(ptr.cast::<u8>()).ok_or("missing DMA16 address")?;
            let base = ptr as usize;
            if fd < 0 || base & 4095 != 0 || length == 0 || capacity > 64 << 20 ||
                length > capacity || capacity & 16383 != 0 || capacity - length >= 16384 {
                return Err("bad DMA16 mapping".into());
            }
            // Vulkan consumes the descriptor it imports. Keep the XNU slot's
            // original descriptor independent of the runtime's duplicates.
            let file = Arc::new(unsafe { BorrowedFd::borrow_raw(fd) }
                .try_clone_to_owned().map_err(|e| e.to_string())?);
            let source: DmaBufSource = Arc::new(move |r| {
                chunk(&file, base, capacity, r.start.as_ptr() as usize, r.length,
                      r.alignment, r.shared_files).map(|part| vec![part])
            });
            let host = unsafe { HostMemory::with_dma_buf(nn, source) };
            let context = ctx as usize;
            let drop_pages: Deallocator = Box::new(move |p, n| {
                release(p.as_ptr().cast::<c_void>(), n, context as *mut c_void);
            });
            let buffer = unsafe {
                device.new_buffer_with_bytes_no_copy(host, length, raw_opts(0)?, Some(drop_pages))
            }.map_err(|e| format!("DMA16 import: {e:?}"))?;
            Ok(boxed(buffer))
        })
    }

    /// # Safety
    /// The host owns a live Device and keeps the ring mapped through a
    /// matching null-slot detach before releasing that device.
    #[no_mangle]
    pub unsafe extern "C" fn yudi_host_recovery_mirror(
        dev: *const Device, slot: *mut std::sync::atomic::AtomicU64,
    ) -> bool {
        guard(false, || Ok(unsafe { get(dev)?.set_recovery_mirror(slot) }))
    }

    #[test]
    fn dma16_chunks() {
        use std::os::fd::AsRawFd;
        let fd = Arc::new(OwnedFd::from(std::fs::File::open("/dev/null").unwrap()));
        let get = |p, n, a, shared| chunk(&fd, 65536, 16384, p, n, a, shared);
        let part = get(69632, 4096, 4096, true).unwrap();
        assert_eq!((part.offset, part.length), (4096, 4096));
        assert!(Arc::ptr_eq(&part.file, &fd));
        let full = get(65536, 16384, 4096, false).unwrap();
        assert_ne!(full.file.as_raw_fd(), fd.as_raw_fd());
        assert_eq!(Arc::strong_count(&full.file), 1);
        assert!(get(69632, 4096, 4096, false).is_err());
        assert!(get(65536, 4096, 4096, false).is_err());
        assert!(get(65536, 0, 4096, true).is_err());
        assert!(get(61440, 4096, 4096, true).is_err());
        assert!(get(69632, 4096, 8192, true).is_err());
        assert!(get(69632, 16384, 4096, true).is_err());
        assert!(get(65536, u64::MAX - 4095, 4096, true).is_err());
    }
}
