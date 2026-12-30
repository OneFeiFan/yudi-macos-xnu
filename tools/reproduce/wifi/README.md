# 离线重建 REC Wi-Fi 工具

从固定的 Ubuntu 源码包解出干净的 wpa_supplicant 源码，应用仓内补丁并编译 AArch64 程序。`yudi-net-pick` 使用仓内共享目录的源文件投影编译，在组件清单中名为 `rec-wifi/xnu-net`。`guest.sh`、`link.sh`、`lease.sh` 由各自的源文件投影生成。

在 Linux 或 WSL 的项目根目录运行。已核对的工具链为 Ubuntu 22.04，Python 3.11.18，`gcc-11-aarch64-linux-gnu` 11.4.0-1ubuntu1~22.04.4cross1，`binutils-aarch64-linux-gnu` 2.38-4ubuntu2.14 及 `libc6-dev-arm64-cross` 2.35-0ubuntu1cross3。还需要 GNU Make、`pkg-config`、`dpkg-dev`、`patch` 和 POSIX shell。

`WIFI_INPUT` 需要以下固定输入和公钥。

| 目录 | 内容与来源 |
| --- | --- |
| `deps/` | [ubuntu-arm64.sha256](../../boot-menu/wifi/ubuntu-arm64.sha256) 中的 13 个 Ubuntu Ports 文件，按文件名存放。源码为 `wpa_2.10-21ubuntu0.4.dsc`、`wpa_2.10.orig.tar.xz` 及 `wpa_2.10-21ubuntu0.4.debian.tar.xz`。其余是固定版本的 AArch64 `.deb`，归档路径可从该表的 `pool/` 字段取出。 |
| `uploader.gpg` | WPA 源码包的上传者公钥。用 [Ubuntu 公钥服务器](https://keyserver.ubuntu.com/pks/lookup?op=get&search=0xCED62F17BB727A48FC50762E2A15898770574541) 中的公钥生成二进制公钥环，使用 `gpg --dearmor`，无需导入用户密钥环。 |
| `network/` | 下表六件 Ubuntu Noble AArch64 共享库，名称取它们的 SONAME，内容为实际库文件字节。按 [kit-network.sha256](../../boot-menu/wifi/kit-network.sha256) 核对。 |

| 运行库文件 | Ubuntu Noble arm64 包 |
| --- | --- |
| `ld-linux-aarch64.so.1`、`libc.so.6`、`libm.so.6` | `libc6_2.39-0ubuntu8.13_arm64.deb` |
| `libslirp.so.0` | `libslirp0_4.7.0-1ubuntu3.1_arm64.deb` |
| `libglib-2.0.so.0` | `libglib2.0-0t64_2.80.0-6ubuntu3.10_arm64.deb` |
| `libpcre2-8.so.0` | `libpcre2-8-0_10.42-4ubuntu2.2_arm64.deb` |

本地保留的输入位于 `private/native-26B123/wifi`。获取上游归档时，可用 Ubuntu 的已验签索引核对归档版本及 SHA-256，再将依赖放到相应目录。构建入口离线核对上述仓内固定 SHA-256，并要求 `gpgv` 的有效签名指纹为 `CED62F17BB727A48FC50762E2A15898770574541`。`dpkg-source --require-valid-signature` 另行核对源码包。临时公钥环仅用于此次构建。

使用新的输出目录。可以用同版系统 Python 3.11 执行。

```sh
WIFI_INPUT=private/native-26B123/wifi
private/native-26B123/tools/python/bin/python3.11 -IB \
    tools/reproduce/wifi/build.py "$WIFI_INPUT" out/repro-native/wifi
```

入口将五件文件写入 `rec-wifi/`，并生成 `receipt.json` 记录输入摘要、工具链和输出摘要。构建缓存、中间对象和站点源文件投影保存在本次临时目录，退出时自动清理。只有在两个可执行文件的 AArch64 ELF 检查、三个脚本的语法检查，以及五个文件在 [组件清单](../../../manifests/native-components.json) 中的 SHA-256 核对全部通过后才发布目录。
