# 店脉 ShopPulse · 多平台店铺看板

一个**纯本地、免安装、免登录**的店铺看板：统一维护抖店 / 拼多多 / 淘宝 / 虾皮（待定）的店铺资料、商品库、1688 与本地货源，并把拼多多 / 淘宝的订单与售后同步到一个页面（拼多多支持 Excel / CSV 导入）。

> 看板数据存在浏览器 localStorage；订单同步数据与平台凭证存在本机 `data/` 目录。不联网、不上传第三方。

![看板预览](assets/preview.png)

## 快速开始

**桌面客户端（推荐）：双击 `店脉看板.lnk`**（或 `启动客户端.bat`）。用 `pythonw` + WebView2 打开原生窗口，自动启动本地服务，关闭窗口即停止服务。

**浏览器方式：双击 `启动看板.bat`**（用 Python 起本地服务并打开浏览器）。

也可以直接双击 `index.html`：店铺 / 商品 / 看板功能完整可用，但「订单售后 / 集成中心」需要本地服务。

首次打开会自动写入演示数据（6 家店铺、14 个商品、3 个模拟同步账号）。在「数据管理」里可以一键清空或恢复示例。

## 桌面客户端

![桌面客户端](assets/preview-client.png)

- 入口：`店脉看板.lnk` → `pythonw desktop.py`；快捷方式已带图标，没有控制台黑框。
- 原生窗口：pywebview + Edge WebView2，尺寸 1480×940，可缩放。
- 服务：客户端启动时自动拉起 `server.py`（127.0.0.1:8787），数据在程序目录 `data/`。
- **集成中心**：把 DSH 的插件能力接进客户端——
  - 微信通道状态、一键发微信；
  - 拼多多扫码登录（完整二维码校验后发微信，扫码自动保存 cookie）；
  - 拼多多订单同步（复用 `pdd_workbench` 抓单，约 2–3 分钟）；
  - 共享商品库（服务端商品库自动合并，换浏览器/清缓存不丢）。
- 这些能力直接复用 `C:\Users\z1137\Documents\deepseek-harness\default-workspace\pdd_workbench`，与 DSH 共用同一份登录态和订单缓存，不复制凭证。
- 打包 exe：运行 `build_desktop.ps1`（PyInstaller）。注意本机启用了 Application Control，会拦截新生成的未签名 exe；这类机器直接用上面的快捷方式即可。

## 授权与商业化

![授权页](assets/preview-license.png)

- 首次启动自动进入 **14 天试用**；「授权」页显示套餐、到期时间、机器码。
- 授权码为 Ed25519 签名的离线码，格式 `SP-...`，绑定机器码，到期后需续期。
- 发行方签发：

```powershell
python license_tool.py issue --plan pro --days 365
python license_tool.py batch --file customers.csv      # 批量：name,machine,plan,days
python license_tool.py list                            # 已签发
python license_tool.py revoke --id SP-XXXXXXXXXX       # 吊销
```

- 试用/授权剩余 ≤7 天时，总览顶部会出现提醒横幅，直达授权页续费。
- 「授权」页底部有本机运营概览：订单、售后、店铺、商品、成员、备份、套餐、版本。

- `data/license_private.pem` 是签发私钥，**不要随安装包发布**；安装包只带 `data/license_public.pem`。
- 套餐：试用版 / 基础版 ¥399 / 专业版 ¥1,299 / 旗舰版 ¥3,999（年付）。
- 商业化路线图见 [docs/商业化路线图.md](docs/商业化路线图.md)，交付验收见 [docs/交付验收.md](docs/交付验收.md)。

## 团队与权限

- 首次启动自动创建老板账号：**admin / admin123**（登录后请在「团队」改密码）。
- 角色：老板（全部）、管理员（成员+数据）、运营（数据读写）、只读（仅查看）。
- 「团队」页可添加/删除成员、切换登录保护、查看最近操作日志。
- 登录保护默认关闭（本机直接打开）；老板可在「团队」开启，开启后打开看板需登录。
- 密码使用 PBKDF2-SHA256 加盐存储，登录 token 为 HMAC 签名、7 天有效。
- 团队成员/日志/登录策略都存 SQLite，并纳入每日备份。

## 版本与更新

- 当前版本：`1.7.0`，版本信息在 `version.py` / `update.json`。
- 「授权」页底部显示版本，可点「检查更新」；发现新版本可**直接下载**（SHA256 校验）并「安装并重启」。
- 更新源：本地 `update.json` 或环境变量 `SHOPPULSE_UPDATE_URL` 指向的远程 JSON（含 version/notes/url/sha256）。
- 发布新版本：改 `version.py` 与 `update.json`，重新打包并分发。
- 安装包：先 `build_desktop.ps1`，再 `build_installer.ps1`（需 Inno Setup 6）；免安装版用 `build_portable.ps1` 生成 zip。
- 当前发布产物：`dist\店脉看板-1.7.0-setup.exe`（约 50 MB）、`dist\店脉看板-1.7.0-portable.zip`（约 72 MB）、`dist\SHA256SUMS.txt`。
- 安装包实测：1.1.0 可装到 `%LOCALAPPDATA%\ShopPulse`、建快捷方式并启动；后续版本安装包已编译，但本机 Application Control 会拦截新的未签名 exe，需代码签名后再验证。
- 正式发布用 `make_clean_data.py` 清空本机真实订单/账号/授权，只保留演示数据和授权公钥（已含在打包脚本里）。

## 功能

| 模块 | 能做什么 |
| --- | --- |
| 总览 | 店铺数、在售商品、30 天销售额、预估毛利；7 天趋势、平台占比、目标完成度、待处理提醒 |
| 报表 | 收入/退款/成本/运费/平台费/利润，按天、店铺、商品拆解；库存预警；导出 CSV |
| 推广 | 广告花费登记、店铺收入对比、ROI / ACOS、按店铺/渠道汇总 |
| 店铺 | 新增 / 编辑 / 删除店铺，平台、状态、体验分、销量、订单、待发货、售后、目标、保证金到期日 |
| 商品库 | 统一商品资料：货源（1688 offerId / 本地资料）、成本、售价、库存、状态、发布店铺；自动算毛利 |
| 库存 | 库存数量、快速入库/出库、自定义调整、低库存筛选、出入库流水 |
| 采购 | 供应商、采购单（待下单/已下单/在途/已入库）、入库自动加库存 |
| 售后工单 | 在平台售后单上叠加处理状态、负责人、备注；按状态筛选与统计 |
| 订单售后 | **多账号同步淘宝订单与售后；拼多多支持 Excel / CSV 导入**；今日订单 / 销售额、待发货、售后待处理；平台/状态/关键词筛选 |
| 铺货看板 | 待上架 → 审核中 → 在售 → 已下架，拖动卡片改状态，按店铺过滤 |
| 数据管理 | JSON 备份恢复、商品 CSV 导入导出、1688 货源模板、恢复示例、清空 |
| 集成中心 | DSH 插件能力：微信通道、拼多多扫码登录（完整二维码）、PDD 订单抓取、共享商品库 |

![订单售后预览](assets/preview-orders.png)

## 订单与售后同步

### 运行方式

浏览器只负责展示，接口调用由本地 Python 服务完成（`server.py`）：

- 平台密钥、access_token 存在 `data/accounts.json`（明文，仅本机可读），不会出现在前端接口返回里；
- 订单 / 售后存在 `data/orders.json`、`data/aftersales.json`，按账号 + 平台单号去重；
- 「同步全部」手动拉取；也可以设置每 10 分钟 / 30 分钟 / 1 小时 / 6 小时自动同步（需保持服务窗口运行）。

### 平台优先级

按当前经营重点：**拼多多、淘宝优先，抖店后置**。

| 平台 | 接口 | 状态 |
| --- | --- | --- |
| 拼多多 | `pdd.order.list.get`、`pdd.refund.list.increment.get` | 接口代码已完成；**开放平台需招商小二审批，暂缓**。当前走 Excel / CSV 导入 |
| 淘宝 | `taobao.trades.sold.get`、`taobao.refunds.receive.get` | 已实现；md5 签名，v2.0；待真实凭证联调 |
| 抖店 | `order.searchList`、`afterSale.List` | 适配已预留，优先级后置，待真实凭证联调 |
| 虾皮 | — | 平台待定，字段预留 |

### 接入步骤

1. 在拼多多开放平台 / 淘宝开放平台创建应用，拿到 `client_id + client_secret`（淘宝为 `app_key + app_secret`）。
2. 完成店铺授权，拿到该店铺的 `access_token`（淘宝叫 `session`）。
3. 打开「订单售后 → 接入账号」，填平台、账号名称、关联的本地店铺、密钥与 token。
4. 保存后点账号卡片上的「同步」；接口报错会直接显示在卡片上，便于排查。

> **重要**：代码按官方签名规则实现，但没有你的真实应用凭证无法完成联调。平台权限、字段或接口版本若有差异，首次同步会以平台原始错误信息呈现；建议先用 1～3 天窗口测试，跑通后再放到 7 天。
>
> 抖店目前只做到适配层，不作为当前优先项；跑通拼多多、淘宝后再回来联调抖店。

### 拼多多 Plan B：Excel / CSV 导入

拼多多自研应用需要招商小二审批，暂时走导入通道：

1. 商家后台 / 官方 ERP 导出订单明细或售后明细（`.xlsx` / `.csv`）。
2. 打开「订单售后 → 导入 Excel / CSV」，把文件拖进去（**支持一次选多个文件**）。
3. 系统自动找表头、识别是订单还是售后，并显示匹配字段、涉及的店铺和前三行预览。
4. 「归属方式」默认按店铺拆分：合并表里有「店铺名称」列时，每个店铺自动建一个导入账号；单店表则用店铺名 / 文件名建账号。也可选「全部归到一个账号」。
5. 点「导入」。重复单号会更新，不会重复插入；同名本地店铺会自动关联（看板卡片显示店铺名）。

> 多个拼多多店铺：可以一次拖入多份订单 / 售后导出表，也可以拖入一份带「店铺名称」的合并表，系统会拆成多个账号，不会混在一起。

支持的表头（会自动去空格、括号后模糊匹配）：

- **订单**：订单号、订单状态、实付金额 / 支付金额、商品名称、商品数量、下单时间、支付时间、收货人、收货地址、快递单号、店铺名称
- **售后**：售后单号 / 退款单号、订单号、售后状态、退款金额、售后原因、商品名称、申请时间、更新时间、售后类型

说明：

- 支持 `.xlsx` / `.xlsm` / `.csv`；旧版 `.xls` 请先另存为 xlsx。
- CSV 支持 UTF-8 / GB18030（Excel 直接另存的 CSV 一般是 GBK）。
- 导入账号会标记为「Excel 导入」，不参与「同步全部」，也不会调用平台接口。
- 读取 xlsx 依赖 `openpyxl`；如果提示缺少，执行 `pip install openpyxl`（本机已装）。

### 安全与限制

- 本地服务只监听 `127.0.0.1:8787`，局域网其它机器访问不到。
- access_token 有过期时间，目前需手动更新（后续做自动刷新）。
- 淘宝退款列表的退回运单号等字段受接口权限影响，可能为空；拼多多导入数据受导出文件字段限制。
- 同步 / 导入的是**本机缓存**，不是实时推送；需要更实时可缩短自动同步间隔。

## 拼多多商品同步（在售）

脚本：`tools/sync_pdd_shop_products.py`

前置：Edge 调试端口 9600 已登录对应拼多多店铺，且停留在商家后台。

```bat
python tools\sync_pdd_shop_products.py ^
  --shop-id shop-pdd-qingqu ^
  --shop-name 神思喵情趣小店 ^
  --port 9600
```

规则：

- 只抓「在售中」页签，逐页读取商品标题、1688 货号、售价、库存。
- 该店铺原有商品会被本次在售列表**整体替换**：下架、驳回、草稿不再保留在店铺商品库。
- 同一 1688 货号已存在时保留成本/分类，只更新标题、售价、库存、状态。
- 写入 SQLite（看板实际读取源）并同步 JSON 镜像；同步后刷新看板即可看到。

建议频率：上架/下架后手动跑一次；后续可挂到定时任务。

## 商品 CSV 格式

「数据管理 → 下载模板」会给出带示例的表头，UTF-8 编码保存：

| 列 | 说明 |
| --- | --- |
| 商品标题 | 必填 |
| 分类 / 图标 | 图标填一个 emoji，可留空 |
| 货源类型 | `1688` 或 `local`（也认「本地」） |
| 1688货号 / 供应商 | 货源类型为 1688 时填写 |
| 本地资料说明 | 货源类型为 local 时填写 |
| 成本价 / 售价 / 库存 | 数字 |
| 状态 | 待上架 / 审核中 / 在售 / 已下架 |
| 店铺 | 店铺名称，多个用 `/` 分隔；不存在的名称会被忽略 |

## 数据与备份

- 店铺/商品/账号/订单/售后：SQLite `data/shoppulse.db`（同时保留 JSON 镜像，便于查看和旧版兼容）。
- 自动备份：服务端每日打包到 `data/backups/shoppulse-YYYYMMDD-HHMMSS.zip`，保留最近 7 份；「数据管理」可立即备份/恢复。
- 诊断包：`data/diagnostics/`，含版本、授权状态、数据量、最近操作日志与服务端错误日志，不含密码/cookie/订单明细。
- 看板前端数据：浏览器 localStorage，键名 `shoppulse.v1`。
- 换电脑：复制整个目录（或只复制 `data/`）过去即可继续用；`data/license_private.pem` 不要外发。

## 目录结构

```
shop dasd/
├─ index.html              页面骨架与导航
├─ assets/
│  ├─ styles.css           视觉样式
│  ├─ seed.js              看板演示数据
│  ├─ app.js               状态、渲染、增删改、导入导出、同步页
│  ├─ preview.png          总览预览
│  └─ preview-orders.png   订单售后预览
├─ server.py               本地 HTTP 服务 + 同步 API + 定时任务
├─ sync_engine.py          拼多多 / 淘宝 / 抖店适配、Excel 导入、模拟数据、落盘
├─ reports.py              经营报表：收入/退款/成本/费用/利润
├─ inventory.py            库存调整与出入库流水
├─ purchasing.py           供应商与采购单（入库自动加库存）
├─ tickets.py              售后工单状态、负责人与备注
├─ marketing.py            推广花费与 ROI / ACOS
├─ store.py                SQLite 文档存储 + 每日备份/恢复
├─ diagnostics.py          脱敏诊断包导出
├─ updater.py              自动更新下载/校验/安装
├─ integrations.py         DSH 插件桥接：微信 / 扫码登录 / 抓单 / 商品库
├─ license.py              授权码校验、试用与套餐额度
├─ auth.py                 多用户、角色、token 与审计日志
├─ license_tool.py         发行方签发授权码工具
├─ version.py              版本与更新检查
├─ update.json             当前版本/更新说明
├─ desktop.py              桌面客户端（pywebview + WebView2）
├─ build_desktop.ps1       PyInstaller 打包脚本（本机受 Application Control 限制）
├─ build_installer.ps1     Inno Setup 安装包脚本
├─ build_portable.ps1      便携版 zip 打包
├─ make_clean_data.py      发布前清理本机数据
├─ installer.iss           Inno Setup 安装脚本
├─ serve.py                命令行启动入口（调用 server.py）
├─ requirements.txt        依赖（openpyxl、pywebview、cryptography）
├─ data/                   账号配置、订单缓存、共享商品库（本地生成）
├─ docs/
│  ├─ 拼多多自研应用-填写稿.md
│  └─ 商业化路线图.md
├─ 店脉看板.lnk            桌面客户端快捷方式（pythonw desktop.py）
├─ 启动客户端.bat          客户端备选入口
├─ 启动看板.bat            浏览器版入口
└─ README.md
```

## 客服自动回复（商品信息来自 1688 映射）

1. 生成映射表（PDD 商品ID → 1688 offer → 标题/价格/库存）：

```bat
python tools\build_cs_mapping.py
```

输出 `output\商品映射表.json`，默认读取 `pdd_workbench\data\goods_offer_map.json` 和 `data\product_library.json`。

2. 开启自动回复（默认关闭、默认不自动发送）：

```text
cs_auto_config { "enabled": true, "autoSend": false }
```

3. 生成/发送一条回复：

```text
cs_auto_reply { "question": "这款多少钱，什么材质", "productId": "1024952494960" }
```

不传 `question` 时会读取拼多多工作台当前会话最后一条消息；`send:true` 且 `autoSend:true` 时才真正发送。

安全策略：

- 插件以**人工客服**身份在输入框发送，不依赖「机器人接待」，无需恢复接待；
- 退款/退货/地址/投诉/发票等意图只生成建议，不自动发送；
- 同一问题 8 秒内不重复回复；
- 配置存 `data\自动回复配置.json`；
- 回复中的价格/材质/厚薄来自映射的 1688 商品资料，不是硬编码。

## 微信通道选择窗口/联系人

微信监控不再写死：

```text
wechat_windows           列出当前可见窗口标题
wechat_select_window { "title": "微信" }        选择监控窗口
wechat_select_contact { "target": "喵" }        选择目标联系人
```

选择结果写入 `pdd_workbench\data\wechat\window.json` / `target.json`，桥接下一轮轮询自动生效，无需重启。

## MySQL 同步（推荐）

看板作为主库，把店铺/商品/订单/售后/客服映射推到 MySQL；虚拟机客服插件从库里读，替代共享目录。

```bat
copy data\mysql.example.json data\mysql.json   :: 填 host/user/password
python tools\mysql_sync.py --init
python tools\mysql_sync.py --push
python tools\mysql_sync.py --status
```

虚拟机拉取客服数据：

```bat
python tools\mysql_sync.py --pull-cs
```

看板「数据管理 → MySQL 同步」也提供「检查连接 / 立即同步」。详见 [docs/MySQL同步方案.md](docs/MySQL同步方案.md)。

## 虚拟机/独立桌面（C 方案）

微信插件与客服插件抢前台时，可把客服移到虚拟机/独立桌面，商品数据用共享目录单向同步：

- 宿主机：`python tools\cs_bundle_export.py --out "D:\vm-share\cs_bundle" --interval 30`
- 虚拟机：`python tools\cs_bundle_import.py --src "Z:\cs_bundle" --workspace "<工作区>" --interval 15`

同步内容只有 `商品映射表.json`、`话术库.json`、`自动回复配置.json`，不含登录态。详见 [docs/虚拟机独立桌面方案.md](docs/虚拟机独立桌面方案.md)。

## 下一步

1. 用真实凭证联调淘宝，修正字段与权限差异。
2. 拼多多 Excel 导入已可用；等有招商小二后再联调开放接口。
3. access_token 到期自动刷新 / 授权回调。
4. 抖店接口联调（优先级后置）。
5. 多店铺差异定价与独立库存；虾皮站点与币种。
6. 数据落 SQLite / 云端，支持多人协作。
