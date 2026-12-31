# SPDX-License-Identifier: MIT
blank "$BENCH_DISK"; [ "$BENCH_SECTOR" = 512 ] || printf "EFI PART" | dd of=/disk.img bs=4096 seek=1 conv=notrunc 2>/dev/null
load_macos
until_ended 200
for o in 0 5 $((BENCH_DISK/1048576-1)); do echo "BENCH-HOST sha $o $(dd if=/disk.img bs=1048576 skip=$o count=1 2>/dev/null | sha256sum | cut -c1-64)"; done
