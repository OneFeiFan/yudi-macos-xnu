#!/usr/bin/bash
# SPDX-License-Identifier: MIT
# 04-verify.sh — 校验 raw 盘：大小、主/备 GPT、分区表、APFS 卷
set -uo pipefail

ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=${WORK:-$HOME/macos27-work}
DISK=${1:-$WORK/disk.raw}

EXPECT_DISK=50000000000
APFS_OFFSET=524308480          # LBA 1024040 * 512
APFS_SIZE=44107001856          # 42064 MiB
LAST_LBA=$(( (EXPECT_DISK / 512) - 1 ))

fail=0
chk() { if [ "$2" = "$3" ]; then echo "  PASS  $1"; else echo "  FAIL  $1 (期望 $3, 实际 $2)"; fail=1; fi; }

echo "== 文件"
chk "disk size" "$(stat -c%s "$DISK")" "$EXPECT_DISK"

echo "== GPT"
chk "主 GPT @512"      "$(dd if="$DISK" bs=512 skip=1         count=1 2>/dev/null | head -c8)" "EFI PART"
chk "备份 GPT @末扇区" "$(dd if="$DISK" bs=512 skip="$LAST_LBA" count=1 2>/dev/null | head -c8)" "EFI PART"

echo "== 分区表"
python3 - "$DISK" <<'PY'
import struct, sys, uuid
f = open(sys.argv[1], "rb")
f.seek(512)
hdr = f.read(92)
(sig, rev, hsize, hcrc, _, cur, backup, first, last, guid,
 ent_lba, ent_num, ent_size, ent_crc) = struct.unpack("<8sIIIIQQQQ16sQIII", hdr)
print(f"  disk: {(backup + 1) * 512:,} bytes, {backup + 1} sectors")
f.seek(ent_lba * 512)
ents = f.read(ent_num * ent_size)
# 精确到扇区（500 MiB / 42,063.71 MiB / 5,119.96 MiB）
want = {0: ("iBootSystemContainer", 1024000), 1: ("Container", 86146488), 2: ("RecoveryOSContainer", 10485688)}
ok = True
for i in range(ent_num):
    e = ents[i*ent_size:(i+1)*ent_size]
    if e[:16] == b"\x00" * 16:
        continue
    s, en = struct.unpack_from("<QQ", e, 32)
    name = e[56:128].decode("utf-16-le").rstrip("\x00")
    sectors = en - s + 1
    mib = sectors * 512 / 2**20
    print(f"  part{i}: {name:<22} {mib:>10.2f} MiB  start={s}  sectors={sectors}")
    if i in want:
        wn, ws = want[i]
        if name != wn or sectors != ws:
            ok = False
print("  partitions OK" if ok else "  !! 分区与预期不符")
sys.exit(0 if ok else 1)
PY
[ $? -ne 0 ] && fail=1

echo "== sgdisk"
if command -v sgdisk >/dev/null 2>&1; then
    sgdisk -v "$DISK" 2>&1 | sed 's/^/  /'
fi

echo "== APFS（可选，需要 root + apfs.ko）"
cat <<EOF
  容器偏移 $APFS_OFFSET / 大小 $APFS_SIZE
  vol=0 System   vol=1 Preboot   vol=4 Data
  mount -t apfs -o ro,vol=4 "\$(losetup --find --show -o $APFS_OFFSET --sizelimit $APFS_SIZE $DISK)" /mnt/data
  cat /mnt/data/System/Library/CoreServices/SystemVersion.plist
EOF

[ "$fail" = 0 ] && echo "VERIFY_PASS" || echo "VERIFY_FAIL"
exit "$fail"
