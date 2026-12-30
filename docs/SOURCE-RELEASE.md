# 阶段源码归档与恢复

原生组件的构建和验收以 [REC-AI-GUIDE.md](REC-AI-GUIDE.md) 为准。源码清单在 [source-inputs.json](../manifests/source-inputs.json)，二进制核对值在 [native-components.json](../manifests/native-components.json)。源码和私有构建输入分开保管。导出后先检查文件清单和摘要，再用固定输入在新目录装配并对照 NATIVE-INPUT.json。可恢复的历史记录不属于当前的安装候选。

## 何时归档

正式里程碑交付、准备发布或明确要求交付时，集中核对下列材料。日常修复按[日常排障](REC-AI-GUIDE.md#日常排障)处理。单项验证、失败、暂停和交接只保留必要的改动、证据与恢复信息。已有备份覆盖本次风险时直接复用。唯一数据或故障现场有丢失风险时立即保全。

## 历史版本的归档记录

下文保留旧版本的配套和恢复说明。旧显卡、启动及发布工作流已撤出当前源码，请勿对当前工作区执行历史操作。

旧版曾在每轮结束时分别留下可公开的源码、与实测对应的组件清单，以及仅供本机恢复的历史。把新设备需要的步骤写进构建和安装说明。已有工作盘上能运行，只能说明该组合在原环境中可用。

## 发布前检查

每个已验收的成果在[实测与复现索引](REPRODUCIBLE-RESULTS.md)中保留可检出的提交、实测组件、依赖、命令、通过条件和已知限制。实机结果、离线检查和待验候选分开写。核对远端提交、导出归档和构建记录之后再标为已交付。

1. 用 `git status --short -uall` 和 `git status --ignored --short` 盘点新文件。把手工拷贝过的头文件、生成器、补丁、构建参数、安装和验收脚本一并检查。自有源码和改动统一在主仓维护，外部改动以固定版本和可重放补丁收录。未验证试验记录起点与校验值，现场资料存入不公开的归档。
2. 在 [关键输入清单](../manifests/source-inputs.json) 中登记新增入口。外部依赖注明来源、许可、版本、校验值和获得方式。不能分发的材料单列，说明缺少它会阻止哪一步。独立维护的 Android 内核由[内核仓库](KERNEL.md)提供。
3. 记录实际装载的宿主、访客插件、KC 与配套模块版本，保存每项摘要、构建来源、默认安装器的选择及恢复条件。用[实测记录](VALIDATION.md)区分编译成功、实机通过、性能收益和未验范围。若合并后重新构建，先与实测组件核对再标记。
4. 在本地提交要交付的文件，从干净提交导出。从空目录验证源码构建，再按改动范围验证安装或升级。确认归档不含本机数据，许可证及上游声明齐全，最后才发布。

## 从导出包构建

在仓库根目录用 Linux 或 WSL 运行。需要 Git、Python 3、GNU tar、ARM64 交叉编译器和 liblz4，Ubuntu 的相关包为 `gcc-aarch64-linux-gnu`、`liblz4-1`。

~~~sh
set -eu
work=$(mktemp -d)
python3 -B tools/export-source.py "$work/source"
(cd "$work/source" && sha256sum -c SHA256SUMS)
mkdir "$work/check"
tar -xzf "$work/source/yudi-source.tar.gz" -C "$work/check"
(
  cd "$work/check"
  python3 -B tools/build.py verify
  python3 -B tools/gpu-b13/verify-inputs.py  # 在对应 B13 版本执行
  python3 -B -m unittest discover -s tests -p 'test_source_snapshot.py' -v
  python3 -B tools/build.py components --output "$work/out"
)
printf '导出和构建目录 %s\n' "$work"
~~~

[组件工作流](../.github/workflows/ci.yml)从解包的源码执行检查与构建。下载 `yudi-source` 后可从校验步骤开始，`source.json` 记录提交、源码树及每个文件的 SHA-256 和可执行位。`yudi-open-components` 单独提供 Magisk 模块和 Anland 守护进程。

导出器逐项比对 Git 树与归档，拦截遗漏的已登记输入、未提交改动、源码目录中的被忽略文件和部分私有材料。对清单 `complete_trees` 下的目录还会反向核对，新增文件和头文件必须同时登记。由补丁生成的文件要记录补丁和生成后摘要，例如 `xr-clock-probe.h` 来自 `tools/gpu-b13/instrumented.patch`，由 `overlay.json` 校验。导出器无法识别登记前已经漏掉的外部依赖，也不能替代发布前的人工审阅。工作区检查要在开发机执行，云端检出看不到本地文件。

## B13 候选

请从[直接渲染构建说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/docs/GPU-B13.md)选择普通或诊断源码。两端使用同一提交、同一种模式。保留 A5 对照，不沿用其插件或宿主摘要。[B13 交付清单](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/docs/B13-DELIVERY.md)说明可选套件、首装、升级与验收依赖。请从干净导出运行 `python3 -B -m unittest discover -s tests -p 'test_b13_delivery.py'`。回环测试需要 Ruby，缺少时会标记为跳过。使用 `python3 -B -m unittest discover -s tests -p test_b13_helpers.py` 验证采样、视频回执、工具包和传输。Android 和 macOS 原生构建分别由 B13 工作流的 Linux 和 macOS 作业负责。

## A5 的边界

- [A5 实测清单](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/manifests/host-m2v-a5-20261219.json)对应试验工作盘。[直接通信工作流](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/.github/workflows/m2v-ring-probes.yml)需单独手动运行，同一提交构建 arm64e Metal 插件和 ARM64 宿主。[访客内核工作流](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/.github/workflows/hosted-kernel.yml)另行处理八个驱动和 KC。详见[构建说明](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/docs/BUILD-RUNTIME.md)。
- [默认安装套件](https://github.com/OneFeiFan/yudi-macos-xnu/blob/be90c1b58316bc69a10f0e45b5b19731025ee909/.github/workflows/install-kit.yml)仍选择原来的图形组件。当前源码包不能证明在空白设备上可自动安装 A5。默认安装器接入、采样工具、自动播放程序和完整压力编排仍需补齐。原始磁盘、设备身份、固件、SDK 和测试现场均不随源码分发。

## 私有恢复演练

以下命令只备份 HEAD 与本地分支的已提交历史。未提交文件、其他仓库、stash、测试证据及专用部署包需另存。私有备份不随源码发布。历史不全时应先补齐，随后在空仓库导入，核对树和对象完整性。

~~~sh
set -eu
test "$(git rev-parse --is-shallow-repository)" = false
save=$(mktemp -d)
git bundle create "$save/history.bundle" HEAD --branches
git init -q --bare "$save/check.git"
git -C "$save/check.git" fetch -q "$save/history.bundle" HEAD:refs/heads/checked-head 'refs/heads/*:refs/heads/*'
git -C "$save/check.git" symbolic-ref HEAD refs/heads/checked-head
git -C "$save/check.git" fsck --full --no-dangling
test "$(git rev-parse HEAD)" = "$(git -C "$save/check.git" rev-parse HEAD)"
test "$(git rev-parse 'HEAD^{tree}')" = "$(git -C "$save/check.git" rev-parse 'HEAD^{tree}')"
printf '私有备份目录 %s\n' "$save"
~~~

将验证过的文件保存到独立存储，记录校验值和恢复起点。不要把备份目录整体加入 Git。
