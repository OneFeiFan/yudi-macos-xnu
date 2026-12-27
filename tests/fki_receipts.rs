// SPDX-License-Identifier: GPL-2.0-or-later
// The test runner appends the renderer's complete receipt/commit implementation.
// Stand-ins for M2V, the ioctl transport and the backing's final destructor.
use std::fs::File;
use std::os::fd::{AsRawFd, OwnedFd};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{mpsc, Arc, Mutex, OnceLock, Weak};
use std::time::Duration;

const BEGIN: u64 = 0x5816;
const FENCE: u64 = 0x5817;
const ABANDON: u64 = 0x5818;
struct Mapping {
    owner: Arc<File>,
}
static LIVE: Mutex<Weak<Mapping>> = Mutex::new(Weak::new());
static ORDER: AtomicUsize = AtomicUsize::new(0);
static EVENT: OnceLock<mpsc::Sender<(u64, u64)>> = OnceLock::new();

fn control(_: &File, op: u64, arg: u64) -> i32 {
    if op == BEGIN {
        assert_eq!(ORDER.swap(1, Ordering::SeqCst), 0);
        return 19;
    }
    if op == FENCE {
        assert_eq!(arg >> 32, 19);
        if arg as u32 != u32::MAX {
            assert!(std::fs::metadata(format!("/proc/self/fd/{}", arg as u32)).is_ok());
        }
    }
    EVENT.get().unwrap().send((op, arg)).unwrap();
    0
}

#[derive(Clone, Copy, PartialEq)]
enum CommandBufferStatus {
    Completed,
    Error,
}
#[derive(Clone)]
pub(super) struct CommandBuffer(u32);
impl CommandBuffer {
    fn add_completion_sync_file(&self) -> Result<(), ()> {
        assert_eq!(ORDER.swap(2, Ordering::SeqCst), 1);
        if self.0 == 2 {
            Err(())
        } else {
            Ok(())
        }
    }
    fn commit(&self) -> Result<(), ()> {
        let expected = if self.0 == 6 { 0 } else { 2 };
        assert_eq!(ORDER.swap(0, Ordering::SeqCst), expected);
        if self.0 == 4 {
            Err(())
        } else {
            Ok(())
        }
    }
    fn export_completion_sync_file(&self) -> Result<Option<OwnedFd>, ()> {
        assert_eq!(std::thread::current().name(), Some("fki-fence"));
        assert_ne!(self.0, 2);
        if self.0 == 0 {
            Ok(Some(File::open("/dev/null").unwrap().into()))
        } else if self.0 == 5 {
            Err(())
        } else {
            Ok(None)
        }
    }
    fn wait_until_completed(&self) -> Result<(), ()> {
        assert_ne!(self.0, 0);
        if self.0 == 5 {
            Err(())
        } else {
            Ok(())
        }
    }
    fn status(&self) -> CommandBufferStatus {
        if self.0 == 3 {
            CommandBufferStatus::Error
        } else {
            CommandBufferStatus::Completed
        }
    }
}

#[test]
fn submit_order_and_receipts() {
    let (tx, rx) = mpsc::channel();
    EVENT.set(tx).unwrap();
    let allocation = Arc::new(Mapping {
        owner: Arc::new(File::open("/dev/null").unwrap()),
    });
    *LIVE.lock().unwrap() = Arc::downgrade(&allocation);
    for case in 0..6 {
        assert_eq!(commit(&CommandBuffer(case)).is_ok(), case != 4);
        let (op, arg) = rx.recv_timeout(Duration::from_secs(3)).unwrap();
        assert_eq!(op, if case < 3 { FENCE } else { ABANDON });
        if case < 3 {
            assert_eq!(arg as u32 == u32::MAX, case != 0);
        }
    }
    drop(allocation);
    assert!(commit(&CommandBuffer(6)).is_ok());
    assert!(rx.try_recv().is_err());
}
