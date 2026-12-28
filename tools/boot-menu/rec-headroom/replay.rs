// SPDX-License-Identifier: GPL-2.0-or-later
// Fixture for the real upstream worker and the actual staged Memory methods.
// No Vulkan or mapped pages. Barriers put a request in flight without sleeping.
#![allow(dead_code)]
use std::sync::{Arc, Barrier, atomic::{AtomicBool, AtomicUsize, Ordering}};
use std::time::Duration;
use ready::Waits;

mod ready;
mod device {
    pub fn lock<T>(m: &std::sync::Mutex<T>) -> std::sync::MutexGuard<'_, T> {
        m.lock().unwrap()
    }
    pub mod functions {
        pub struct Functions;
        impl Functions {
            pub fn get(&self) -> &Self { self }
            pub fn handle(&self) {}
        }
    }
    pub mod queue_quiet {
        pub struct QueueQuiet;
        pub struct Waited;
        impl QueueQuiet {
            pub fn wait_after_burst(&self, _: std::time::Duration, _: impl Fn()->bool) -> Waited {
                Waited
            }
        }
    }
}
mod exit_guard {
    pub struct Busy;
    pub fn enter() -> Option<Busy> { Some(Busy) }
    pub fn spawn(b: std::thread::Builder, f: impl FnOnce() + Send + 'static)
        -> std::io::Result<std::thread::JoinHandle<()>> { b.spawn(f) }
}
mod allocations {
    pub struct Ahead;
    impl Ahead { pub fn begin() -> Self { Self } }
    pub fn room_ahead(_: ()) -> bool { true }
}
mod churn_counts { pub fn this_thread_makings() -> [u64; 6] { [0; 6] } }
mod work_counts { pub struct Counters; }

type Holds = u8;
const POOL: (Holds, u32) = (1, 2);
const SIZE: u64 = 16 << 20;
#[derive(Clone, Copy)]
struct Mapping;
impl Mapping { fn as_ptr(self) -> *const u8 { unreachable!() } }
struct Block { size: u64, mapped: Option<Mapping> }
#[derive(Clone, Default)]
struct BlockMaker {
    calls: Arc<AtomicUsize>,
    fail: Arc<AtomicBool>,
    pause: Option<Arc<Barrier>>,
}
impl BlockMaker {
    fn make(&self, _: &device::functions::Functions, _: (Holds, u32), size: u64,
            _: Option<&work_counts::Counters>) -> Result<Block, ()> {
        let call = self.calls.fetch_add(1, Ordering::SeqCst);
        if let (0, Some(gate)) = (call, &self.pause) {
            gate.wait();
            gate.wait();
        }
        if self.fail.load(Ordering::SeqCst) { return Err(()); }
        Ok(Block { size, mapped: None })
    }
}
#[derive(Default)]
struct Memory {
    maker: BlockMaker,
    readying: Vec<ready::Readying>,
    host_copy_pool: Option<Option<(Holds, u32)>>,
}
impl Memory {
    fn small(&self, _: u32) -> bool { false }
    fn pool(&self, _: Holds, _: u32) -> &Self { self }
    fn room(&self) -> u64 { 0 }
    fn making(&self, _: (Holds, u32)) -> Option<ready::MadeWith> {
        Some(ready::MadeWith {
            maker: self.maker.clone(),
            functions: Arc::new(device::functions::Functions),
            quiet: Arc::new(device::queue_quiet::QueueQuiet),
            addressed: None,
        })
    }
    fn readying_started(&self) {}
    fn calls(&self) -> usize { self.maker.calls.load(Ordering::SeqCst) }
    fn await_idle(&self) {
        let until = std::time::Instant::now() + Duration::from_secs(3);
        while self.readying.iter().any(|r| !r.finished()) {
            assert!(std::time::Instant::now() < until);
            std::thread::yield_now();
        }
    }
    fn close(&mut self) {
        for r in self.readying.drain(..) {
            assert!(!r.waited());
            r.stop();
        }
    }
    // REAL_METHODS
}

fn main() {
    let deferred = std::env::args().nth(1).unwrap() == "deferred";
    let mut empty = Memory::default();
    empty.keep_ahead(POOL, SIZE);
    empty.await_idle();
    assert_eq!(empty.calls(), usize::from(!deferred));
    assert_eq!(empty.readying.len(), empty.calls());
    let speculative = empty.calls();
    // Also exercise enqueue behind a worker which already exists.
    if !deferred { assert!(empty.readying[0].take_block(SIZE).is_some()); }
    let demand = empty.wait_for(POOL, SIZE, Waits::Placement).unwrap();
    assert!(demand.wait());
    assert_eq!(empty.readying[0].take_block(SIZE).unwrap().block.size, SIZE);
    empty.await_idle();
    empty.keep_ahead(POOL, SIZE);
    empty.await_idle();
    assert_eq!(empty.calls(), 1 + 2 * speculative);
    empty.close();

    // A live placement is waiting, then another placement joins it. Both
    // remain eligible even while a no-waiter request is attempted.
    let mut m = Memory::default();
    let gate = Arc::new(Barrier::new(2));
    m.maker.pause = Some(gate.clone());
    let first = m.wait_for(POOL, SIZE, Waits::Placement).unwrap();
    gate.wait();
    m.keep_ahead(POOL, SIZE);
    let other = m.wait_for(POOL, SIZE, Waits::Placement).unwrap();
    assert_eq!(m.calls(), 1);
    gate.wait();
    assert!(first.wait() && other.wait());
    assert!(m.readying[0].take_block(SIZE).is_some());
    // The second owner finds the first block taken. The normal retry
    // must serve it; the allocation is not discarded as speculative.
    assert!(m.wait_for(POOL, SIZE, Waits::Placement).unwrap().wait());
    assert!(m.readying[0].take_block(SIZE).is_some());
    assert!(m.wait_for(POOL, SIZE, Waits::Room).unwrap().wait());
    assert!(m.readying[0].take_block(SIZE).is_some());
    m.await_idle();
    m.maker.fail.store(true, Ordering::SeqCst);
    assert!(!m.wait_for(POOL, SIZE, Waits::Placement).unwrap().wait());
    m.maker.fail.store(false, Ordering::SeqCst);
    assert!(m.wait_for(POOL, SIZE, Waits::Placement).unwrap().wait());
    assert!(m.readying[0].take_block(SIZE).is_some());
    m.await_idle();
    assert_eq!(m.calls(), 5);
    m.close();
    println!("deferred={deferred} speculative_calls={} logical_mib={} demand=ok shared_wait=ok retry=ok room=ok fail_reopen=ok",
             2 * speculative, 32 * speculative);
}
