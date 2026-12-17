// SPDX-License-Identifier: GPL-2.0-or-later
// Included only by the offline Linux host build. No guest ABI or policy change.
#[no_mangle]
pub extern "C" fn yudi_probe_placement(dev: *const Device, settle: bool) -> bool {
    guard(false, || {
        let dev = get(dev)?;
        if settle {
            let start = std::time::Instant::now();
            let ok = dev.settle_in_place_checks(Duration::from_secs(30));
            eprintln!("placement settled={} elapsed_ms={}", ok, start.elapsed().as_millis());
            return Ok(ok);
        }
        let c = dev.work_counts();
        eprintln!("placement in_place={} promoted={} shadows={} copies={} texels_in={} texels_back={}",
                  c.host_textures_in_place, c.host_textures_moved_in_place, c.shadowed_textures,
                  c.shadow_copies, c.shadow_texels_copied_in, c.shadow_texels_copied_back);
        Ok(true)
    })
}

#[no_mangle]
pub extern "C" fn yudi_probe_backing(buf: *const Buffer, token: u64) {
    guard((), || {
        let backing = get(buf)?.host_backing();
        eprintln!("backing token={token} kind={backing:?}");
        Ok(())
    })
}
