# host/boot

启动镜像与设备树的修改工具（MIT）。这些脚本**不包含**任何小米/Apple 二进制——
只负责在本机已有的镜像上打补丁。

- `fdt_patch.py` — 给 `vendor_boot_a.img` 里的 14 个 FDT 扩增 CMA 区域大小
  （`non_secure_display_region`、`demura_heap_region`、`user_contig_region`）
- `patch_boot_8g.py` / `patch_boot_6g.py` — 修改 boot 镜像的 cmdline
  （`mem=8G fki.carve_base=0x9A0000000 fki.carve_mb=6400` 对应访客 6 GB）
- `make_p3.sh` — 生成扩增后的 vendor_boot
- `build_payload.sh` — 构建 payload 盘
- `xnu6g.sh` — 设备端启动脚本（insmod `xnu.ko`，6 GB 访客内存）
- `dump_cmdline.sh` / `find_cmdline.sh` — 查看/定位 boot 镜像 cmdline

原镜像与 `kc.bin` 等专有物不在本仓库内，见 `docs/ASSETS.md`。
