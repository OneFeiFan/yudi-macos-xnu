# guest

访客（macOS）内使用的脚本（MIT）：

- `bench.sh` — 终端跑分：设备信息 + `venus-compute` 五轮计时 + 内存状态
- `examples/vk-test.txt` — 手动验证 Venus ICD 的命令
- `examples/mem-check.txt` — 内存检查（`hw.memsize`、`vm_stat`）

前置条件：访客内已有 `venus-compute` 与 `compute.spv`（位于 `/var/tmp/p2`），
并通过容器 HTTP 服务或控制台注入运行。
