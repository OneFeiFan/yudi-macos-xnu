#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Shared by repack-panel and the pinned first-storage replay. Callers supply
# the checked Android tools, product tree, key and isolated temporary root.
pack_yudi_recovery() {
    local reference=$1 ignore='Original image size|VBMeta offset|Image Size:|Digest:'
    case $2 in
        allow-salt-change) ignore+='|Salt:' ;;
        match-salt) ;;
        *) return 2 ;;
    esac
    python3 -B "$mk/mkbootimg.py" --ramdisk "$tmp/ramdisk" --pagesize 4096 \
        --header_version 4 --os_version 12.0.0 --os_patch_level 2025-09 --output "$tmp/recovery.img"
    # Replay the experiment's AVB settings, including its public test-key salt.
    python3 -B "$avb/avbtool.py" add_hash_footer --image "$tmp/recovery.img" \
        --partition_size 104857600 --partition_name recovery --algorithm SHA256_RSA4096 \
        --key "$key" --salt e9c94d79da8a313f027d5862163a7645929c04dbd2b6d7d91c9147aed15e6be8 \
        --prop "com.android.build.recovery.fingerprint:$(cat "$prod/build_fingerprint.txt")" \
        --prop com.android.build.boot.os_version:16 --prop com.android.build.boot.security_patch:2026-08-01 \
        --rollback_index 1
    python3 -B "$avb/avbtool.py" info_image --image "$reference" | grep -vE "$ignore" > "$tmp/old.info"
    python3 -B "$avb/avbtool.py" info_image --image "$tmp/recovery.img" | grep -vE "$ignore" > "$tmp/new.info"
    cmp "$tmp/old.info" "$tmp/new.info"
    python3 -B "$avb/avbtool.py" verify_image --image "$tmp/recovery.img" --key "$key"
    python3 -B -c 'import pathlib,runpy,sys; runpy.run_path(sys.argv[1])["check_image"](pathlib.Path(sys.argv[2]))' \
        "$here/check-ramdisk.py" "$tmp/recovery.img"
    python3 -B "$mk/unpack_bootimg.py" --boot_img "$tmp/recovery.img" --out "$tmp/check"
}
