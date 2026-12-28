# 首次领取空间助手

八件包已通过独立的离线领取和收件验证，并与一份新的安装包、双热点菜单和未签名 CPIO 完成离线配对。现役橙狐、安装包和首取控制器均未更新。请保留原配套，勿把预览包改名覆盖 `Yudi-Exchange.zip`。

输入是[已领取过的桌面确认版](REC-DESKTOP-FETCH.md)，SHA-256 为 `e979e982187bf4ebb7dc768ee3de40f729b17b286ba503b5ff6e6134fc050621`。从该版本安装器的 `rec-files/` 获取原 ZIP。四文件普通版、解压后重新压缩的文件及其他版本都会被拒绝。

[生成器](../tools/boot-menu/storage/first/build.py)将六个原文件完整保留，只在 `Yudi-Exchange/` 内追加可执行的 `Yudi-Watch.command` 和[使用说明](../tools/boot-menu/storage/first/WATCH.md)。原 `Exchange.command`、`choose.pl`、Wi-Fi 确认器、说明与许可的内容和权限均未变。工具沿用[宿主余量候选](REC-STORAGE-HOST.md)的前台脚本，没有新增常驻服务，也不随解压或收发文件自动运行。

## 只预览内容

设置 `REC_FIRST_ZIP` 指向上述原包。输出必须是主仓 `out/` 下未占用的路径。使用 Python 3.10 以上、GNU patch 和本机 shell 即可，不交叉编译。

```sh
export REC_FIRST_ZIP="$INSTALLER/rec-files/Yudi-Exchange.zip"
export REC_FIRST_PREVIEW="$PWD/out/first-storage-preview"
python3 -IB tools/boot-menu/storage/first/build.py "$REC_FIRST_ZIP" "$REC_FIRST_PREVIEW"
python3 -IB tests/test_rec_storage_first.py -v
```

输出 `Yudi-Exchange.preview.zip` 共 104227 字节，SHA-256 为 `e48bdb67f1f70e45f4bb87d7c86a18b26862c40fcf472b90660e4fd701b42c07`。配套 `preview.json` 保存输入、各成员和压缩包摘要，并标记 `deployable=false`。当前正式校验器应继续拒绝这个摘要。

[三项回放](../tests/test_rec_storage_first.py)验证从原件重新生成的 ZIP 与预览逐字节相同、旧文件和权限保持、原校验规则与拒绝覆盖生效。独立从预览 ZIP 读取助手，在模拟旧 KC 的条件下，平板分区显示一次“暂时无法测量”，访客用户卷约 2.12 GiB 时不误报，降至 1 GiB 时提醒，256 MiB 与低电合并为紧急提醒。文件传输与同名、同步失败等处理沿用[原接收代码的记录](REC-FIRST-SAVE.md)，这一步不传输文件，也不启动真实 macOS。

## 重建首取控制器并验证收件

[交付脚本](../tools/boot-menu/storage/first/deliver.py)校验原六件包和首取控制器，在临时目录应用[两处改动](../tools/boot-menu/storage/first/delivery.patch)，同时校验原桌面锁和[增量锁](../tools/boot-menu/storage/first/delivery.lock.json)。普通四件包的生成路径保持原样。桌面版收录助手和说明，并把两者的摘要写入首取凭据。沿用 `files/first/build.sh` 和 `stage.py`，由新 ZIP 生成 `archive.h`，只重编 ARM64 首取控制器。

在主仓根目录准备匹配的原始安装包、包含 `sys`、`run`、`link` 和 `RUN.sha256` 的完整 station 编译目录、FILE-9 构建目录（含 `sources`、`user` 和 `flow`）及配套桌面确认器。下例采用本轮的本机路径，输出 `delivery` 必须尚不存在。除预览依赖外，还需 AArch64 GCC 和 binutils、本机 C++ 编译器、QEMU、curl、Perl 和 unzip。

```sh
export REC_FIRST_BASE="$PWD/out/rec-airfix-1228/native/installer"
export REC_FIRST_STATION="$PWD/out/rec-wifi-address/station"
export REC_FIRST_PICK="$PWD/out/rec-startday-1228/pick"
export REC_FIRST_CLIENT="$PWD/out/rec-desklife-1228/ui"
export QEMU_AARCH64="$PWD/out/fox-install-1227/deps/usr/bin/qemu-aarch64-static"
export TMPDIR="$PWD/out/rec-storage-first-next"
mkdir -p "$TMPDIR"
export REC_FIRST_DELIVERY="$TMPDIR/delivery"
python3 -IB tools/boot-menu/storage/first/deliver.py \
  "$REC_FIRST_BASE" "$REC_FIRST_STATION" "$REC_FIRST_PICK" "$REC_FIRST_CLIENT" "$REC_FIRST_DELIVERY"
python3 -IB tests/test_rec_storage_first_delivery.py -v
```

[两个用例](../tests/test_rec_storage_first_delivery.py)均已离线通过。临时安装目录调用原有安装接口。授权界面用替身，ARM64 控制器和 libslirp 经 QEMU 运行，只在私有管道中传合成数据。

- curl 实收 104227 字节，与候选 ZIP 逐字节相同。解压后六项旧文件的内容和权限均保留，两个命令和桌面确认器均可执行。首取会话结束后，另行授权并运行实收的 `choose.pl`，接收 74263 字节的合成文档，重新打开核对成功。
- 把同名旧 ZIP 交给新 ARM64 控制器时拒绝领取。新旧校验器均拒绝版本混配，已有安装未被覆盖。普通文档控制器 `yudi-file-picked` 摘要仍为 `5d54dd93…`，沿用已有导出、重名和同步失败的证据。
- 新 `yudi-file-first` 的 SHA-256 为 `1fc4a591840aa6ff9e1c5462014ae196e51f92d237985b962d1ee703a8660e06`，原控制器为 `8fb12cd0…`。本轮记录保存在 `out/rec-storage-first-next/{controller.log,check.log,delivery/delivery.json}`。

## 由现有安装包派生八件配套

[配对脚本](../tools/boot-menu/storage/first/pair.py)仅支持本次已核对的基线。上一步的 `delivery/installer/` 只有九项增量，不能直接覆盖旧安装包。双热点菜单还绑定了桌面 ZIP，单换归档和控制器会在 `release.py` 被拒绝。此脚本把安装器、菜单和 CPIO 派生到同一个新目录。需要本机 `lz4` 和上一步的 Python 及补丁工具，无需交叉编译、密钥、工作盘或联网。

输入取自同一主仓。`image/` 要保留同级的 `projection/`。下例使用已有九项增量，输出 `candidate` 必须尚不存在。

```sh
export REC_FIRST_IMAGE="$PWD/out/rec-airfix-1228/native/image"
export REC_FIRST_DELIVERY="$PWD/out/rec-storage-first-next/delivery"
export TMPDIR="$PWD/out/rec-storage-first-pair"
export REC_FIRST_PAIR="$TMPDIR/candidate"
mkdir -p "$TMPDIR"
python3 -IB tools/boot-menu/storage/first/pair.py build \
  "$PWD/out/rec-capacity-1228/paired/installer" "$REC_FIRST_IMAGE" \
  "$REC_FIRST_DELIVERY" "$REC_FIRST_PAIR"
python3 -IB tests/test_rec_storage_first_pair.py -v
```

本轮输入 `installer/SHA256SUMS` 的 SHA-256 以 `14dcfd58` 开头，原镜像为 `917d5ad6…`，原投影为 `3b9cdf22…`，九项增量凭据为 `d21414e9…`。脚本检查完整摘要、文件清单、首取源码和运行配套。输出如下。

| 位置 | 本轮配对内容 |
| --- | --- |
| `installer/` | 使用实际 8 核候选的安装器，保留原有内存工具。九项增量、三项新增来源的交叉校验、只适用于 family 版本的菜单校验和锁一同投影。`SHA256SUMS` 包含 286 项，摘要为 `0f8af97e…`。 |
| `projection/` | 仅换首取 ZIP 和 `switch.json` 中的两处 ZIP 摘要。新投影为 `efa0c42f…`。原始、重扫和桌面锁保留。 |
| `ramdisk.cpio` | 从指定镜像按 v4 长度读取 LZ4 数据，按 newc 记录直接换两项，不将归档路径解压到文件系统。共 4422 条记录，含结尾。除两项的长度、内容及对齐填充外，前后记录摘要一致。CPIO 摘要为 `670b545b…`。 |
| `ramdisk.sha256` | 原有 18 个配对文件中仅 `system/bin/yudi-files/` 下的 `yudi-file-first` 和 `Yudi-Exchange.zip` 改变。两项权限依次为 0755、0644。 |
| `pair.json` | 绑定输入、脚本、四项产物摘要及未改动记录的摘要，明确 `deployable=false`。 |

[三项用例](../tests/test_rec_storage_first_pair.py)通过。使用新安装器自己的验证代码，核对首取、单文件授权、联合菜单、双热点和 family 配置。文件与 Wi-Fi 的运行时绑定检查使用投影元数据，不代表重新生成了实际启动包。用例另验证旧投影、旧 ZIP、跨版本启动器混用、重复成员和异常尾部会被拒绝，未指定记录更改可以检测。本轮记录为 `out/rec-storage-first-pair/{build.log,tests.log}`。

已生成的配套可单独核对。使用独立保存的收据摘要，不要从待核验目录临时计算期望值。

```sh
python3 -IB tools/boot-menu/storage/first/pair.py check "$REC_FIRST_PAIR" \
  92ddcde91a0bf42d6b8455c3e2329900aba766c5e4057702a711837684747e5d
```

## 整包与恢复边界

1. 新 CPIO 不能直接刷入。下轮可接[现有打包流程](../tools/boot-menu/repack-panel.sh)中 `mkbootfs` 后的压缩与镜像生成步骤，保留原 `image/kit`。仍需匹配的 Fox 构建工具、LZ4、mkbootimg、AVB 工具、对应签名环境和原构建参数。完成后重新开包对比 CPIO，核对镜像、目录及权限，再生成该镜像的 `SHA256SUMS`。本轮未使用密钥、签名、刷机或重建橙狐。
2. 全量导出时需将投影里的 `files/onboard/{delivery.lock.json,Yudi-Watch.command,WATCH.md}` 及更新后的验证脚本、family 配对纳入正式构建，按版本调整首取测试的成员和权限。使用同批新安装包、新镜像和新 `projection/` 准备启动包，经 `input-pair.py` 生成 `REC-INPUT.json` 和 `REC-INPUT.sha256`，用新安装包内的 `rec-local.py --check-pair` 验证。保留原六件包、原投影、原镜像及其配套启动包，回退须成组切换。
3. 装配后从橙狐完成一次真实领取，再用领到的助手验证手动打开、通知权限和退出。与早期 `65cd6ba2…` KC 配合时只能提供用户卷和电量提醒。该助手检查主目录所在卷，不能预判另一个目标卷能否保存，也不保证提示在所有写入之前出现。
4. 能提示平板实际工作盘余量还需要同时配套[新桥与 XnuInput](REC-STORAGE-HOST.md)，重新链接并核验 KC。未拿到新鲜有效的 `YudiWorkSpace` 前，不能将访客 Data 剩余容量当作平板余量。
