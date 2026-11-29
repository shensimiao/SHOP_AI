# 店脉插件移植包（Windows）

本包把「店脉」在用的 DSH 插件与 1688 自动化底座打包，便于迁移到另一台 Windows。

## 一、包含内容

```
workspace\
  pdd-plugin\            @local/pdd-aftersale-sync  售后对账/属性/退款清单面板
  pdd-cs-plugin\         @local/pdd-cs              拼多多客服面板
  pdd-login-plugin\      @local/pdd-login           扫码登录（二维码发微信）
  pdd-publish-plugin\    @local/pdd-publish         新商品发布
  wechat-plugin\         @local/wechat-channel      微信通道（收发店主指令）
  pdd_workbench\         1688/拼多多自动化引擎
    vendor\ext\1688caigou\   1688官方采购助手 1.2.3（免安装扩展）
install_plugins.ps1     一键安装脚本
start_edge.ps1          启动带调试端口和扩展的 Edge
requirements.txt        Python 依赖
README.md               本文件
```

**不包含**（需在新机器重新登录/生成）：

- 1688 / 拼多多 cookies、pdd_sessions
- `pdd_workbench\data`、`profiles`、`logs`、`output`
- 看板本身的业务数据（店铺/订单/商品库在 `shop dasd\data`）

## 二、前置条件

1. Windows 10/11；
2. 已安装 **DSH**，且使用 `desktop` profile（`%USERPROFILE%\.dsh\profiles\desktop`）；
3. **Python 3.10+**（`python` 在 PATH）；
4. **Microsoft Edge**（默认路径 `C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe`）；
5. 能登录 1688 买家账号、拼多多商家账号。

## 三、安装

把整个文件夹解压到任意位置，右键 PowerShell 运行：

```powershell
cd <解压目录>
powershell -ExecutionPolicy Bypass -File .\install_plugins.ps1
```

脚本会：

1. 把 `workspace\*` 复制到 `%USERPROFILE%\Documents\deepseek-harness\default-workspace`；
2. 备份并修改 DSH profile 的 `package.json`：
   - dependencies 增加 5 个 `link:` 本地插件；
   - bundles 增加 `@local/wechat-channel` 等 5 项；
3. 安装 Python 依赖（可加 `-SkipPip` 跳过）；
4. 打印下一步。

安装后重启 DSH（`dsh web` / 桌面端），插件面板才会加载。

## 四、启动 Edge 与 1688 扩展

```powershell
powershell -ExecutionPolicy Bypass -File .\start_edge.ps1
```

它会用独立 profile 启动 Edge：

- 调试端口 `9600`
- `--load-extension` 加载 `pdd_workbench\vendor\ext\1688caigou`（1688采购助手 1.2.3）
- 首次使用建议在 `edge://extensions` 打开「开发人员模式」，确认扩展已启用

> 若扩展没加载：打开 `edge://extensions` → 开发人员模式 → 加载解压缩的扩展 → 选 `pdd_workbench\vendor\ext\1688caigou`。

## 五、登录

1. **1688**：在刚启动的 Edge 里打开 `https://www.1688.com` 扫码登录；
2. **拼多多**：对 DSH 说「发码」，或运行：
   ```powershell
   python -m pdd_workbench.engine.login
   ```
   二维码会发到微信；扫码后 cookie 保存在 `pdd_workbench\data\cookies`。

## 六、验证

```powershell
# 1688 订单导出/状态
python -m pdd_workbench.engine.s1688_status --limit 5

# 选品（需要 1688 采购助手面板已登录）
python -m pdd_workbench.engine.s1688_selection --pages 1

# 看板本体（另装）
cd "C:\path\to\shop dasd"
python server.py
```

## 七、注意

- 本包**不含任何账号凭据**；换机必须重新扫码。
- 微信通道依赖本机微信桌面端已登录，且窗口标题匹配 `wechat-plugin` 的配置。
- 拼多多后台改价/铺货受平台风控限制，大批量操作建议分批次。
- 1688 采购助手版本若再更新，替换 `pdd_workbench\vendor\ext\1688caigou` 目录后，在 `edge://extensions` 点「重新加载」。

## 八、第三方 DSH 插件（可选）

本包只含**自研插件**。原机 profile 还使用了这些通用插件，换机后如也需要，请在目标 profile 按原版本安装：

| 包 | 版本 |
| --- | --- |
| `dsh-computer-use-win` | 0.6.3 |
| `dsh-guikit` | 0.6.2 |
| `dsh-mcp-connector` | 0.2.120 |
| `dsh-memory-evolve` | github:csyangwen/dsh-memory-evolve |
| `dshmarket` | ^1.73.15 |

## 九、客服自动回复（商品信息来自 1688 映射）

迁移后先生成映射表：

```powershell
python tools\build_cs_mapping.py
```

输出 `output\商品映射表.json`（PDD 商品ID → 1688 offer → 标题/价格/库存）。

插件 `@local/pdd-cs` 提供：

- `cs_auto_config`：`{enabled:true, autoSend:false}` 开启/关闭自动回复与自动发送；
- `cs_auto_reply`：读取会话最后一条消息或传入 `question`，按映射表找 1688 货源，用话术库生成回复；
- 退款/退货/地址/投诉/发票等意图只生成建议，不自动发送；同一问题 8 秒内不重复。

## 十、插件清单

| 包名 | 目录 | 作用 |
| --- | --- | --- |
| `@local/pdd-aftersale-sync` | pdd-plugin | 售后对账、退款清单、属性补齐、选品/铺货核对 |
| `@local/pdd-cs` | pdd-cs-plugin | 客服工作台面板 |
| `@local/pdd-login` | pdd-login-plugin | 拼多多扫码登录，二维码发微信 |
| `@local/pdd-publish` | pdd-publish-plugin | 拼多多商品发布 |
| `@local/wechat-channel` | wechat-plugin | 微信通道，接收店主指令/回执 |
