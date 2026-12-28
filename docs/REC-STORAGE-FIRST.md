# 首次领取空间助手

八件包已通过独立的离线领取和收件验证。下文分别介绍只做内容预览和重建一次性控制器的方法。现役橙狐、安装包和首取控制器均未更新。请保留原配套，勿把预览包改名覆盖 `Yudi-Exchange.zip`。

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

## 下次装配边界

`delivery/installer/` 只有九项增量，`delivery.json` 明示 `deployable=false`。勿将该目录覆盖到安装包或平板。正式装配时保留旧镜像和旧配套，可成对恢复。

1. 在全新的打包目录核对 `delivery.json` 的 `required` 和 `changes`，准备 `rec-files/{Yudi-Exchange.zip,files.json}` 和 `rec-onboard/{yudi-file-first,onboard.json}`。同步采用增量内 `rec/tools/boot-menu/` 下的 `rec-files.py` 和 `files/onboard/kit.py`，在 `package-pair.py` 的导出清单加入 `files/onboard/` 下的 `delivery.lock.json`、`Yudi-Watch.command` 和 `WATCH.md`。原桌面锁必须保留。
2. 更新正式构建和 `test_fox_first_save.py` 的成员、权限判据，按版本校验四件、六件和八件。将首取程序与 ZIP 一起装入新 ramdisk 的 `system/bin/yudi-files/`，用 `input-pair.py` 重建 `REC-INPUT.json` 和 `REC-INPUT.sha256`，经 `rec-local.py` 的 `check_pair` 核对镜像与配套。本轮尚未打整包或验镜像。
3. 装配后从橙狐完成一次真实领取，再用领到的助手验证手动打开、通知权限和退出。与早期 `65cd6ba2…` KC 配合时只能提供用户卷和电量提醒。该助手检查主目录所在卷，不能预判另一个目标卷能否保存，也不保证提示在所有写入之前出现。
4. 能提示平板实际工作盘余量还需要同时配套[新桥与 XnuInput](REC-STORAGE-HOST.md)，重新链接并核验 KC。未拿到新鲜有效的 `YudiWorkSpace` 前，不能将访客 Data 剩余容量当作平板余量。
