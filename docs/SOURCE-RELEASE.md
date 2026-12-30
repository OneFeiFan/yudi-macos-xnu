# 源码交付与恢复

日常开发遵循[当前架构与增量检查](CURRENT.md)。同步源码前核对实际要同步的各提交、依赖和公开边界。正式里程碑交付、准备发布或明确要求交付时再做下列完整检查。

## 发布前检查

1. 核对暂存、未暂存、未跟踪、忽略项及仓外构建输入。将必要源码、补丁、生成器、工具链版本、构建参数、安装升级及验收脚本纳入[源码清单](../manifests/source-inputs.json)。核实依赖来源、许可和获得方式。工作盘、SDK、固件、配对资料、私有日志及不可分发输入留在本地。
2. 按[内核与恢复环境配套](KERNEL.md)依次固定内核、主仓及橙狐版本。用独立工作区的实物与实装记录核实摘要、启动器选择和恢复条件。保存未验证改动，提交、推送与发布分别遵守当前授权。
3. 在[复现索引](REPRODUCIBLE-RESULTS.md)记录版本、命令、通过条件、证据及限制。区分源码可编译、重建内容匹配、实机通过和已公开。确认远端提交及工作流结果后再标记交付。

## 从导出包构建

主仓及配套仓已具备相应的本地提交时，先运行三仓预检。使用干净检出导出，避免覆盖正在开发的工作区。

~~~sh
set -eu
python3 -IB tools/verify.py release
work=$(mktemp -d)
python3 -IB tools/export-source.py "$work/source"
(cd "$work/source" && sha256sum -c SHA256SUMS)
mkdir "$work/check"
tar -xzf "$work/source/yudi-source.tar.gz" -C "$work/check"
printf '干净源码目录 %s\n' "$work/check"
~~~

导出器检查文件集合、内容和可执行位。再从解包目录按[原生构建指南](REC-AI-GUIDE.md)选择受影响的构建入口，使用声明的独立输入和空输出目录。按[实机验收](VALIDATION.md)核对变更涉及的安装、升级或恢复行为。当前 [CI](../.github/workflows/ci.yml) 的导出、语法和组件检查不能证明整套系统已独立重建。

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
