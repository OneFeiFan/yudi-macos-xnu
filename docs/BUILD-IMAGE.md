# 在电脑上制作 macOS 27.2 基础盘

已有 26B123 冷备份，直接[从备份安装](INSTALL.md#从已有冷备份恢复工作盘)。本页仅适用于没有系统盘的用户。

| 项目 | 说明 |
| --- | --- |
| 来源 | [Cirrus Labs 的 Tart 镜像](https://github.com/cirruslabs/macos-image-templates/pkgs/container/macos-golden-gate-vanilla) `ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2` |
| 下载 | 66 层，约 29.93 GB。工具按[锁定的来源和摘要](../vendor/macos27/NOTICE)逐层校验 |
| 电脑空间 | 同卷实测峰值约 115 GB，建议留 130 GB。WSL2 还要检查承载虚拟磁盘的 Windows 分区 |
| 输出 | `~/yudi-build/base-26B123/disk.raw`，约 50 GB |

> [!NOTE]
> GitHub Actions 提供运行组件。系统盘在本地制作，仓库不分发 macOS 镜像。新制盘通过结构检查后仍需实机验证首次登录。[已验证的冷备份启动记录](CI-20261212.md#独立盘首次启动)

## 1. 准备构建环境

在 Linux 或 WSL2 的 Linux 目录中操作。安装 [ORAS](https://oras.land/docs/installation/)，确认在同一终端可运行 `oras version`。以下以 Ubuntu 为例。

```sh
sudo apt update
sudo apt install git build-essential gdisk liblz4-dev python3-venv
git clone --branch main https://github.com/OneFeiFan/yudi-macos-xnu.git
cd yudi-macos-xnu
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install dissect.hypervisor
```

## 2. 下载并校验

在仓库根目录执行以下命令。中断后可重复执行，已校验的层会直接复用。

```sh
build_dir="$HOME/yudi-build"
mkdir -p "$build_dir"
python3 tools/build.py image --download --check-only \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
```

看到 `Input check passed: 66 layers matched size and SHA-256` 后继续。缓存位于 `$build_dir/cache/layers/`。若有一层校验失败，只移开报错指明的文件再重试。

## 3. 生成基础盘并安装

在同一终端执行。输出目录应尚不存在。

```sh
python3 tools/build.py image \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
sha256sum "$build_dir/base-26B123/disk.raw"
```

看到 `Verified GPT/APFS base disk` 后保存摘要。回到解压的安装包目录，按[预检并安装](INSTALL.md#预检并安装)继续。新终端请先设置 `disk="$HOME/yudi-build/base-26B123/disk.raw"`。

<details>
<summary>使用自托管的 GitHub Actions 运行器制盘</summary>

[标准托管运行器](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)的空间不足。已有专用 Linux 运行器时，可在私有仓库副本中手动执行 **Build macOS base disk on a self-hosted runner**，填写运行器上的缓存和输出绝对路径。成品留在该机器。

</details>
