// SPDX-License-Identifier: MIT
// Offline diagnostic for the generated shaders only. Does not submit GL work.
use metal2vulkan_air::{budget::{Budget, Meter}, decode, specialize, SpecRequest};
fn main() {
    let mut ok = true;
    let files: Vec<_> = std::env::args().skip(1).collect();
    assert!(!files.is_empty());
    for file in files {
        let mut meter = Meter::new(&Budget::standard());
        let request = SpecRequest { entry: "__main".into(), ..Default::default() };
        let input = std::fs::read(&file).unwrap();
        let entry = decode(&input, &mut meter).and_then(|m| specialize(m, &request, &mut meter));
        match entry {
            Ok(_) => println!("{file} decoded and specialized"),
            Err(e) => { eprintln!("{file} {e:?}"); ok=false; }
        }
    }
    if !ok { std::process::exit(1); }
}
