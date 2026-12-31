# 独立模式的笔输入显示桥

本页保留旧桥接实验。当前输入由[键盘盖](REC-KEYBOARD-COVER.md)、[触控板](REC-TRACKPAD.md)和[笔](REC-STYLUS.md)分别记录。

沿用 B13 的 `display-bridge`。笔事件走已有 Anland 输入队列和 `input_in`，图像仍走共享帧。这里仅生成一个供配套验证的 ARM64 Linux 可执行文件，默认安装包与原桥保持原样。

## 离线构建

在仓库根目录准备 Python 3.10+、Git、GNU readelf、AArch64 Linux GNU 交叉编译器及其开发头文件。下例用 GCC 11.4.0、Vulkan 头版本 204。`kit` 是已有安装工具包，需保留根目录及 `host/` 的 `SHA256SUMS`。第三个参数指向含 `vulkan/vulkan.h` 的头文件目录。每次选尚不存在的输出目录。

```sh
out=out/rec-integrate-1228/bridge
python3 -B tools/boot-menu/build-input-bridge.py \
  private/independent-1227/kit \
  out/native-recipe-test/anland.git \
  out/ports-20261212/deps/usr/include "$out"
YUDI_REC_BRIDGE="$out" python3 -B tests/test_fox_input_bridge.py -v
```

构建器从本地 Anland 提交 `c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d` 读取 `libdisplay_producer/anland_tablet.h`，逐字节核对仓库里的 `anland_device.h` 和 `protocol.h`。只编译 `mac-anland-fixed-shared.c` 与 `display_gpu.c`，启用 `YUDI_REC_PEN=1`，链接包内现成的 `libdisplay_producer.so` 和 `libvulkan.so.1`。无需重编 Anland 或连接平板。

## 交付与核对

- `display-bridge` 是 PIE 可执行文件。`bridge.json` 记录原桥、新桥、宿主归档、六个运行库、实际参与编译的源码和头文件摘要，另列编译器版本、强导入数量及 ABI。输出目录只在检查通过后出现，临时解包与目标文件自动清除。
- `protocol` 描述当前线格式。Anland 输入结构 20 字节，按事件 13、14、15、16 收齐一笔采样，再写 3 条类型 `0x5950` 的 8 字节记录。`schema=1` 是清单格式。协议头没有独立版本号，配对时同时核对 `inputs` 中 `YudiPenWire.h` 的摘要及客户端、访客的真实实现。
- 构建器要求与原桥相同的四个直接依赖，使用 `check-runtime.py` 的符号解析器检查整个动态依赖闭包，再按 ELF 版本需求表核对各个提供库。保留 `vkCmdBlitImage` 和 `vkQueueSubmit`，禁止直接引入 `pread`、`pread64`、`vkMapMemory`、`vkCmdCopyBufferToImage`。动态加载的 Vulkan 驱动和实际显存行为需另行验收。

本批新增[键盘断连与短写恢复](REC-KEYBOARD.md)，桥为 `83499d8e6b204dccc32914e867d27fc20ba2f36a27f2b7f85d47eb833fcc42a0`，直接强导入共 88 个，闭包仍为 273 个。[联合包](https://github.com/OneFeiFan/yudi-macos-xnu/blob/9bff44ab599ad94904f116ed48c3e9163eabacee/docs/REC-JOINT-INPUT.md)按实际六个运行库重新解析。手写笔类型和 24 字节写入指令核查通过。

上批对照工具包归档 SHA-256 为 `72d1602fc56ae8902eb4c13871d080cc5d9ec3896ad111f60a026055bebfc94a`，原桥 `d36259dd7169b8cf7a8992beede2d064a7f5ff7ce1ff3b46c445b92cedddef7a`，笔版 `48f3d3b287ba4939f3c580a7ee7b0b14d8b6b0c11bf7abc3d36adcae2cf77c51`。直接强导入 86 个，闭包去重 273 个，均可解析。直接版本为 `GLIBC_2.17`、`GLIBC_2.34`。五项测试通过，含本次 ELF 的笔记录类型和 24 字节写入指令检查。该反汇编断言对应当前 GCC 输出，换编译器时需复核指令形式。

尚未部署。实机验收仍需匹配笔版 REC 输入端与访客 XnuInput，检查压感、倾斜、抬笔和断连取消，同时验证触控与共享单拷贝。任一端缺失或摘要不符时保留原配套，勿单独覆盖原桥。离线构建本身不改变任何活动版本。
