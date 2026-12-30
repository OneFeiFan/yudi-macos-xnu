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

组装在 Linux 或 WSL2 中运行。分层也可以先用 Windows 上的 Python 3.10 或更新版本下载。使用原 `image --download` 入口时安装 [ORAS](https://oras.land/docs/installation/)。以下以 Ubuntu 为例。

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

在仓库根目录用[分层下载器](../tools/fetch_macos_layers.py)下载。默认直接从 GHCR 获取公开镜像层。

```sh
build_dir="$HOME/yudi-build"
mkdir -p "$build_dir"
python3 -IB tools/fetch_macos_layers.py --inputs "$build_dir/cache" --jobs 5
```

直连慢时，在同一缓存改用 `--source nju`，对应[南京大学 GHCR 镜像](https://doc.nju.edu.cn/books/e1654/page/ghcr)。中断后重新运行会按 HTTP Range 继续已有的 `.part`。每层完成后先校验锁定尺寸和摘要，再生成 `.bin`。`Verified 66 public layers` 表示下载完成。若有一层摘要错误，移开日志指明的文件再重试。同一缓存只启动一个下载器，`--jobs` 指定并行层数。

Windows 下载时将 `--inputs` 设为缓存目录。组装时使用该目录的 WSL 路径，例如 Windows 的 `D:\yudi-cache` 在 WSL 为 `/mnt/d/yudi-cache`。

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
