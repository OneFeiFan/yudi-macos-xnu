# 溯源信息（复现锚点）

| 项 | 值 |
|---|---|
| 镜像 | `ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2` |
| manifest digest | 见 `manifest.json` 顶层 `digest` 字段（oras 输出会带） |
| macOS 版本 | 27.2 |
| build | 26B123 |
| 层数 | 66 × `application/vnd.cirruslabs.tart.disk.v2` + 1 config + 1 nvram |
| 压缩总大小 | 29,930,705,251 字节 |
| ASIF 大小 | 35,056,099,328 字节 |
| 虚拟盘大小 | 50,000,000,000 字节（46.57 GiB） |
| ASIF guid | `1305fe22-1ba7-4eca-baa8-326c577ffbfc` |
| 盘 GUID | `bfcba863-04b8-4826-83aa-939dc0235209` |
| 获取时间 | 2026-11-23/24 |

> `manifest.json` 与 `layers.tsv` 只是镜像元数据（尺寸与摘要），不含任何二进制内容。

## 为什么这些数字能当锚点

1. `layers.tsv` 里 66 条 `(idx, size, sha256)` 就是镜像内容的完整定义——
   只要这 66 个 blob 的 sha256 对得上，解出来的盘就必然一致。
2. ASIF 与虚拟盘大小是格式常量（chunk 1 MiB / block 512 B / guid 固定）。
3. 每层还有 `uncompressed-content-digest`，能在拼装后独立校验（`lib/check_asif.py`）。
4. 最终盘的 sha256 记录在 `data/expected.env`（`disk-boot.raw` 的哈希只代表这一份产物，重建不保证字节一致）。

## 已知的版本差异

- 公开的最新 macOS 27 镜像是 27.2（26B123）；**26B131（27.2.1）没有公开 VM 镜像**，
  只有苹果 IPSW。
- `UniXNU-sheng` 的 profile 需要的是 26C5035r（27.3 Beta 1），与这份盘不同版本，
  移植时注意 kernel collection 与 userland 的版本要匹配。
