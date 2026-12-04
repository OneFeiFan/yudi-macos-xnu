# 复现步骤

前置：设备上 **xnulinux 已能启动 macOS**（`fki` + `xnu.ko` + macOS 安装盘，见上游
[xnulinux](https://github.com/AFK-surf/xnulinux) 文档；系统盘生成见
[`macos27/`](../macos27/README.md)）。本仓库只覆盖其上的 GPU 与显示通道。

以下以 yudi（SM8550 / Adreno 725）为例；路径按你的环境调整。

## 1. 宿主准备

容器/命名空间（示例用 Debian 13 chroot）里需要：

- `virglrenderer`（带 `host/virglrenderer/xnudrm_vkr_patch.py` 补丁）→ `/opt/virgl`
- `vgpu_daemon`（`host/vgpu_daemon/` 编译产物）
- dma-heap 与 hostcall 设备节点（`start_daemon2.sh` 负责创建）

```sh
# 编译 virglrenderer（补丁 + 安装）
bash host/virglrenderer/build_virgl130.sh
# 编译守护进程（在容器内）
bash host/vgpu_daemon/rebuild_daemon.sh
```

## 2. 启动镜像（可选：加大 CMA 与访客内存）

```sh
# 扩增 vendor_boot 的 CMA（display 512M / demura 256M / user-contig 64M）
python3 host/boot/fdt_patch.py vendor_boot_a.img vendor_boot_p3.img
fastboot flash vendor_boot_a vendor_boot_p3.img

# 访客 6 GB：改 boot cmdline（mem=8G + fki carve 6400 MB @0x9A0000000）
python3 host/boot/patch_boot_8g.py boot_a.img boot_8g_a.img
fastboot flash boot_a boot_8g_a.img
```

> `fdt_patch.py` 只修改 DTB 中已存在区域的 size；镜像与 `kc.bin` 等专有物请自备。

## 3. 启动 GPU 栈

```sh
# 宿主席官：node + daemon（host 主/次设备号按你的内核）
enter-gpu-ns sh /root/p1/start_daemon2.sh 10 125

# 访客启动（xnu.ko 参数示例，ram_mb=6000 对应 6GB）
cd /data/local/tmp/xnu && sh xnu6g.sh start
```

访客侧：

```sh
# Venus ICD（构建自上游 xnulinux gpu/venus，产物放到访客 /var/tmp/p2）
export VT_ICD=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks/libvulkan_virtio.dylib
./venus-compute compute.spv      # 应输出 device: Virtio-GPU Venus (Turnip Adreno ...)
```

## 4. 访客网络（用于投递文件/跑分）

Android 重启后需要重建：

```sh
ip addr replace 192.168.77.1/24 dev xnu0 && ip link set xnu0 up
ip rule add to 192.168.77.0/24 lookup main priority 30000   # 关键：绕过 wlan0 回包规则
# 容器里：dnsmasq + HTTP 文件服务
sh tools/dns_start.sh && sh tools/serve_guest.sh
```

访客内 `curl -O http://192.168.77.1:8080/<file>` 即可取文件。

## 5. 跑分

- 访客：`guest/bench.sh`（venus-compute 五轮 + 内存），或 `bench/render-bench`（光栅基准，
  见 `bench/README.md`）
- 容器对照：`vkmark`（Debian 13 有包），需要显示时在 Anland 会话里跑

## 6. 显示通道（可选）

- **fbview**（原有）：保持现状即可；
- **Anland**：按 `anland/README.md`：
  ```sh
  # 容器内（KWin/Plasma 会话，Anland 后端）
  RUN_VKMARK=1 /root/run_session.sh /run/display.sock
  # 或 macOS 桥（二选一，SWAP_RB=1）
  sh /data/local/tmp/launch_bridge.sh
  ```

## 常见坑

| 现象 | 原因/处理 |
|---|---|
| 启动时 `VkResultCode(-3)` | daemon 启动竞态；先起 daemon 再起访客，daemon 侧带 hostcall 重试 |
| 访客 curl/ping 全失败 | Android 策略路由把回包甩给 wlan0；加第 4 节的 `ip rule` |
| 控制台命令不回显 | `console-in` 只能追加；若已截断，追加大量换行把长度推过读取偏移 |
| dmabuf 导入 `EGL_BAD_PARAMETER`（Anland/KWin） | chroot 的 `/sys` 是空 tmpfs；bind 真 sysfs |
| KWin 起不来（GBM 创建失败） | 系统 Mesa 的 kgsl 路径不通；使用官方预编译 Mesa 27 + kgsl 三件套 |
| 访客 `VkResultCode` 或 WindowServer 偶发 abort | Venus 上游 reply-shmem 竞态；已加日志与守护，无法根治 |
