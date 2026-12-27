// SPDX-License-Identifier: GPL-2.0-or-later
//! Linked into the existing worker. No runtime, loader, file IO or device here.
use metal2vulkan::{
    device::{Device, DeviceDescription, DevicePolicy},
    library::Library,
    metal::PixelFormat,
    pipeline::{
        ColorAttachmentDescriptor, FunctionDescriptor, RenderPipelineDescriptor, StageSource,
    },
    Budget,
};
use std::{
    ffi::{c_void, CString},
    slice, str,
};

type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
const PROFILE: &str = include_str!("vk12-floor.json");

#[repr(C)]
pub struct Source {
    bytes: *const u8,
    len: usize,
    name: *const u8,
    name_len: usize,
}

impl Source {
    unsafe fn function(&self) -> Result<FunctionDescriptor> {
        if self.bytes.is_null()
            || !(4..=16 * 1024 * 1024).contains(&self.len)
            || self.name.is_null()
            || !(1..=1024).contains(&self.name_len)
        {
            return Err("invalid library or entry size".into());
        }
        let input = slice::from_raw_parts(self.bytes, self.len);
        let name = str::from_utf8(slice::from_raw_parts(self.name, self.name_len))?;
        let library = Library::parse(input)?;
        Ok(FunctionDescriptor::new(library.function(name)?))
    }
}

#[repr(C)]
pub struct Module {
    words: *const u32,
    count: usize,
    entry: *const std::ffi::c_char,
    combined: u32,
    texture_slot: u32,
    sampler_slot: u32,
}
type Consume = unsafe extern "C" fn(*mut c_void, *const Module, *const Module) -> bool;

unsafe fn compile(
    v: FunctionDescriptor,
    f: FunctionDescriptor,
    ctx: *mut c_void,
    use_pair: Consume,
    allow_sample: bool,
) -> Result<bool> {
    let description = DeviceDescription::from_khronos_json(PROFILE, None)?;
    let dev = Device::new(description, DevicePolicy::default())?;
    let mut desc = RenderPipelineDescriptor::new(StageSource::Function(v));
    desc.fragment = Some(StageSource::Function(f));
    desc.color_attachments[0] = Some(ColorAttachmentDescriptor::new(PixelFormat::BGRA8Unorm));
    let p = dev.compile_render_pipeline(&desc, &Budget::standard())?;
    // The old standalone path accepts no descriptors. A B13 pipeline can
    // bind one normalized runtime texture/sampler pair in the fragment stage.
    if p.stages.len() != 2
        || p.stages[0].stage != metal2vulkan::vk::ShaderStage::VERTEX
        || p.stages[1].stage != metal2vulkan::vk::ShaderStage::FRAGMENT
        || !p.layout.push_constants.is_empty()
        || !p.vertex_input.bindings.is_empty()
        || !p.vertex_input.attributes.is_empty()
        || !p.vertex_input.pulled.is_empty()
    {
        return Err("unsupported direct pipeline layout or dependencies".into());
    }
    let mut sample = None;
    for set in &p.layout.sets {
        for b in &set.bindings {
            use metal2vulkan::pipeline::{
                BindingSource, SampledType, SamplerRef, SlotInterface, Stage,
            };
            use metal2vulkan::vk::{DescriptorType, ShaderStageFlags};
            let BindingSource::CombinedTextureSampler { texture, sampler } = b.source else {
                return Err(format!("unsupported descriptor class: {:?}", b.source).into());
            };
            let SamplerRef::Slot(slot) = sampler.sampler else {
                return Err("immutable sampler unsupported".into());
            };
            let Some(SlotInterface::Texture(t)) = p.interface.slots.get(&texture) else {
                return Err("missing texture slot metadata".into());
            };
            if t.texture_type != metal2vulkan::metal::TextureType::Type2D
                || t.sampled_type != SampledType::Float
                || t.depth_compare
                || !t.access.sample
                || t.access.write
                || !allow_sample
                || sample.is_some()
                || set.set != 0
                || b.binding != 0
                || b.ty != DescriptorType::COMBINED_IMAGE_SAMPLER
                || b.count != 1
                || b.stages != ShaderStageFlags::FRAGMENT
                || texture.stage != Stage::Fragment
                || b.immutable_sampler.is_some()
                || !b.immutable_samplers.is_empty()
                || sampler.unnormalized
                || sampler.compare
                || sampler.integer
                || texture.index >= 32
                || slot >= 16
            {
                return Err("unsupported fragment sampling layout".into());
            }
            sample = Some((texture.index, slot));
        }
    }
    // Lowering always records a runtime sampler's reduction mode. This ABI
    // represents only weighted filtering, normalized coordinates, no cubic
    // filtering and one anisotropy tap. These are the compiler's ordinary
    // sampler defaults. Never accept a fact for another slot or mechanism.
    use metal2vulkan::pipeline::{Mechanism, RuntimeFact, SlotClass, Stage};
    #[cfg(debug_assertions)]
    if let Some((t, s)) = sample {
        eprintln!(
            "Turnip AIR fragment texture={t} sampler={s} facts={:?}",
            &p.dependencies[..p.dependencies.len().min(10)]
        );
    }
    for dep in &p.dependencies {
        let known = match (dep.fact, dep.mechanism) {
            // Draw-time validation requires linear BGRA8. Its sampled type
            // is float, matching TextureSlot above. Neither a numeric class
            // reinterpretation nor shader-side sRGB decoding is needed.
            (RuntimeFact::SrgbTexture { slot }, Mechanism::Variant)
            | (RuntimeFact::CrossClassReads { slot }, Mechanism::Variant) => {
                slot.stage == Stage::Fragment
                    && slot.class == SlotClass::Texture
                    && Some(slot.index) == sample.map(|x| x.0)
            }
            (RuntimeFact::SamplerReduction { slot }, Mechanism::PlanTimeCheck)
            | (RuntimeFact::SamplerCoordinates { slot }, Mechanism::Specialization)
            | (RuntimeFact::CubicSampler { slot }, Mechanism::Variant)
            | (RuntimeFact::AnisotropicSampler { slot }, Mechanism::Variant) => {
                slot.stage == Stage::Fragment
                    && slot.class == SlotClass::Sampler
                    && Some(slot.index) == sample.map(|x| x.1)
            }
            _ => false,
        };
        if !known {
            return Err(format!("unsupported direct runtime fact: {dep:?}").into());
        }
    }
    let names = [
        CString::new(p.stages[0].entry_point.as_str())?,
        CString::new(p.stages[1].entry_point.as_str())?,
    ];
    let module = |i: usize| Module {
        words: p.stages[i].spirv.as_ptr(),
        count: p.stages[i].spirv.len(),
        entry: names[i].as_ptr(),
        combined: u32::from(i == 1 && sample.is_some()),
        texture_slot: sample.map_or(0, |s| s.0),
        sampler_slot: sample.map_or(0, |s| s.1),
    };
    Ok(use_pair(ctx, &module(0), &module(1)))
}

/// # Safety
/// Inputs must remain readable for the call. The callback must consume both
/// stages synchronously, and cannot keep pointers or throw across the ABI.
#[no_mangle]
pub unsafe extern "C" fn yudi_air_compile(
    v: *const Source,
    f: *const Source,
    ctx: *mut c_void,
    cb: Option<Consume>,
) -> bool {
    let (Some(v), Some(f), Some(cb)) = (v.as_ref(), f.as_ref(), cb) else {
        return false;
    };
    guarded(|| compile(v.function()?, f.function()?, ctx, cb, false))
}

#[cfg(feature = "server")]
#[path = "server-air.rs"]
mod server;

fn guarded(cb: impl FnOnce() -> Result<bool> + std::panic::UnwindSafe) -> bool {
    match std::panic::catch_unwind(cb) {
        Ok(Ok(ok)) => ok,
        Ok(Err(e)) => {
            eprintln!("Turnip AIR refused: {e}");
            false
        }
        Err(_) => {
            eprintln!("Turnip AIR compiler panic");
            false
        }
    }
}
