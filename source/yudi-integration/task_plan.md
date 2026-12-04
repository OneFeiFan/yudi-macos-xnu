# 开源资产整理计划

目标：把本项目（xnulinux 的 yudi/Adreno GPU 加速与显示通道）的自有代码与文档，整理成一个
干净、可直接公开的本地 git 仓库；**不推送**，由用户审阅后再决定是否建 GitHub 公共仓库。

范围（已由用户拍板）：只收自有代码+文档；许可按模块沿用上游（GPL-2.0-only / GPL-3.0 / MIT）；
署名沿用现有 git 身份。

## 阶段

### Phase 1 — 仓库骨架
- [x] 目录结构（host/ guest/ anland/ bench/ tools/ docs/ LICENSES/）
- [x] README、LICENSE（分模块）、MIT/GPL 全文、资产清单
- [x] git init 与首个提交
**Status:** complete

### Phase 2 — 导入宿主侧代码与工具
- [x] `host/vgpu_daemon/`：vgpu_daemon.c、xnudrm_proto.h、daemon_supervisor.sh、start_daemon2.sh、gpu_stat.sh、rebuild_daemon.sh
- [x] `host/virglrenderer/`：xnudrm_vkr_patch.py、build_virgl130.sh
- [x] `host/boot/`：fdt_patch.py、patch_boot_6g.py、patch_boot_8g.py、make_p3.sh、build_payload.sh、xnu6g.sh
- [x] `tools/`：cinject.sh、inject.sh、xnu-input.py、dns_start.sh、p2_host_up.sh、host_net_probe.sh、switch_apt_mirror.sh
- [x] 加 SPDX 头；密钥扫描；提交
**Status:** complete

### Phase 3 — 导入访客侧、跑分与 anland 桥
- [x] `bench/`：render-bench.c、vert.vert、frag.frag、build_render_bench.sh、跑分命令记录
- [x] `guest/`：bench.sh、guest 脚本
- [x] `anland/`：mac-anland-bridge.c、CMakeLists.txt、launch_bridge.sh、enter-anland-ns、run_session.sh、kill_session.sh
- [x] 密钥扫描；提交
**Status:** complete

### Phase 4 — 文档
- [x] `docs/ARCHITECTURE.md`（全链路）
- [x] `docs/SETUP.md`（复现步骤）
- [x] `docs/BENCHMARKS.md`（方法与结果）
- [x] `docs/ANLAND.md`（桥的设计与用法）
- [x] `docs/GPU-PLAN.md`（脱敏整理版）
- [x] 提交
**Status:** complete

### Phase 5 — 审计与交付
- [x] 密钥/个人信息扫描（令牌前缀、私钥、邮箱、序列号）
- [x] 许可证头检查（每个源文件有 SPDX）
- [x] 结构检查（无二进制/无专有物）
- [x] 最终报告，等用户审阅后再讨论 GitHub
**Status:** complete

### Phase 6 — macOS 27 系统盘工具链修复与并入
- [x] 修复 `04-verify.sh` 扇区比较、`MANIFEST.sha256` 换行、README/RUNBOOK 数字与脚本名
- [x] 修复 shebang、disk-prep 退出码、bv41 截断返回码、token 原子写
- [x] 并入 `macos27/`，补 SPDX（MIT），更新顶层 README / ASSETS
- [x] 语法检查 + `04-verify.sh` 实盘通过 + MANIFEST 自检 + 提交
**Status:** complete
