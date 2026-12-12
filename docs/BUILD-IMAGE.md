# 在电脑上生成 macOS 27.2 基础盘

> **基础盘的验收范围**　展开 Preboot 中的 Cryptex 可以准备好文件，但登录程序还需要在启动时找到其中的系统库。详见[冷备份实测结果](CI-20261212.md#独立盘首次启动)。本轮没有重新下载完整镜像，也未验证新生成基础盘的首次桌面。

已有冷备份时请跳过本页。使用 [Actions 安装包和备份恢复步骤](DEVICE-KIT.md)，不会拉取 Tart 镜像层。

原始镜像是 Cirrus Labs 发布的公开 Tart 镜像 `ghcr.io/cirruslabs/macos-golden-gate-vanilla:27.2`，对应 macOS 构建号 `26B123`。它在上游以 OCI 镜像层提供。Linux 或 WSL2 可直接按下面的步骤下载固定的 66 层，再把它们转换成 `disk.raw`。 [上游镜像下载页](https://github.com/cirruslabs/macos-image-templates/pkgs/container/macos-golden-gate-vanilla)

## 1. 准备构建环境

在电脑上预留约 130 GB。下载缓存与输出在同一卷时实测峰值约 115 GB。用 WSL2 时建议把工作区和缓存放在 WSL 的 Linux 文件系统，并确认 Windows 上承载 WSL 虚拟磁盘的物理分区也有足够空间。

```sh
sudo apt update
sudo apt install git build-essential gdisk liblz4-dev python3-venv
git clone --branch codex/yudi-upstream-20261212 https://github.com/OneFeiFan/yudi-macos-xnu.git
cd yudi-macos-xnu
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install dissect.hypervisor
```

从 ORAS 官方发行页安装 Linux 版本，按电脑架构选择 `amd64` 或 `arm64`，让 `oras version` 在同一个终端可用。 [ORAS 安装说明](https://oras.land/docs/installation/)

## 2. 下载原始镜像

在上一节的仓库根目录执行。这个命令只下载和校验，下载中断后可用同一条命令继续。

```sh
build_dir="$HOME/yudi-build"
mkdir -p "$build_dir"
python3 tools/build.py image --download --check-only \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
```

镜像层保存在 `$HOME/yudi-build/cache/layers/`，合计约 29.93 GB。`--check-only` 不生成输出盘，但工具仍会预检后续装配所需的空间。下载成功时会显示 `Input check passed: 66 layers matched size and SHA-256`。脚本使用已锁定的每层摘要，避免镜像标签更新改变这次的输入。 [固定镜像来源](../vendor/macos27/NOTICE)

## 3. 从下载缓存生成基础盘

下载完成后，在相同终端运行：

```sh
python3 tools/build.py image \
  --inputs "$build_dir/cache" \
  --output "$build_dir/base-26B123"
sha256sum "$build_dir/base-26B123/disk.raw"
```

`--inputs` 指向上一节的缓存。`--output` 是新目录，父目录必须已存在。如果想一步完成下载和转换，把 `--download` 加到本节的构建命令。脚本会复用已有且校验通过的层。某一缓存层校验失败时，先移开报错指定的文件，再运行下载命令。

看到 `Verified GPT/APFS base disk` 后，就可以在 `$HOME/yudi-build/base-26B123/disk.raw` 找到约 50 GB 的基础盘。项目目前没有可直接下载的 yudi `disk.raw`，上游提供的是 Tart 镜像。

## 4. 接到平板启动流程

`disk.raw` 是基础盘。接下来按安装手册把对应的访客组件装到一份工作盘，再和 yudi 专用 Android FKI 内核及启动包一起准备。 [平板安装手册](INSTALL.md)

公开仓库的自动构建面向组件。标准托管 runner 的磁盘小于这张基础盘。已有专用 Linux 自托管 runner 时，可以在配置该 runner 的私有仓库副本手动执行 `Build macOS base disk on a self-hosted runner`，填入该机器上的缓存和输出绝对路径。成品留在该机器。 [GitHub runner 规格](https://docs.github.com/en/actions/reference/runners/github-hosted-runners)
