# 在访达里打开安卓文件夹

**开发候选，虚拟机测试通过，尚未在平板和 macOS 上运行。** macOS 中出现“安卓文件”卷，对应安卓“内部存储/macOS”。两边都能读写，不需要 Wi-Fi，也不会暴露给局域网。

## 使用

需要三样东西：[工具包](REC-TOOLS.md)、带共享地址的 `xnu-net`、保留了 NFS 驱动的 KC。启动 macOS 后，在终端执行一次：

```bash
curl -fsS http://192.168.77.5/mac | sudo sh
```

以后开机自动挂载。脚本先试挂载，不成功就不留下任何文件。移除时把 `mac` 换成 `mac-remove`。在橙狐里用 `yudi.sh share off` 可以关闭整个功能。

- 安卓新增的文件在访达里最迟约一分钟出现。安卓相册收录从 macOS 放进来的图片可能要等下次媒体扫描。
- 访达会在里面写入 `.DS_Store` 和 `._` 开头的小文件，安卓默认不显示。
- 平板至少保留 2 GB 空间，不足时 macOS 会提示磁盘已满。
- 不要用它存放正在使用的系统盘镜像。

## 构成

| 部分 | 说明 |
| --- | --- |
| 服务 | [yudi-host](../tools/boot-menu/rec-tools/host/nfs.go) 内的 NFSv3 服务，随 macOS 启动和结束。只监听 `/tmp/yudi-share` 下的两个私有套接字 |
| 通道 | [share-net.h](../tools/boot-menu/share/share-net.h) 在访客网络中保留 `192.168.77.5` 的 2049 和 80 端口，由 libslirp 直接接到套接字。该地址的其他流量一律丢弃，不会转到外网 |
| 客户端 | macOS 自带的 NFS 客户端，持续重试。服务确实消失一分钟后才断开卷 |

文件句柄使用内核的 inode 句柄加校验码。服务重启后已打开的文件继续有效，未经共享目录得到的句柄打不开任何文件。新文件归 `media_rw` 所有，权限与安卓一致，执行权限会保留。不支持硬链接。

## 构建

```bash
python3 tools/boot-menu/rec-tools/pack.py out/yudi-tools
bash tools/boot-menu/share/build.sh STATION out/share-net   # 产物 yudi-net-pick 即新的 xnu-net
python3 -IB tools/boot-menu/wifi/native/pair.py out/native-kc out/native-kc-final --nfs --gpu "$TURNIPMETAL"
```

从源码完整重建内核时，改用 `YUDI_KC_NFS=1`。保留的是苹果 26B123 自带的 `com.apple.filesystems.nfs` 和它声明依赖的 `com.apple.kext.triggers`。NFS 驱动引用的 343 个内核函数已逐个在 xnu-12377.121.6 加现有补丁的源码或其生成的接口中找到，注册接口的结构不受内核配置影响。驱动按 `IOBSD` 自动启动。

## 离线验证

```bash
sudo python3 -IB tests/test_rec_share.py
```

虚拟机中 `/data` 为开启大小写折叠的 f2fs，访客用 Linux 的 NFSv3 客户端，经真实的 `xnu-net` 与 libslirp 访问。覆盖双向读写、随机读写对照、并发、三千个文件的目录、完整源码树比对、服务中途重启、伪造句柄与越界访问，以及结束后不占用存储。

**26B123 旧 K27 布局实测。** 带 NFS 的 KC 可以生成，但内核占用了 NFS 和 triggers 的部分可执行地址。重定位误改 10 条内核指令，`ledger_key_lookup` 调用的 `strcmp` 被改成 `vm_kernel_addrhide`，首帧前触发 `ledger.c:484`。该旧布局禁止安装。

**修订后的离线验证。** [布局适配器](../tools/boot-menu/wifi/native/nfs-layout.py)只用于[第 5 步](REC-AI-GUIDE.md)的 `pair.py --nfs`，不修改安装器原件。它在构建器清空未保留的代码之后、写入 XNU 和分配本地驱动之前，把两个扩展的执行段各前移 28 MiB。相对集合基址的起点从 `0x2d58710`、`0x2e88aa0` 改为 `0x1158710`、`0x1288aa0`。数据段和内核不动。两个模块内的直接分支仍用原指令，指向固定数据页的 ADRP 需重新计算。段、节、符号及指向代码的链式指针一并更新。

26B123 当前输入中，两个扩展共 3545 条数据页引用需要调整，43 条代码页引用随代码一起移动。保留下来的 190 个代码指针逐项检查目标及标记。新 KC 的内核 `__text` 共 10321116 字节与独立内核一致。构建、封包都要求通过原来的检查和新布局检查。更换系统、驱动组合或构建器后先重新审查地址和引用。此结果不覆盖从头生成布局的 `YUDI_KC_NFS=1` 路径。实机苹果 NFS 客户端与访达、双向复制和速度仍未测试。
