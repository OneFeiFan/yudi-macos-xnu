# 原生组件构建与验收

## 当前范围

这份源码已合入整包补丁及其后的 Wi‑Fi 接收、内核布局、蓝牙和维护工具修复。没有再次应用补丁或先构建旧桌面的步骤。从空目录生成离线组件包。组件打包器不读旧的运行包。独立启动器使用额外的私有 REC 配套输入。旧设备上的进程和磁盘由当前会话管理。

## 需要的输入

在 x86_64 Linux 或 WSL 下使用 Python 3.11、Go 1.25.0、ARM64 交叉 GCC、配套 Clang、LLVM 工具与 k27 构建环境。具体步骤使用下列环境变量，建议传绝对路径。

| 名称 | 用途 |
| --- | --- |
| KIT、STOCK、TREE、NET、PEN、ROUTE、POWER、CONTROL、APP、PREVIOUS | [link.py](../tools/boot-menu/wifi/native/link.py) 校验原厂 KC、内核树和桌面对象，PREVIOUS 是与 8adfdacf 对应的 guest 输入及其上级锁文件 |
| MODULES、ACK、OLD_SYMVERS、CONTROL_MODULE | [FIT 模块](../tools/boot-menu/memory/fit/module.py) 的内核与 ABI 输入 |
| STATION | 以 YUDI_REC_SCAN=1 生成的 ARM64 站点构建输入 |
| TURNIPMETAL | TurnipMetal 9800a18 对应的干净检出 |
| ANLAND、VULKAN | 含 c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d 的 Anland 仓库、包含 vulkan 与 vk_video 的头文件根目录 |

内核构建还使用 [guest.py](../tools/boot-menu/cpu-core/halt/trace/guest.py) 与 [replay.py](../tools/boot-menu/cpu-core/halt/replay.py) 约定的本地私有目录和依赖布局。导出的公开源码不包含这些输入。内存、无线和内核链接中的分阶段投影依赖按版本锁定的源文件、测试夹具与输入清单。仅保留构建用的共享步骤。中间 KC 不能部署。

## 构建

在项目根目录准备好输入后，使用一个全新的输出目录。

```sh
bash tools/gpu-native/build/payload.sh out/native-build
```

[构建脚本](../tools/gpu-native/build/payload.sh) 也列出了每个组件的独立命令。已有同条件构建时，只重做改变的部分。更新摘要前独立检查对应二进制的来源、配套回执与功能。不要用待检目录自动覆盖[组件清单](../manifests/native-components.json)。修改清单后重新打包到新目录。

```sh
python3 -IB tools/gpu-native/build/kit.py out/native-build out/reviewed
python3 -IB tests/test_rec_wifi_native_driver.py --check-kc "$KIT" out/native-build/gpu-kc/kc.bin
```

检查 OFFLINE_PAYLOAD 摘要、NFS_LAYOUT_OK、RX_SOURCE_OK 和 NATIVE-INPUT.json。打包器逐项核验 17 个文件、内核与扩展边界、站点脚本、扫描协议、四个 GPU 导入和触控板配套回执。额外文件不会被复制。蓝牙运行时依赖、OrangeFox 镜像、Metal 用户态、磁盘和设备凭据均不在离线组件包内。

## 独立启动与未完成项

1. [原生桌面试验入口](../tools/gpu-native/launch/README.md)说明本地编译、驱动签名检查、REC 配套要求、启动和停机判定。不要直接将离线组件目录放入设备。
2. 原生驱动已在实机注册。桌面启动时编译服务读取插件受阻，尚未通过首帧和组合负载验收。恢复环境的永久集成也未验证。现有临时入口只在当前启动期间生效。
3. 内存工具仅允许 GRAPHICS 为 native，检测到旧服务也拒绝派生。验证实机加载的程序和摘要，再做显示与输入验收。已有探针的 19.2 MHz 计数器警告影响计时解释，单独报告，不能据此判定渲染失败。
4. [Wi‑Fi 专项检查](REC-WIFI-NATIVE.md)需要分别验证宿主关联、访客地址与默认路由和实际访问。蓝牙需另查自动回连。保留每一步的诊断记录，不能据构建结果宣布实机通过。
