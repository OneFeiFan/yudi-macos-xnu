// SPDX-License-Identifier: GPL-2.0-or-later
use std::{env, path::PathBuf, process::Command};

fn build(command: &mut Command) {
    let status = command.status().expect("start Darwin diagnostics tool");
    assert!(status.success(), "Darwin diagnostics tool failed: {command:?}");
}

fn main() {
    println!("cargo:rerun-if-changed=src/yudi_m2v_os_log.c");
    for key in ["CC", "AR", "SDKROOT", "MACOSX_DEPLOYMENT_TARGET"] {
        println!("cargo:rerun-if-env-changed={key}");
    }
    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("macos") {
        return;
    }
    let out = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo OUT_DIR"));
    let object = out.join("yudi_m2v_os_log.o");
    let archive = out.join("libyudi_m2v_os_log.a");
    let target = env::var("TARGET").expect("Cargo TARGET");
    // Custom target specs carry their own name as the Cargo TARGET, which clang
    // does not recognise. The pauthtest spec only exists to unlock
    // -Zpointer-authentication; the actual Mach-O target stays arm64e macOS.
    let target_abi = env::var("CARGO_CFG_TARGET_ABI").unwrap_or_default();
    let clang_target =
        if target_abi == "pauthtest" { "arm64e-apple-macosx".to_string() } else { target };
    let mut compiler = Command::new(env::var_os("CC").unwrap_or_else(|| "clang".into()));
    compiler.args([format!("--target={clang_target}"), "-fPIC".into(), "-Wall".into(), "-Werror".into()]);
    if let Some(sdk) = env::var_os("SDKROOT") {
        compiler.arg("-isysroot").arg(sdk);
    }
    build(compiler.args(["-c", "src/yudi_m2v_os_log.c", "-o"]).arg(&object));
    build(Command::new(env::var_os("AR").unwrap_or_else(|| "ar".into()))
        .arg("crs").arg(&archive).arg(&object));
    println!("cargo:rustc-link-search=native={}", out.display());
    println!("cargo:rustc-link-lib=static=yudi_m2v_os_log");
}
