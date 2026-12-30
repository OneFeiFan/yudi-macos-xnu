# Safari 图形压力页

此页只负责浏览器负载。把本目录放在运行 Safari 的同一台机器上。测试访客时，在访客内进入本目录，使用 Python 3 仅向本机提供静态文件。

```sh
python3 -m http.server 18891 --bind 127.0.0.1 --directory .
```

在 Safari 地址栏按需打开下列地址。每次打开会立即开始一轮，计时结束后画面停在最后一帧。点 **Stop** 可提前结束，关闭服务按 Ctrl+C。

| 阶段 | 地址 |
| --- | --- |
| 解锁前，240 秒 | `http://127.0.0.1:18891/stress.html?seconds=240&load=150&seed=20261202` |
| 解锁后，90 秒 | `http://127.0.0.1:18891/stress.html?seconds=90&load=150&seed=20261202` |

两个地址默认启用 WebGL。前 10% 时间绘制两层 Canvas，随后加入第三层和 DOM 变换，到 25% 时开始逐帧绘制 WebGL。因此正常情况下 240 秒这轮的 WebGL 计数约在第 60 秒开始增加，90 秒这轮约在第 22.5 秒开始增加。

## 读取结果

查看页面左上角的状态、Frames 和 WebGL，或在 Safari 网页检查器的控制台读取当前标签页的结果。

```js
window.__YUDI_STRESS__.snapshot()
```

确认 `state` 为 `completed`、`gl` 为 `ready`、`errors` 为 0，且 `frames` 和 `gl_frames` 都有增长。记录窗口大小、`hidden_s` 及各阶段计数。页面计数只反映浏览器绘制工作，实际出帧、窗口交互、视频与锁屏恢复需要单独检查。

示例不上传统计。原页支持通过可选的 `beacon` 向同源 HTTP(S) 地址回传结果。静态服务没有接收接口，使用以上地址即可。

## 来源

从 2026-12-12 的开发测试留档恢复了 `browser.html`，仅更名为 `stress.html`。两份留档内容一致，与当时回环服务记录的 SHA-256 一致。

```text
869685f73c72d0b125e321406ba958d67b159ae1977e1ffbb093adbcf9e4aff5
```

A5 启动记录中的负载、种子和时长与上表相符。未取得 A5 当时实际提供的页面摘要，无法确认两者逐字节一致。另有[组合验收工具](../accept/README.md)提供本机回执与停止控制。
