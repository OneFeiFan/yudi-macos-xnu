# 独立桌面的恢复入口

**本页记录旧版 `e7f4e3b6` 配 `2150dc81` 的维护流程。** 旧菜单可能显示一个无法通过启动检查的版本，请勿点击“恢复上一启动项”。本机升级至[独立桌面 6e4ab088](REC-JOINT-HOME.md)时已完成隔离。新版退回请按新版文档配对恢复，无需重复隔离。

## 为什么不能直接恢复

[实装版本](REC-JOINT-DAY.md)启动后，早前的两次宿主内存耗尽未在这次桌面观察期内再现。问题留在选择历史里。记录从 `e7f4e3b6` 指向 `51197fc4`，再到 `b547db48`。中间包读取内核参数失败。最后一项只随原橙狐 `5ac36f4c` 验证过。恢复启动器和恢复橙狐必须成对完成。

维护脚本只处理这台 yudi 的 A 槽、这三份完整启动器摘要和上述两条记录。不要将它套用于首次安装、其他升级历史或其他设备。

## 在电脑上生成

从主仓根目录执行。输入是保留的合装目录，目标须为 `out/` 下的新目录。脚本核对橙狐、运行归档、启动项、选择器和 Finder 原始包。生成过程不接触设备。

~~~sh
python3 -IB tools/boot-menu/joint-day/rescue/bundle.py \
  out/rec-joint-day-1228/session out/day-service
(cd out/day-service && sha256sum --strict -c SHA256SUMS)
~~~

| 输出 | 用途 |
| --- | --- |
| `service.json`、`SHA256SUMS` | 记录配套身份、未部署状态和文件摘要。Boot 须另在设备验证。 |
| `checks/history.sh` | 检查或隔离有问题的上一项。保留原记录、现用启动项、工作盘和分区。 |
| `checks/ram.sh` | [启动内存提示](REC-RAM-PROFILE.md)，只读。 |
| `finder/Yudi-Exchange.zip` | [收件确认改进](REC-TRANSFER-CONTINUITY.md)，独立候选。 |
| `next-rec/` | 供后续重建橙狐和配套安装器。禁止覆盖现有封包中的单个文件。 |

维护目录不能直接刷入。旧目录里的独立头文件只覆盖基础菜单，缺少文件选择器。请用[完整合装入口](REC-JOINT-HOME.md)从原始菜单重建，禁止直接复用旧头文件。下一版菜单和选择器按完整摘要拒绝 `710b9aac`、`ca5ff38e`、`ecafab15` 和 `51197fc4`。保留针对第一种历史的[原有恢复条件](REC-RESTORE-SAFETY.md)。[GPU 预分配实验](REC-HEADROOM.md)不在维护包中。

## 维护窗口

1. 先保留当前启动项、选择历史、原橙狐分区和对应的两套运行包。等待访客正常退出。确认工作盘释放、模块卸载、无待启动或升级请求。此时才可在已解密的橙狐或已启动完成的 Android 上运行 `sh checks/history.sh check`。缺少锁、机型不符、文件异常或仍在使用时会拒绝操作。
2. 仅当返回 `state=exposed` 且确需隔离时，运行 `sh checks/history.sh isolate`。它在选择锁内将原记录改名暂存，保留 `active.conf`。再次检查应看到 `state=isolated`。正常使用到这里结束。同步失败或过程被打断时先检查状态，不自行挪动目录。
3. 仅当决定整套恢复且已回到 Android 时，才对 `isolated` 执行 `sh checks/history.sh prepare-b547`。程序校验 A 槽 Boot 和橙狐、旧镜像备份、两版启动自检、工作盘标识、图形配置、系统版本及访客配套。成功后 `state=prepared` 表示可以直接恢复至 `b547db48`，当前项仍为 `e7f4e3b6`。
4. 此时用原配套 `prepared/select-kit.sh restore` 加 `service.json` 中的完整 `launcher` 摘要执行一次恢复。确认选择记录为 `b547db48` 后，使用原合装的 `recovery-a.sh restore-5ac36f4c` 恢复原分区并校验全量读回。两项都匹配后才可启动访客。任何校验不通过，停留在 Android 并保留现场。**隔离后不要再执行原先的两次恢复。**

## 离线证据

- `python3 -IB tests/test_rec_joint_rescue.py -v` 编译菜单判断逻辑，检查旧滑动确认、近似摘要、四个问题版本和正常恢复。
- `python3 -IB tests/test_rec_joint_rescue_live.py` 需要 Linux、bubblewrap、C++ 编译器和保留的 `session`、`reclaim/prepared`、旧运行包及原橙狐镜像。在隔离环境用普通文件代替分区，用模拟属性代替设备。复现原菜单误指，再验证锁竞争、忙碌、记录变化和缺少备份时拒绝操作，最后直接切到旧配套。失败启动器只作为数据读取，测试工作盘未改变。
- 还需在自然停机窗口验证真实文件权限、目录同步、旧菜单隔离状态以及重启后的选择记录。演练没有写入实机分区。
