# 在电脑上生成 macOS 27.2 基础盘

构建脚本按仓库锁定的摘要从公开的 Tart OCI 仓库下载 66 个镜像层，然后解包和校验 GPT、APFS。只需指定缓存位置和输出位置。构建机可以用 Ubuntu 或 WSL2，不需要事先下载一整张 macOS 镜像。

## 1. 准备构建环境

在电脑上预留约 130 GB。下载缓存与输出在同一卷时实测峰值约 115 GB。用 WSL2 时建议把工作区和缓存放在 WSL 的 Linux 文件系统，并确认 Windows 上承载 WSL 虚拟磁盘的物理分区也有足够空间。

```sh
sudo apt update
sudo apt install git build-essential gdisk liblz4-dev python3-venv
git clone https://github.com/OneFeiFan/yudi-macos-xnu.git
cd yudi-macos-xnu
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install dissect.hypervisor
```

从 ORAS 官方发行页安装 Linux 版本，按电脑架构选择 `amd64` 或 `arm64`，让 `oras version` 在同一个终端可用。 [ORAS 安装说明](https://oras.land/docs/installation/)

## 2. 执行仓库里的构建脚本

```sh
build_dir="$HOME/yudi-build"
mkdir -p "$build_dir"
python3 tools/build.py image --download \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
```

`--inputs` 是下载缓存目录。脚本会创建它，复用已有且校验通过的层。`--output` 必须是一个尚不存在的目录，它的父目录必须已存在。下载中断后可以继续用原缓存和新输出目录。如果某一个缓存层校验失败，移开报错指明的那个文件，再执行同一命令。

构建成功时会打印 `Verified GPT/APFS base disk`，输出为 `$HOME/yudi-build/base-26B123/disk.raw`，逻辑大小为 50 GB。可以在电脑上记下摘要，供复制后核对。

```sh
sha256sum "$HOME/yudi-build/base-26B123/disk.raw"
```

已有全部 66 层并且只想核对缓存时，使用 `python3 tools/build.py image --check-only --inputs "$build_dir/cache" --output "$build_dir/check-26B123"`。缓存的下载摘要和大小由仓库锁定。 [固定镜像来源](../vendor/macos27/NOTICE)

## 3. 接到平板启动流程

`disk.raw` 是基础盘。接下来按安装手册把对应的访客组件装到一份工作盘，再和 yudi 专用 Android FKI 内核及启动包一起准备。 [平板安装手册](INSTALL.md)

公开仓库的标准 GitHub Actions 构建 Anland APK 和公开组件。标准托管 runner 的磁盘小于这张基础盘。已有专用 Linux 自托管 runner 时，可以在配置该 runner 的私有仓库副本手动执行 `Build macOS base disk on a self-hosted runner`，填入该机器上的缓存和输出绝对路径。成品留在该机器。 [GitHub runner 规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
