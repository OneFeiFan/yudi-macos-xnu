// SPDX-License-Identifier: GPL-2.0-or-later
//! IOSurface readback whose Vulkan buffer can also be leased to the XNU display bridge.
use super::*;
use ash::vk::{self, Handle};
use metal2vulkan_runtime::VkBufferMemory;

const WIDTH: usize = 1280;
const HEIGHT: usize = 800;
const ROW: usize = WIDTH * 4;
const LEN: usize = ROW * HEIGHT;
const SLOTS: usize = 3;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Lease {
    surface_id: u32,
    seed: u32,
    handle: u32,
    ticket: u32,
    slot: u32,
    op: u32,
}

type LeaseCall = unsafe extern "C" fn(u64, *const Lease) -> i32;

struct Target {
    device: Device,
    raw: vk::Buffer,
    memory: vk::DeviceMemory,
    map: Option<NonNull<u8>>,
    buffer: Option<Buffer>,
}

impl Drop for Target {
    fn drop(&mut self) {
        self.buffer.take();
        // SAFETY: the pool retains GPU and display leases until their fences complete.
        let raw = unsafe { self.device.raw().device };
        unsafe {
            if self.map.is_some() {
                raw.unmap_memory(self.memory);
            }
            raw.destroy_buffer(self.raw, None);
            raw.free_memory(self.memory, None);
        }
    }
}

impl Target {
    fn new(device: &Device) -> Result<Self, String> {
        // SAFETY: the device stays owned by the target for the handles' entire lifetime.
        let handles = unsafe { device.raw() };
        let raw = handles.device;
        let families = handles.queue_families;
        let mut info = vk::BufferCreateInfo::default()
            .size(LEN as u64)
            .usage(device.vk_buffer_usage().into());
        if families.len() > 1 {
            info = info.sharing_mode(vk::SharingMode::CONCURRENT).queue_family_indices(families);
        }
        let buffer = unsafe { raw.create_buffer(&info, None) }
            .map_err(|e| format!("allocate scanout buffer: {e:?}"))?;
        let mut target = Target {
            device: device.clone(),
            raw: buffer,
            memory: vk::DeviceMemory::null(),
            map: None,
            buffer: None,
        };
        let requirements = unsafe { raw.get_buffer_memory_requirements(buffer) };
        if requirements.size != LEN as u64 {
            return Err("scanout buffer has incompatible byte alignment".into());
        }
        let properties = unsafe {
            handles.instance.get_physical_device_memory_properties(handles.physical_device)
        };
        let wanted = vk::MemoryPropertyFlags::HOST_VISIBLE | vk::MemoryPropertyFlags::HOST_COHERENT;
        let index = (0..properties.memory_type_count)
            .find(|i| requirements.memory_type_bits & (1 << i) != 0
                && properties.memory_types[*i as usize].property_flags.contains(wanted))
            .ok_or("no coherent scanout buffer memory type")?;
        let mut flags = vk::MemoryAllocateFlagsInfo::default()
            .flags(vk::MemoryAllocateFlags::DEVICE_ADDRESS);
        let mut allocation = vk::MemoryAllocateInfo::default()
            .allocation_size(requirements.size)
            .memory_type_index(index);
        if info.usage.contains(vk::BufferUsageFlags::SHADER_DEVICE_ADDRESS) {
            allocation = allocation.push_next(&mut flags);
        }
        target.memory = unsafe { raw.allocate_memory(&allocation, None) }
            .map_err(|e| format!("allocate scanout memory: {e:?}"))?;
        unsafe { raw.bind_buffer_memory(buffer, target.memory, 0) }
            .map_err(|e| format!("bind scanout memory: {e:?}"))?;
        let address = unsafe {
            raw.map_memory(target.memory, 0, requirements.size, vk::MemoryMapFlags::empty())
        }.map_err(|e| format!("map scanout memory: {e:?}"))?;
        target.map = NonNull::new(address.cast());
        let binding = VkBufferMemory::new(target.memory, 0, index, target.map);
        target.buffer = Some(unsafe {
            device.new_buffer_with_vk_buffer(buffer, &info, binding, LEN as u64, ResourceOptions::shared())
        }.map_err(|e| format!("wrap scanout buffer: {e:?}"))?);
        Ok(target)
    }
}

struct Slot {
    target: Target,
    lease: Option<Lease>,
    retired: bool,
}

pub struct ScanoutPool {
    device: Device,
    queue: CommandQueue,
    offer: LeaseCall,
    buffers: [Option<Slot>; SLOTS],
    prepared: Option<usize>,
    ticket: u32,
}

#[no_mangle]
pub extern "C" fn xm2v_scanout_new(texture: *const Texture, offer: LeaseCall) -> *mut ScanoutPool {
    guard(std::ptr::null_mut(), || {
        let device = get(texture)?.device();
        let queue = device.new_command_queue().map_err(|e| format!("scanout queue: {e:?}"))?;
        Ok(boxed(ScanoutPool {
            device, queue, offer, buffers: [None, None, None], prepared: None, ticket: 0,
        }))
    })
}

#[no_mangle]
pub extern "C" fn xm2v_scanout_prepare(pool: *mut ScanoutPool, texture: *const Texture,
                                        destination: *mut u8, row_bytes: usize) -> bool {
    guard(false, || {
        let pool = get_mut(pool)?;
        let texture = get(texture)?;
        pool.prepared = None;
        if destination.is_null() || row_bytes < ROW || texture.width() != WIDTH as u64 ||
            texture.height() != HEIGHT as u64 || texture.depth() != 1 || texture.sample_count() != 1 ||
            !matches!(texture.pixel_format(), PixelFormat::BGRA8Unorm | PixelFormat::BGRA8UnormSRGB)
        {
            return Ok(false);
        }
        for slot in pool.buffers.iter_mut().flatten() {
            if let Some(mut lease) = slot.lease {
                lease.op = 3;
                let status = unsafe { (pool.offer)(slot.target.memory.as_raw(), &lease) };
                if status == 0 {
                    slot.lease = None;
                } else if status != -11 {
                    slot.retired = true;
                }
            }
        }
        let Some(index) = pool.buffers.iter().position(|slot|
            slot.as_ref().is_none_or(|slot| slot.lease.is_none() && !slot.retired)) else {
            return Ok(false);
        };
        if pool.buffers[index].is_none() {
            pool.buffers[index] = Some(Slot {
                target: Target::new(&pool.device)?, lease: None, retired: false,
            });
        }
        let target = &pool.buffers[index].as_ref().unwrap().target;
        let command = pool.queue.command_buffer().map_err(|e| format!("scanout command: {e:?}"))?;
        let mut blit = command.blit_command_encoder().map_err(|e| format!("scanout blit: {e:?}"))?;
        blit.copy_from_texture_to_buffer(texture, 0, 0, Origin::new(0,0,0),
            Size::new(WIDTH as u64, HEIGHT as u64, 1), target.buffer.as_ref().unwrap(),
            0, ROW as u64, 0, BlitOption::None).map_err(|e| format!("scanout copy: {e:?}"))?;
        blit.end_encoding().map_err(|e| format!("finish scanout blit: {e:?}"))?;
        command.commit().map_err(|e| format!("commit scanout blit: {e:?}"))?;
        let _ = command.wait_until_completed();
        if command.status() != CommandBufferStatus::Completed {
            pool.buffers[index].as_mut().unwrap().retired = true;
            return Ok(false);
        }
        let src = target.map.ok_or("no IOSurface readback mapping")?.as_ptr();
        // SAFETY: the caller holds a writable IOSurface at destination with row_bytes per row.
        // Keep general IOSurface readers coherent; XnuDisplay can select the same GPU buffer.
        for y in 0..HEIGHT {
            unsafe { std::ptr::copy_nonoverlapping(src.add(y * ROW), destination.add(y * row_bytes), ROW); }
        }
        pool.prepared = Some(index);
        Ok(true)
    })
}

#[no_mangle]
pub extern "C" fn xm2v_scanout_publish(pool: *mut ScanoutPool, surface_id: u32, seed: u32) -> bool {
    guard(false, || {
        let pool = get_mut(pool)?;
        let Some(index) = pool.prepared.take() else { return Ok(false) };
        pool.ticket = pool.ticket.checked_add(1).ok_or("scanout ticket exhausted")?;
        let slot = pool.buffers[index].as_mut().unwrap();
        let lease = Lease { surface_id, seed, handle: 0, ticket: pool.ticket, slot: index as u32, op: 1 };
        let status = unsafe { (pool.offer)(slot.target.memory.as_raw(), &lease) };
        if status != 0 {
            // Ambiguous transport errors never let a possibly offered slot be written again.
            if !matches!(status, -2 | -11 | -105 | -111) {
                slot.retired = true;
            }
            return Ok(false);
        }
        slot.lease = Some(lease);
        let registered = Lease { op: 4, ..lease };
        for _ in 0..16 {
            let status = unsafe { (pool.offer)(slot.target.memory.as_raw(), &registered) };
            if status != -11 {
                break;
            }
            std::thread::sleep(Duration::from_micros(250));
        }
        Ok(true)
    })
}
