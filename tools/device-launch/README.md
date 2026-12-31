# REC 启动与采集共用文件

当前桌面由[原生运行包](../gpu-native/launch/README.md)启动。这里保留以下源文件供构建、采集和离线对照使用。

- [run-startup-worker.sh](run-startup-worker.sh) 记录本轮工作进程的 PID、启动时刻与退出回执。
- [capture-startup-kernel.sh](capture-startup-kernel.sh)、[pool-watch.sh](pool-watch.sh) 和 [watch-iosurface-import.sh](watch-iosurface-import.sh) 分别采集内核、内存池和显示路径的证据。运行包会校验所用版本，源文件可能还需配套补丁。
- [boot-probe.sh](boot-probe.sh) 和 [fki-budget.sh](fki-budget.sh) 由[探针生成器](../gpu-native/launch/probe.py)绑定本轮工作盘、内核、信任缓存、FIT 配套和内存预算。成品由本轮源码生成。

Android 的 Magisk、命名空间切换和 APK 启动入口已移除。
