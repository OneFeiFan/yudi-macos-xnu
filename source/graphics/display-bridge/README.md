# 共享显示桥

`XnuDisplay` 把合成画面写入共享 DMA-BUF。显示桥等上一笔 GPU 读取结束，再取最新通过校验的共享帧。Turnip 用一次 Vulkan blit 完成缩放和颜色通道转换，Anland 收到完成栅栏后上屏。启动器的第二个位置参数只为兼容旧版保留。

- 首帧到来前，桥只清空尚未初始化的 Android 缓冲，并定期回应消费者。此时 `source=waiting` 属于预期行为。没有共享帧时不会再显示旧启动帧缓冲。
- 共享池暂停时，桥释放正在读取的槽位，等一秒再请求恢复。重连会重新导入 Android 缓冲，同一帧也会重画。提交失败的帧不计入已显示帧。
- `snapshot`、`host_uploads` 和 CSV 中的 `upload_total` 保留为兼容字段，固定为零。构建脚本检查桌面二进制是否又引入整帧读取或上传函数。验收时看 `presented` 增长、CSV 新帧的 `shared,1,0` 和实际画面。这里的单拷贝指最终呈现阶段。

运行 `python3 -B -m unittest discover -s tests -p test_display_bridge.py` 可在 Linux 上模拟首次呈现、帧号回绕、重连、提交失败和重新获取共享帧。用例不访问平板。只有独立的 vGPU 守护进程需要 IOSurface 诊断写图功能。
