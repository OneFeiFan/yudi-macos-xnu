# yudi 原生桌面的宿主内核

## 独立启动源码对照

当前配套由橙狐仓库的 `macos/integration` 固定本仓提交，再由[原生配套清单](../manifests/native-rec.json)固定内核提交、实测启动镜像和运行包。更新时按内核、主仓、橙狐的顺序记录提交，避免三个仓库相互引用尚未产生的提交。当前版本仅在本地核对。

| 组件 | 当前配套 |
| --- | --- |
| FKI | `codex/yudi-fki-rec`，提交 `aa7cf44891ad`，源码树 `509b5da33175`，Linux 5.10.272 |
| Android 启动与恢复环境 | Boot `691f9d17`，Image `89829edd`，OrangeFox `47e83909` |
| macOS 原生运行包 | `kit-27517be01ebde929`，KC `193947df`，XNU 模块 `7652618e`，GPU 模块 `322cd227` |

## 如何选择内核

内核仓库的 `source/` 已包含 [FKI 补充分配](REC-FIT.md)。使用该仓库 `tools/reproduce-fki.sh` 和[主仓的本地构建说明](../tools/reproduce/host/README.md)。它从 Git 导出配套源码，固定工具链和时间戳，在隔离挂载中重现编译路径。五项产物核对通过后可分别构建 Boot 与显示模块。普通 Android 分支和其他 FKI 开发分支有自己的源码树。内核版本号相同也不能互换。历史启动镜像的差异可查[旧版对照](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/docs/KERNEL.md)。

## 核对三个仓库

在本仓根目录运行。将 `FOX` 指向橙狐设备树的专用工作区，`GKI` 指向已检出配套提交的内核仓库。第一条命令只检查源码配套。第二条另需本地私有实物。使用打包器输出的根目录作为 `SLOT`，里面有 `active.conf` 和 `releases/`。

~~~sh
python3 -IB tools/gpu-native/launch/verify-rec.py "$FOX" "$GKI"
python3 -IB tools/gpu-native/launch/verify-rec.py "$FOX" "$GKI" \
  --slot "$SLOT" --boot "$BOOT_IMG" --recovery "$RECOVERY_IMG"
~~~

[检查器](../tools/gpu-native/launch/verify-rec.py)核对 Git 子模块、内核源码、FIT 回执和 8 个设备模块。原始恢复环境的 18 项摘要中，仅 `/system/bin/yudi-recovery.sh` 在临时挂载后变为[原生菜单](../tools/gpu-native/launch/menu.sh)。额外提供实物时，检查启动器、运行目录文件集合和摘要。此操作不执行包内命令，不读写设备。

## 运行时模块

[原配套清单](../manifests/native-paired.json)记录当时的打包器和信任缓存摘要，供 `--slot` 核对。日常打包按[开发清单](../manifests/native-components.json)执行。两份清单使用相同的 `xnu.ko` 与 `yudi_gpu.ko`。显示池继续使用已核对的 DMA 和扫描输出模块。准备工作区后按[构建与验收](REC-AI-GUIDE.md)核对 KMI、显示端和实际成品。宿主内核、访客 KC 和 GPU 模块各有独立摘要。

## 新增的磁盘同步接口

macOS 通过 [XnuDisk::doSynchronize](../source/xnulinux/kexts/XnuDisk/XnuDisk.cpp#L220) 请求将已写的数据持久化。`xnu.ko` 处理 [DISK_SYNC 调用](../source/xnulinux/xnu-ko/xnu_main.c#L596) 时传入 [disk= 打开的主工作盘](../source/xnulinux/xnu-ko/xnu_main.c#L1963)。Android FKI 的 [fki_file_sync](https://github.com/OneFeiFan/gki-kernel-5.10-xiaomi-pad6max/blob/fc0dfd53e5c2d0d140e3d3d88a7885e84686f4d1/source/drivers/fki/fki_main.c#L1227-L1250) 调用 Linux `vfs_fsync(file, 0)`，等待该镜像文件待写的数据和相关元数据落盘，失败则把错误传回访客。此调用不重写整张镜像，也不操作 Android boot、GPU 缓冲或只读安装载荷。它只能降低已完成同步的数据丢失风险，无法修复已损坏的卷或保证未同步的修改。
