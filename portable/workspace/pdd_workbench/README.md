# 拼多多工作台 · 自动化系统

把「1688 采购 → 拼多多上架/售后」这条链路里的重复劳动自动化：**售后对账、选品、铺货草稿**。
所有提交类动作默认只出草稿，不替你点确认。

```
pdd_workbench/
├─ cli.py                命令行入口（唯一需要记的东西）
├─ config.json           所有可调参数
├─ core/                 配置 / 日志 / SQLite / cookie / HTTP / CDP
├─ browser/              1688 采集、拼多多后台、JS 页面、表格导入
├─ pdd/                  拼多多桌面客户端（截图 OCR + 提权输入）
├─ engine/               对账 / 选品 / 铺货 / 自动退款
├─ data/                 cookies、导入文件、workbench.db
├─ output/               生成的 Excel
├─ logs/                 运行日志
└─ shots/                截图
```

---

## 一、三条通道，为什么这么设计

| 数据源 | 通道 | 说明 |
|---|---|---|
| **1688 商品详情** | 纯 HTTP + cookie | `m.1688.com/offer/{id}.html` 是服务端渲染，完整 JSON 在 `window.__INIT_DATA__` 里。最快最稳，不触发风控 |
| **1688 订单 / 拼多多后台** | Edge 无头 + CDP | 这两个是 JS 微前端（Shadow DOM + 虚拟滚动）。用系统 Edge 起远程调试端口，**把你已登录的 cookie 注入浏览器**，不用重新扫码 |
| **拼多多桌面客户端** | 截图 + OCR + 提权输入 | `pddwebworkbench.exe` 是 High 完整性进程，普通进程点击会被 UIPI 丢弃。需要一次 UAC 启一个常驻 worker |

关键取舍：

- **不用 Playwright**。它依赖 driver 子进程的匿名管道，受限环境里直接 `WinError 5`。
  这里用自带的最小 CDP 客户端（`core/cdp.py`，一条 WebSocket），零额外依赖、行为完全可控。
- **不破解风控**。1688 出现滑块/`punish` 重定向时 `http.py` 会抛 `Blocked` 并**停止**，
  不做任何绕过尝试。默认限速 3 秒/请求、单会话 40 页上限。

---

## 二、先跑自检

```bash
python -m pdd_workbench.cli doctor
```

会告诉你：依赖齐不齐、Edge 找不找到、1688/拼多多 cookie 有没有登录态、
拼多多客户端窗口在不在、提权 worker 起没起、库里有多少数据。

---

## 三、登录（只需一次）

```bash
python -m pdd_workbench.cli login 1688
python -m pdd_workbench.cli login pdd
```

会弹一个**可见的** Edge 窗口，你用手机扫码/账号登录，脚本轮询到登录成功后
把 cookie 存到 `data/cookies/<site>.json`，之后所有抓取都复用它。

> cookie 是明文存在本地的，别提交到 git。建议 `data/cookies/` 加入 `.gitignore`。

---

## 四、售后对账

### 1) 同步拼多多售后单

```bash
# A. 用浏览器抓（需要先 login pdd）
python -m pdd_workbench.cli sync aftersale --pages 5

# B. 从后台导出的表格/JSON 导入（更稳）
python -m pdd_workbench.cli sync aftersale --file data/import/售后.xlsx

# C. 用桌面客户端截图 OCR 抓（需要先 client elevate）
python -m pdd_workbench.cli client elevate     # 弹一次 UAC
python -m pdd_workbench.cli client scrape
```

### 2) 同步 1688 采购单

```bash
# 推荐：在 1688 订单页点「导出当前条件」，下载 xlsx 后导入
python -m pdd_workbench.cli sync orders --file data/import/1688订单.xlsx

# 或让脚本自己抓（虚拟滚动页面，可能拿不全）
python -m pdd_workbench.cli sync orders --pages 2
```

### 3) 出对账表

```bash
python -m pdd_workbench.cli reconcile
# → output/售后对账_YYYYMMDD-HHMM.xlsx
```

**匹配顺序**（从强到弱）：

1. 系统订单号 `FH…`
2. 平台订单号 `261105-…`
3. 发货快递单号

**六个工作表**：汇总 / 待处理明细 / 类型状态汇总 / 全部售后单 / 金额差异 / 仅拼多多有。
金额差异行标红，只差在 1688 侧的标黄。

---

## 五、选品

### 采购助手（默认，2026-11-17）

选品数据来自 Edge 里的「1688 官方采购助手」：`代发下游榜单`（下游热销/趋势商品 +
可直接铺货的 1688 货源）+ `店铺上新`（关注供应商的新品）。

```bash
python -m pdd_workbench.cli caigou status        # 浏览器/登录/接口自检
python -m pdd_workbench.cli caigou cats          # 类目名 → categoryId
python -m pdd_workbench.cli sel1688              # 默认类目 + 两个榜单各 2 页
python -m pdd_workbench.cli sel1688 --category 女士内衣/男士内衣/家居服
# → output/1688选品结果.xlsx
# 选完直接铺（只挑支持拼多多的前 3 个）
python -m pdd_workbench.cli puhuo --from-selection --only-pdd --top 3
```

打分口径：方向关键词（丝袜/打底/cos/情趣…）+ 采购价 3–20 元 + 支持拼多多铺货
+ 48h 揽收 + 下游周销量。实现见 `engine/caigou.py`（复用浏览器登录态直调
采购助手 mtop 接口，不点 UI；平台/类目/接口细节见 pdd-plugin/README.md）。

旧路子仍在：`sel1688 --source related`（详情页相关推荐扩散）。

### 详情采集（旧）

```bash
# 抓单个商品
python -m pdd_workbench.cli collect detail 1007085264437

# 批量：把 ID 放进 txt（一行一个，或任意文本里含 ID）
python -m pdd_workbench.cli collect import data/offerids.txt

# 打分 + 出表
python -m pdd_workbench.cli select
# → output/选品推荐_YYYYMMDD-HHMM.xlsx
```

**五个维度**（权重在 `config.json` 的 `select.weights`）：

| 维度 | 含义 |
|---|---|
| sales | 销量，对数缩放，1 万件封顶 |
| repeat | 复购率 / 回头率 |
| quality | SKU 充足度、主图、标题完整度 |
| margin | 毛利空间（有拼多多售价时才算真毛利） |
| freight | 运费，包邮最高分 |

结论口径：毛利率 ≥30% 可做，15–30% 薄利，<15% 放弃（阈值可配）。
不知道售价时按目标毛利率反推**建议售价**。

---

## 六、铺货草稿

```bash
python -m pdd_workbench.cli distribute
# → output/铺货草稿_YYYYMMDD-HHMM.xlsx（一行一个 SKU）
```

标题自动清洗极限词（最/第一/唯一/秒杀…），售价取
`max(到手成本×系数, 到手成本+最低毛利)`，并生成 SKU 价格表。

**不做的事**：不自动提交审核。拼多多的类目资质、品牌授权、功效宣称是人工判断，
草稿表按你的类目模板调整后用后台「批量导入」上传。

---

## 七、小额自动同意退款（默认关闭）

```bash
python -m pdd_workbench.cli refund              # 干跑，只告诉你哪些会过
python -m pdd_workbench.cli refund --execute    # 真执行
```

`config.json`：

```json
"auto_refund": {
  "enabled": false,          // 必须显式改成 true
  "max_amount": 10.0,        // 单笔上限（元）
  "daily_cap_yuan": 100.0,   // 当日金额上限
  "daily_cap_count": 20,     // 当日笔数上限
  "allowed_types": ["退款", "未发货退款"],
  "forbidden_statuses": ["买家已退货，待商家处理", "退货退款"]
}
```

**七道闸门**，任一不过就只进待办列表：

1. `enabled` 为 true
2. 金额 ≤ `max_amount`
3. 类型在 `allowed_types`（默认排除所有要收货的退货）
4. 状态不在 `forbidden_statuses`，且未完结
5. 当日累计金额未超 `daily_cap_yuan`
6. 当日笔数未超 `daily_cap_count`
7. `actions` 表里没有成功记录（幂等，防重复退）

每次执行都写 `actions` 审计表。

---

## 八、一键跑

```bash
python -m pdd_workbench.cli all
```

依次跑 `reconcile` → `select` → `distribute`，三张表一起出。

Windows 上也可以直接双击 `run.bat`。

---

## 九、参数速查（`config.json`）

```json
{
  "http": {
    "min_interval_sec": 3.0,        // 1688 请求间隔，别调太小
    "max_pages_per_session": 40,    // 单会话页面上限
    "retries": 2
  },
  "select": {
    "min_margin_rate": 30.0,
    "pdd_commission_rate": 0.006,
    "weights": {"sales": 0.30, "repeat": 0.20, "quality": 0.20,
                "margin": 0.25, "freight": 0.05}
  },
  "distribute": {
    "title_max_len": 60,
    "price_factor": 1.35,
    "min_profit_yuan": 2.0,
    "default_stock": 200
  },
  "reconcile": {
    "amount_tolerance": 0.02,
    "pending_statuses": ["等待买家退货", "买家已退货，待商家处理"]
  }
}
```

---

## 十、常见问题

**Q：`doctor` 说 1688 没有登录态**
跑 `login 1688`。cookie 一般能活几天，过期就重跑。

**Q：`sync orders` 抓到 0 条**
1688 订单页是虚拟滚动的微前端，DOM 抓取拿不稳卡片正文。
用页面上的「导出当前条件」下载表格，再 `sync orders --file xxx.xlsx`。

**Q：客户端点击全部无效**
`pddwebworkbench.exe` 是 High 完整性，普通进程的 `SetCursorPos` / `SendInput` /
`PostMessage` 都会被 UIPI **静默丢弃**（`SendInput` 还返回 1，不要被骗）。
先 `client elevate` 起提权 worker。

**Q：1688 出现滑块**
`http.py` 会抛 `Blocked` 并停止。不要重试、不要破解。
隔 2–4 小时，用浏览器正常逛一会儿 1688 恢复信誉再跑，并把
`http.min_interval_sec` 调大。

**Q：Excel 里的「仅1688有」很多**
说明 1688 侧有退款但拼多多没售后单，通常是漏登，值得逐条看。

---

## 十一、安全边界

- 不存储账号密码，只用你登录后的 cookie
- 不破解验证码/风控，命中即停
- 提交类动作（同意退款、上架）默认只出草稿
- 自动退款有多重金额/笔数/类型闸门 + 幂等保护 + 审计表
- 所有网络请求串行限速，避免把店铺账号跑进风控

---

## 十二、售后缺口核对（哪个要在 1688 补做）

```bash
python -m pdd_workbench.cli gaps
# → output/售后缺口核对_YYYYMMDD-HHMM.xlsx
```

按「去 1688 该做什么」把 PDD 售后单分成四类：

| 类 | 含义 | 动作 |
|---|---|---|
| A | 退货退款，已有退回物流，未完结 | 直接拿退回单号去 1688 发起退货退款 |
| B | 退货退款，缺退回物流，未完结 | 等买家寄回，拿到单号再操作 |
| C | 仅退款 / 未发货退款 | 逐条确认 1688 是否也已退 |
| D | 退货退款已完结 | 无需操作 |

**为什么 C 要单独确认**：PDD 退款成功不代表 1688 同步退了。
1688 没退就是自己承担，这是最容易漏钱的地方。

**已知限制**：1688 不索引拼多多订单号（用 PDD 订单号搜 1688「下游订单号」无结果），
所以两边只能靠金额+日期+商品人工对应。要自动匹配，得先在 1688 订单页点
「导出当前条件」拿到表格。

---

## 十三、GUI 插件（Harness 会话内面板）

`pdd-plugin/` 是一个 DSH Web 插件，把本节的售后对账搬进 Harness 界面：
输入框下方常驻「售后台账」卡片，A/B/C/D 四类一目了然，可展开看单号、可刷新。

```
浏览器面板 --fetch--> GET /pdd-aftersale/data?what=gaps
                          |
                          v  (Host 进程 spawn)
              python -m pdd_workbench.cli api gaps
```

- 装/卸：`plugin_manager` 的 `install_bundle` / `remove_bundle`，目标为 `pdd-plugin` 目录
- 改配置后需先 `remove_bundle` 再 `install_bundle`
- 插件只做转发，分类口径仍在 `engine/gaps.py`，界面/CLI/Excel 结论一致
- 面板刚改过样式，刷新一次页面即可看到最新版本

详见 `pdd-plugin/README.md`。

---

## 十四、1688 退款申请清单

```bash
python -m pdd_workbench.cli submit-plan
# → output/1688退款申请清单_YYYYMMDD-HHMM.xlsx
```

把每条 PDD 售后单要填的东西都备好：售后类型、退款金额、退回快递单号与快递公司、
建议的 1688 退款原因、备注。分三档：

| 档 | 含义 | 动作 |
|---|---|---|
| ① 可立即提交 | 有退回单号 | 去 1688「申请退款 → 退货退款」照着填 |
| ② 等买家寄回 | 无退回单号 | 先不要提交，填不出退货单号会被驳回 |
| ③ 仅退款待确认 | 仅退款/未发货退款 | 先确认 1688 是否已退 |

### 为什么是清单而不是自动提交

三个硬限制，都实测过：

1. **PDD 售后单与 1688 采购单没有共享主键。** 1688 的「下游订单号」搜索框在
   closed shadow root 里，JS `querySelectorAll` 与 CDP `DOM.getDocument(pierce)`
   都拿不到，无法用 PDD 订单号反查。
2. **1688 订单详情没有可直达 URL。** `trade.1688.com/order/detail.htm?orderId=`、
   `buyer_order_detail.htm`、`air.1688.com/.../buyer-order-detail.html` 四种写法
   全部 404 或空白。
3. **申请售后是多步表单。** 类型/原因/金额/退货单号任一填错，钱就退不回来。

自动提交的前提是"能唯一定位到那一单"。这一步做不到，自动化的风险就大于收益。

---

## 十五、用运单号反查 1688 订单（匹配）

```bash
python -m pdd_workbench.cli match
# → data/1688_map.json   { "SH...": "3316...", ... }
```

PDD 售后单里有「发货快递」，而 1688 订单列表支持按**运单号**搜索。
所以用这个单号就能反查出对应的 1688 采购单——这是两边唯一的可靠关联。

**实现方式**（实测有效）：

```
buyer-order-list.html?page=1&pageSize=10&keywords=<运单号>
```

`keywords` 是有效参数，返回「共查询到 1 个订单」。其余候选
（`keyword` / `searchKey` / `logisticsNo` / `mailNo` / `trackingNo` /
`waybillNo` / `expressNo` / `orderKeyword` …）全部被忽略，会退回整页列表。

**注意**：

- 查询时**不要**带 `tradeStatus`，否则已交易成功/已退款的历史单搜不到
- 每条之间默认间隔 6 秒，1688 对高频访问敏感，别调小
- 搜不到就是搜不到。**不要用金额猜**——猜错会在 1688 上退错单
- 命中多条时取第一条并打 WARN，需人工复核

匹配出的映射会被 `submit-plan` 直接使用，「1688直达链接」列会自动填上。

---

## 十六、半自动留窗提交（推荐）

```bash
python -m pdd_workbench.cli refund-submit --hold
```

脚本开一个**可见的** Edge，逐单完成：精确打开订单 → 申请退款 → 退货退款 →
下一步 → 退款原因选「质量问题」→ 自动凑足退运费 → **校验合计 == 已付金额**，
然后停住，把窗口留给你点「提交申请」。

你点完「提交申请」，脚本检测到表单消失就自动处理下一单。

### 为什么不做全自动提交

实测：`提交申请` 那个按钮用坐标点击在 5 单里只成功 1 单，另外 4 单点不动
（同一个坐标对「下一步」有效）。JS `.click()` 也拿不到元素——它在 closed
shadow root 里。所以把最后一下交给人工，是当前最稳的做法。

### 参数

| 参数 | 作用 |
|---|---|
| `--hold` | 半自动留窗（隐含可见窗口） |
| `--hold-timeout` | 每单等你点击的秒数，默认 300 |
| `--limit N` | 只处理前 N 单 |

超时后**浏览器和表单页都会保持打开**，你随时可以继续点，点完直接关窗口。

### 安全闸门

1. 表单上的订单号必须等于预期单号，否则中止
2. 底部「申请退款￥X」必须等于「已付金额」，否则中止（不给你点错的机会）
3. 每单全程截图，存在 `shots/`
4. 已经提交过的单（列表里没有「申请退款」按钮）自动跳过

### 补充描述自动填写

表单里的「补充描述和凭证」会按 PDD 售后单自动生成，例如：

> 买家在拼多多申请退货退款，平台已退款¥39.99。本单为1688代发，现申请退货退款，退回物流：圆通速递YT0724447517334。

模板在 `config.json` 的 `submit.desc_template`，可用占位符：

| 占位符 | 含义 |
|---|---|
| `{kind}` | 售后类型（退货退款/仅退款/未发货退款） |
| `{refund}` | PDD 退给买家的金额 |
| `{courier}` | 快递公司（识别不出时自动省略） |
| `{tracking}` | 退回快递单号 |
| `{aftersale_no}` | PDD 售后单号 |
| `{sku}` | SKU |

平台限 200 字，超出会自动截断。不想要就设 `"desc_enabled": false`。
识别不出快递公司时不会把「（数字单号，按实际快递选择）」这类提示写进正文。

#### 退运费按货物状态自动决定

| 货物状态 | 填退运费 | 理由 |
|---|---|---|
| 未揽件 / 发货在途 / 拦截退回在途 | ✅ 填 | 货还在路上，运费能要回来 |
| 买家已签收 / 买家退货在途 / 买家退货签收 / 拦截退回签收 | ❌ 不填 | 货已送达，运费不退 |

判定实现在 `refund_submit.should_fill_freight()`：只要状态里含「签收」或「退货」就按已签收处理。

不填运费时，提交前的金额校验目标会从「已付金额」改成「商品金额」，两者必须对得上才提交。

> 附带好处：「在退运费输入框里打字」实测会让提交按钮点不动，
> 所以已签收的单走「不填运费」这条路径，提交反而更稳。

---

## 十七、运单号全量核对（反向找漏）

```bash
python -m pdd_workbench.cli sync pdd-orders        # 抓全部 PDD 订单（含售后状态）
python -m pdd_workbench.cli crosscheck --excel     # 按运单号四象限核对 → Excel
```

匹配键是**发货运单号**。1688 代发订单由供应商直发买家，两边运单号是同一个；
自发货（多为 VT 开头）没有 1688 采购单，属于正常情况。

| 象限 | 含义 | 处理 |
|---|---|---|
| ⚠ 1688已退·PDD没退 | 供应商把钱退给我们了，买家却没收到退款 | **必须人工确认**，否则买家投诉会扣分 |
| PDD已退·1688没退 | 我们赔给买家了，没向供应商要回来 | 能补申请就补 |
| ✓ 两边都退 | 正常闭环 | 无需操作 |

### 抓 PDD 全量订单的两个坑

1. **页签要点最小的元素**：页签栏容器的 innerText 也以「全部订单」开头，
   `startsWith` 会命中整个容器，点了没反应。
2. **页码要编进表达式**：本项目的 `CDP.evaluate` 只接受表达式字符串，不传参数。

翻页靠监听页面自己的 `mangkhut/mms/recentOrderList` 响应；自己拼 fetch 会被
`{"error_code":40002}` 拒掉——该接口需要 anti-content 签名。
