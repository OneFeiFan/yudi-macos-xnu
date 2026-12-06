//! Optional same-thread receipt from the exact already-loaded direct Vulkan ICD.

use std::num::NonZeroU64;

#[derive(Clone, Copy)]
pub(super) struct LocalSubmitLoss(NonZeroU64);

impl LocalSubmitLoss {
    pub(super) fn changed(before: Option<u64>, after: Option<u64>) -> Option<Self> {
        let serial = NonZeroU64::new(after?)?;
        (serial.get() != before?).then_some(Self(serial))
    }

    pub(super) fn serial(self) -> u64 {
        self.0.get()
    }
}

type ReadSerial = unsafe extern "C" fn() -> u64;

pub(super) struct Reader(ReadSerial);

impl Reader {
    pub(super) fn from_direct_driver(pfn: Option<usize>) -> Option<Self> {
        #[cfg(target_os = "macos")]
        {
            let pfn = pfn? as *const libc::c_void;
            // SAFETY: the direct ICD entry point is already loaded and stays loaded for every
            // use of the device. RTLD_NOLOAD prevents loading a new image from the filesystem.
            unsafe {
                let mut driver: libc::Dl_info = std::mem::zeroed();
                if libc::dladdr(pfn, &mut driver) == 0 || driver.dli_fname.is_null() {
                    return None;
                }
                let handle = libc::dlopen(
                    driver.dli_fname,
                    libc::RTLD_NOW | libc::RTLD_NOLOAD | libc::RTLD_LOCAL | libc::RTLD_FIRST,
                );
                if handle.is_null() {
                    return None;
                }
                let symbol = libc::dlsym(handle, c"yudi_darwin_local_submit_loss_serial".as_ptr());
                let mut owner: libc::Dl_info = std::mem::zeroed();
                let exact = !symbol.is_null()
                    && libc::dladdr(symbol.cast_const(), &mut owner) != 0
                    && owner.dli_fbase == driver.dli_fbase;
                libc::dlclose(handle);
                // The direct caller's retained ICD handle keeps this private C entry alive.
                exact.then(|| Self(std::mem::transmute::<*mut libc::c_void, ReadSerial>(symbol)))
            }
        }
        #[cfg(not(target_os = "macos"))]
        {
            let _ = pfn;
            None
        }
    }

    pub(super) fn serial(&self) -> u64 {
        // SAFETY: from_direct_driver checked the private C entry in the retained ICD.
        unsafe { (self.0)() }
    }
}

#[cfg(test)]
thread_local! {
    static TEST_SERIAL: std::cell::Cell<u64> = const { std::cell::Cell::new(0) };
}

#[cfg(test)]
pub(super) fn test_serial() -> u64 {
    TEST_SERIAL.get()
}

#[cfg(test)]
pub(super) fn advance_test_serial() {
    TEST_SERIAL.set(TEST_SERIAL.get() + 1);
}

#[cfg(test)]
mod tests {
    use super::{LocalSubmitLoss, Reader};

    #[test]
    fn only_a_new_nonzero_same_call_serial_is_a_receipt() {
        assert!(LocalSubmitLoss::changed(None, Some(1)).is_none());
        assert!(LocalSubmitLoss::changed(Some(1), None).is_none());
        assert!(LocalSubmitLoss::changed(Some(1), Some(0)).is_none());
        assert!(LocalSubmitLoss::changed(Some(1), Some(1)).is_none());
        assert_eq!(LocalSubmitLoss::changed(Some(1), Some(2)).unwrap().serial(), 2);
        assert!(Reader::from_direct_driver(None).is_none());
    }
}
