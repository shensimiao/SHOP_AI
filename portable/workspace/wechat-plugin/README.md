# 微信通道插件（@local/wechat-channel）

把「微信消息通道」封装成常驻 Harness 插件：监控随插件激活而启动，
会话里能看到消息、能直接回复，Agent 也能通过工具收发。

## 能力

| 入口 | 说明 |
|---|---|
| 会话底栏面板 | 状态灯、最近消息、输入框直接回复（每 4 秒刷新） |
| `wechat_inbox` 工具 | 读最近收到的消息 |
| `wechat_send` 工具 | 向店主回复一条 |
| `wechat_status` 工具 | 监控是否在跑、窗口是否可见、上次轮询时间 |
| `GET  /wechat-channel/state` | 面板用，返回状态 + 最近 30 条 |
| `POST /wechat-channel/send` | `{"text":"..."}` |

## 架构

```
DSH Host 插件 (index.js)
   ├── 托管子进程  python -m pdd_workbench.wechat.bridge
   │        ├── 每 6 秒 OCR 微信窗口（本地 ONNX，不联网不花钱）
   │        ├── stdout ← NDJSON 事件（poll / message）
   │        └── stdin  ← 不接管道（见下）
   └── 命令走文件信箱  pdd_workbench/data/wechat/cmd.jsonl
```

## 三个必须知道的坑

**1. 子进程的 stdin 绝对不能接管道。**
Windows 上给 Node spawn 的子进程接一个管道 stdin，再在 Python 后台线程里
阻塞读，会把主线程的 onnxruntime 推理卡死——实测 `analyze()` 30 秒不返回。
改成 `stdio: ['ignore','pipe','pipe']` 后同样的调用 2.4 秒完成。
命令因此改走 `cmd.jsonl`，桥接进程每次循环读增量。

**2. 收发方向不能靠文字 x 坐标判断。**
自己发的长消息会折行，折行后气泡向左撑开，起点 x≈439，和对方消息的
x≈387 几乎重合。正确判据是**左侧头像**：对方消息固定有头像（x 325–356
区域非白像素 >12%），自己的没有。辅助判据是「最近发送记录」——
注意用子串而不是前缀，折行尾句的前缀和原消息完全不同。

**3. 微信 4.x 是 Qt 自绘窗口。**
class `Qt51514QWindowIcon`，内容在 `MMUIRenderSubWindowHW`，UIA 树里
只有一个空 Pane。所以只能截图 + OCR，且必须用 `PrintWindow(...,2)`
（PW_RENDERFULLCONTENT），否则 Qt 窗口截出来是黑的。

## 配置

`cordis.patch.yml` 里可改：

- `projectDir`：工作区根目录（必须包含 `pdd_workbench` 这一层）
- `target`：联系人名，默认 `God of Cat`
- `pollIntervalSec`：轮询间隔，默认 6
- `routePath`：HTTP 路由前缀

## 更新日志

### v1.1.0（2026-11-14）

窗口尺寸相关的一批硬编码坐标改为自适应，修掉两个「看起来在跑、实际收不到」的故障：

1. **监控读不到新消息**：`monitor.analyze()` 把聊天区 y 上限写死 486（按 906×650
   的窗口量的）。窗口放大到 1103×815 后，新消息落在 486 以下，轮询照常跑、
   状态照常 `window=true`，但永远看不见——店主发的指令 1.5 小时后才被收到。
   现在 `conv_bottom = 窗口高 - 165`。
2. **发送粘贴到聊天区**：`channel.send()` 的输入框 (560,545)、发送按钮
   (806,586,890,622)、聊天区 (305,70,896,485) 全是固定值，窗口一变就点偏，
   表现为 `sent=false` 但没有任何报错。现在统一走 `_geom(hwnd)`：左侧会话栏
   固定 305px，纵向以窗口底边为基准等比换算。

排查提示：微信 4.x 会同时存在多个标题为「微信」的可见窗口（独立窗口），
`find_window()` 按面积排序可能挑错，诊断时用 `read_chat_list()` 看 header
是不是目标联系人。

## 限制

- 微信窗口必须开着（最小化到托盘时截不到图，状态会显示窗口不可见）
- 发送要求当前打开的会话正好是目标联系人，否则拒绝发送，避免发错人
- 只识别文本消息，图片/文件/语音不解析
