# 26B123 分层与磁盘格式

此处只保留分层获取与 ASIF 解码细节。实际制盘按[主仓入口](../../../../docs/BUILD-IMAGE.md)进行。

## 1. 分层来源

[原始清单](../data/manifest.json)的 `application/vnd.cirruslabs.tart.disk.v2` 描述符按顺序给出 66 层的压缩长度与摘要。每层的 `org.cirruslabs.tart.uncompressed-size` 和 `org.cirruslabs.tart.uncompressed-content-digest` 用于检查解码结果。下载和断点续传使用[主仓步骤](../../../../docs/BUILD-IMAGE.md#2-下载并校验)，无需重新解析可变标签。

## 2. 单独检查分层

以下命令仅用于定位格式问题。从本目录执行，`WORK` 为包含 `layers/01.bin` 至 `layers/66.bin` 的私有工作目录。手动解码请使用空的输出位置，已有 ASIF 时可直接核对。

```bash
ROOT="$PWD"
export WORK="$HOME/yudi-build/cache"
python3 "$ROOT/lib/check_layers.py"
python3 "$ROOT/lib/check_layer_hashes.py"
cd "$WORK"
```

## 3. 编译 bv41 解码器

层的格式**不是 LZ4 frame**，是苹果 Compression.framework 的私有容器：

```
"bv41" | u32 LE 解压后大小 | u32 LE 压缩后大小 | LZ4 raw block
"bv4-" | u32 LE 解压后大小 | 原样数据        ← 注意：没有压缩长度字段
"bv4$"                                    ← 结束
```

- LZ4 block 允许引用**前一块**的输出 → 必须 `LZ4_decompress_safe_usingDict`，dict = 前 64 KiB
- 用系统自带 liblz4 就够，不需要头文件：

```bash
gcc -O2 -o bv41 "$ROOT/bin/bv41.c" /usr/lib/x86_64-linux-gnu/liblz4.so.1
./bv41 layers/01.bin part.raw && stat -c%s part.raw   # 必须是 536870912
```

**自查**：前 65 层必须正好 512 MiB，最后一层必须是 159,490,048 字节（152.1 MiB）；最后能读到 `bv4$`。读不到 = 解码器错了。

---

## 4. 逐层解码并拼接成 ASIF

```bash
: > asif.img
for i in $(seq -w 1 66); do
  ./bv41 layers/$i.bin part.raw
  cat part.raw >> asif.img
  rm -f part.raw
done
stat -c%s asif.img      # 必须是 35056099328
```

**校验（这一步能直接发现层序错乱）**

```bash
python3 "$ROOT/lib/check_asif.py"
# 期望输出：checked=66 bad=0 end_offset=35056099328
```

它做的事：按 manifest 顺序，把 `asif.img` 按每层 `uncompressed-size` 切片，
分别算 sha256，和该层 annotation 里的 `uncompressed-content-digest` 比对。
**只要有一层对不上，就是层序或解码错了，不要往下走。**

> ASIF 的小知识：文件头是 `shdw`，chunk = 1 MiB，block = 512B，
> 头部/目录/表大约占前 13 MiB，虚拟盘 50,000,000,000 字节，
> guid = `1305fe22-1ba7-4eca-baa8-326c577ffbfc`。
> 头之后第一块数据正好落在 13 MiB，所以 offset 13 MiB + 512 处能看到 `EFI PART`——这是最快的 sanity check。

---

## 5. 转换、检查与启动

[转换器](../bin/asif2raw.py)按虚拟块写入，补齐短读。基础盘为 50,000,000,000 字节，主 APFS 容器从第 1,024,040 个 512 字节扇区开始，共 86,146,488 个扇区。检查 GPT 后还要核对[卷组和 Preboot UUID](../../../../tools/disk_layout.py)。

后续使用[隔离制盘工具](../../../../tools/prepare_preboot.py)和[单用户初装](../../../../tools/gpu-native/launch/README.md#从-66-层盘首次启动)。展开后的映像随 APFS 元数据变化，不能使用其他构建的工作盘摘要判定。
