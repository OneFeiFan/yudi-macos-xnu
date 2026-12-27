// SPDX-License-Identifier: GPL-2.0-or-later
//! Optional B13, Linux host only. The XNU client owns its original copy.
//! Only the existing page-aligned host allocation can borrow a VM batch.
use super::*;
use metal2vulkan_runtime::{DmaBufChunk, DmaBufSource};
use std::fs::File;
use std::os::fd::{AsRawFd, FromRawFd, OwnedFd};
use std::sync::{mpsc, Arc, Mutex, OnceLock, Weak};

const TAKE: libc::c_ulong = 0x5815;
const BEGIN: libc::c_ulong = 0x5816;
const FENCE: libc::c_ulong = 0x5817;
const ABANDON: libc::c_ulong = 0x5818;
const PAGE: usize = 16384;

struct Mapping {
    base: usize,
    len: usize,
    owner: Arc<File>,
    dma: Arc<OwnedFd>,
}
impl Drop for Mapping {
    fn drop(&mut self) {
        // SAFETY: owns the entire mapping. No M2V or host pointer may outlive it.
        unsafe {
            libc::munmap(self.base as *mut _, self.len);
        }
    }
}

static LIVE: Mutex<Weak<Mapping>> = Mutex::new(Weak::new());

fn control(owner: &File, op: libc::c_ulong, arg: u64) -> i32 {
    // Native 64-bit Linux only. Never send physical addresses to this interface.
    unsafe { libc::ioctl(owner.as_raw_fd(), op, arg) }
}

fn allocate(len: usize) -> Option<Arc<Mapping>> {
    let mut live = LIVE.lock().ok()?;
    if live.strong_count() != 0 {
        return None;
    }
    let owner = Arc::new(File::open("/dev/xnufb").ok()?);
    let fd = control(&owner, TAKE, (len / PAGE) as u64);
    if fd < 0 {
        return None;
    }
    // SAFETY: TAKE installs one new CLOEXEC fd. Align within our own PROT_NONE
    // reservation. The 4 KiB host kernel need not choose a 16 KiB boundary.
    let dma = Arc::new(unsafe { OwnedFd::from_raw_fd(fd) });
    let base = unsafe {
        let region = libc::mmap(
            std::ptr::null_mut(),
            len + PAGE,
            libc::PROT_NONE,
            libc::MAP_PRIVATE | libc::MAP_ANONYMOUS,
            -1,
            0,
        );
        if region == libc::MAP_FAILED {
            return None;
        }
        let base = (region as usize + PAGE - 1) & !(PAGE - 1);
        let p = libc::mmap(
            base as *mut _,
            len,
            libc::PROT_READ | libc::PROT_WRITE,
            libc::MAP_SHARED | libc::MAP_FIXED,
            fd,
            0,
        );
        if p == libc::MAP_FAILED {
            libc::munmap(region, len + PAGE);
            return None;
        }
        let prefix = base - region as usize;
        if prefix != 0 {
            libc::munmap(region, prefix);
        }
        libc::munmap((base + len) as *mut _, PAGE - prefix);
        base
    };
    let map = Arc::new(Mapping {
        base,
        len,
        owner,
        dma,
    });
    *live = Arc::downgrade(&map);
    Some(map)
}

pub(super) fn try_aligned(
    dev: &Device,
    len: u64,
    options: u64,
    bytes: *const c_void,
) -> Option<Buffer> {
    if options != 0 || len == 0 || len > 256 * PAGE as u64 || len % PAGE as u64 != 0 {
        return None;
    }
    let map = allocate(len as usize)?;
    let base = map.base;
    let nn = NonNull::new(base as *mut u8)?;
    // Match the existing DMA16 import rules, including rejection of partial
    // dedicated images. Only the original host copy changes allocator.
    let fd = Arc::clone(&map.dma);
    let source: DmaBufSource = Arc::new(move |r| {
        super::yudi_dma16::chunk(
            &fd,
            base,
            len,
            r.start.as_ptr() as usize,
            r.length,
            r.alignment,
            r.shared_files,
        )
        .map(|chunk: DmaBufChunk| vec![chunk])
    });
    // SAFETY: XNU handed over zeroed private pages. No GPU submission has
    // access until buffer creation returns. The deallocator owns the map.
    unsafe {
        if !bytes.is_null() {
            std::ptr::copy_nonoverlapping(bytes.cast::<u8>(), nn.as_ptr(), len as usize);
        }
        let memory = HostMemory::with_dma_buf(nn, source);
        let keep: Deallocator = Box::new(move |_, _| drop(map));
        let buffer = dev
            .new_buffer_with_bytes_no_copy(memory, len, raw_opts(0).ok()?, Some(keep))
            .ok()?;
        if !matches!(
            buffer.host_backing(),
            Some(metal2vulkan_runtime::HostBacking::ImportedAsDmaBuf)
        ) || buffer.contents() != Some(nn)
        {
            return None;
        }
        Some(buffer)
    }
}

struct Receipt {
    owner: Arc<File>,
    ticket: u32,
    cb: CommandBuffer,
    armed: bool,
}

// The sole decoder may have to commit later work to satisfy a semaphore.
// Never wait for scheduling or GPU completion on that thread. A worker holds
// the control file until the kernel has taken its own sync_file reference.
// It deliberately does not hold Mapping, so no new commands join after Drop.
fn submit_receipt(r: Receipt) {
    static SENDER: OnceLock<Option<mpsc::SyncSender<Receipt>>> = OnceLock::new();
    let tx = SENDER.get_or_init(|| {
        let (tx, rx) = mpsc::sync_channel::<Receipt>(32);
        std::thread::Builder::new()
            .name("fki-fence".into())
            .spawn(move || {
                for r in rx {
                    let sync = if r.armed {
                        r.cb.export_completion_sync_file().ok().flatten()
                    } else {
                        None
                    };
                    let fd = if let Some(ref file) = sync {
                        file.as_raw_fd() as u32
                    } else if r.cb.wait_until_completed().is_ok()
                        && r.cb.status() == CommandBufferStatus::Completed
                    {
                        // Vulkan can return -1, the callback can win the race, or
                        // sync FD export can be unsupported. Never infer success
                        // from None, an error, timeout, or worker exit.
                        u32::MAX
                    } else {
                        control(&r.owner, ABANDON, 0);
                        continue;
                    };
                    if control(&r.owner, FENCE, u64::from(r.ticket) << 32 | u64::from(fd)) < 0 {
                        control(&r.owner, ABANDON, 0);
                    }
                }
            })
            .ok()
            .map(|_| tx)
    });
    let owner = Arc::clone(&r.owner);
    if tx.as_ref().is_none_or(|tx| tx.try_send(r).is_err()) {
        control(&owner, ABANDON, 0);
    }
}

pub(super) fn commit(cb: &CommandBuffer) -> Result<(), String> {
    // One B13 renderer per process. Conservatively cover every queue while
    // the backing is live, including indirect bindings and retained textures.
    let map = LIVE.lock().unwrap_or_else(|e| e.into_inner()).upgrade();
    let receipt = map.as_ref().and_then(|m| {
        let n = control(&m.owner, BEGIN, 0);
        if n <= 0 {
            control(&m.owner, ABANDON, 0);
            return None;
        }
        Some(Receipt {
            owner: Arc::clone(&m.owner),
            ticket: n as u32,
            cb: cb.clone(),
            armed: cb.add_completion_sync_file().is_ok(),
        })
    });
    let result = cb.commit();
    if let Some(r) = receipt {
        if result.is_ok() {
            submit_receipt(r);
        } else {
            control(&r.owner, ABANDON, 0);
        }
    }
    result.map_err(|e| format!("commit: {e:?}"))
}
