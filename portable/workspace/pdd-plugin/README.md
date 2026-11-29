# 售后对账同步插件（DSH Web 插件）

把 1688 ↔ 拼多多 的售后对账结果搬进 Harness 会话界面：输入框下方常驻一条
「售后台账」卡片，显示 A/B/C/D 四类单数与金额，展开可看具体单号、退款额、
退回快递单号，右上角「刷新」重新取数。

## 结构

```
pdd-plugin/
├─ package.json        含 dsh.bundle.patch 与 dsh.client（platform: web）
├─ cordis.patch.yml    插入一条 named 行，config 指向 Python 项目目录
├─ index.js            Host：注册 GET /pdd-aftersale/data
├─ client.js           Client：注册到 conversation.composer.dock
├─ locale/{zh,en}.json 插件列表里的标题/描述
└─ icon.svg            64×64 图标
```

## 数据怎么来的

```
浏览器面板  --fetch-->  GET /pdd-aftersale/data?what=gaps
                          |
                          v  （Host 进程 spawn）
              python -m pdd_workbench.cli api gaps
                          |
                          v
                    workbench.db
```

**Host 只做转发，不实现业务规则。** A/B/C/D 的分类口径、金额、状态判断全在
`pdd_workbench/engine/gaps.py` 里，所以界面、CLI、Excel 三处永远是同一个答案。

## 配置

`cordis.patch.yml`：

```yaml
- insert:
    - id: pdd-aftersale-sync
      name: '@local/pdd-aftersale-sync'
      config:
        projectDir: '...\default-workspace'   # 含 pdd_workbench 包的那一层
        pythonPath: 'python'                  # 或绝对路径
        routePath: '/pdd-aftersale/data'
        timeoutMs: 90000
```

改完需要 `remove_bundle` + `install_bundle` 才生效（配置在组合层读取）。

## 接口

`GET {routePath}?what=gaps|reconcile|ping`

```json
{
  "ok": true,
  "generated_at": "2026-11-07 02:54:13",
  "summary": { "total": 49, "A_n": 8, "A_amount": 165.88,
               "B_n": 7, "B_amount": 251.8,
               "C_n": 24, "C_amount": 699.1,
               "D_n": 10, "D_amount": 188.26,
               "waiting_1698": 417.68 },
  "groups": { "A": [...], "B": [...], "C": [...], "D": [...] }
}
```

失败时返回 `{ "ok": false, "error": "...", "detail": "..." }`，
面板会把 `error` 直接显示出来，不会静默空白。

## 验证状态

- ✅ Host 路由：`GET /pdd-aftersale/data?what=gaps` 返回 200 与真实数据
- ✅ Client 注册：`conversation.composer.dock` 里 `pdd-aftersale-sync` active
- ⚠️ 渲染效果未人工目视确认（本会话无法控制 GUI 页面）

## v1.1.0 新增工具（2026-11-12）

| 工具 | 作用 | 依赖 CLI |
|---|---|---|
| `pdd_attr` | 商品属性：扫描缺失 / 1688 对照表 / 单件填值 | `attr scan\|map\|apply` |
| `pdd_refund_list` | 生成 1688 待退款清单（合并同单、含正确退货单号） | `refund-list` |
| `pdd_sel1688` | 1688 选品扩散采集 + 打分 | `sel1688 --expand --max` |
| `pdd_puhuo_check` | 核对 1688 铺货结果（默认落在 PDD「已下架」） | `puhuo-check <offer_id>` |
| `pdd_puhuo` | **1688 一键铺货（批量）**：立即铺货 → 勾选店铺 → 立即铺货（单店） | `puhuo <offer_id>...` |
| `pdd_s1688_status` | **1688 退款售后状态核对**：逐单开详情页读真实状态，出待寄回清单 | `s1688-status [--limit N]` |

另有定价工具（不单独注册成插件工具）：`cli price <采购价...> --roi 2.0`，
按 PDD 推广 ROI 口径算利润与保本价。

### 相关引擎模块

```
pdd_workbench/engine/
├─ pdd_attr_scan.py      扫描缺失属性（分页）
├─ pdd_attr_suggest.py   按标题生成建议值
├─ pdd_attr_apply.py     单件填值 + 提交 + 刷新校验
├─ attr_map_1688.py      1688 参数 → PDD 属性归一
├─ s1688_detail.py       抓 1688 详情参数（DOM 解析）
├─ s1688_selection.py    选品扩散 + 打分
├─ s1688_pricefill.py    补价格
├─ refund_list.py        1688 待退款清单
├─ pdd_puhuo_check.py    铺货结果核对
├─ pricing.py            ROI 定价测算
└─ human.py              拟人化鼠标（缓动+抖动），过滑块用
```

### 铺货（2026-11-13 固化，2026-11-17 更新）

`pdd_puhuo` / `cli puhuo` 把「立即铺货」整条链路做成可批量调用：

```
cli puhuo <offer_id> [<offer_id> ...] [--port 9600] [--dry-run]
```

引擎在 `pdd_workbench/engine/pdd_puhuo.py`，四个必须遵守的点：

1. **详情页按钮用 CDP 点，弹窗里必须用真实鼠标**——确认店铺弹窗是第三方
   （逸淘分销）iframe，`Input.dispatchMouseEvent` 点不动，只能 `mouse_event`。
2. **窗口位置每次重算**：按标题找可见的 Edge 主窗口（标题里有零宽空格
   `Microsoft\u200bEdge`，比对前要清掉），再取 `GetWindowRect` 当原点。
3. **每一步都像素校验**，不盲点：主按钮纯色区变橙 + 弹窗空白区变白 = 弹窗已开；
   提交后页面中部变白且按钮消失 = 成功弹窗已出。坐标存在
   `data/puhuo_layout.json`，改窗口尺寸/缩放后改那里即可。
4. **失败不重试**：宁可返回 `modal-timeout` / `no-dialog` 让人看截图
   （`shots/puhuo/<offer>_*.png`），也不要重复点，避免重复铺货。

### 操作铁律（2026-11-13 店主明确要求）

- **CDP 只用来获取信息**：`Page.navigate`、`Runtime.evaluate`、`Network.getResponseBody`、读 DOM。
- **任何点击/拖拽都必须走真实鼠标**：统一用 `pdd_workbench/core/mouse.py`
  （`SetCursorPos` + `mouse_event`，CSS 坐标 + 视口原点换算）。
  原因：1688 的 Q-BUTTON、确认店铺 iframe、滑块验证都能识别 `Input.dispatchMouseEvent`，
  表现是「点了没反应」或滑块永远过不去。
- 页面不要注入 `Emulation.setDeviceMetricsOverride`，否则 `innerWidth` 与窗口真实尺寸不一致，
  真实鼠标坐标会偏。

### 退款售后状态核对（2026-11-13 固化）

`pdd_s1688_status` / `cli s1688-status`：

```
python -m pdd_workbench.cli s1688-status [--no-detail] [--limit N] [--throttle 4.5] [--pause-on-captcha 300]
```

三个要点：

1. **列表接口的 `refundStatus` 是滞后的**（全报 `waitselleragree`），真实状态只有退款详情页
   `dispute.1688.com/refund/assureRefundDetail.htm?refundId=...` 里的「当前退款状态」准。
   实测 28 单里列表全说"等卖家同意"，实际 9 单已到「等待买家退货」、17 单「已退货待确认」。
2. **逐单开详情页会触发滑块**（连续开 20+ 个后必现）。滑块一律用**真实鼠标**处理
   （`_real_drag`：SetCursorPos + mouse_event 带缓动/抖动，坐标为 viewport 原点 + CSS 坐标），
   不用 CDP 合成事件；但风控分高时拖也不一定过，这时用 `--pause-on-captcha 300`
   停下来，人工拖一次，脚本自动续跑。
3. 输出：按状态分组的单数/金额、待寄回清单（按剩余时限升序，1 天内标红）、`output/1688退款状态核对.xlsx`。

### 已知平台限制（2026-11-12 实测）
- **PDD 写操作**：提交/保存草稿/售后创建/属性提交只发 `xg` 埋点，无业务请求；
  且同一商品每天只能成功提交一次编辑
- **1688 订单类页面**：`buyer-order-list`、退款退货管理被风控拦（正文仅 12 字符）；
  商品详情页、工作台首页、物流页正常
- **埋点 ≠ 成功**：任何写入后必须 `location.reload()` 复核

## v1.2.0 选品改为「1688 官方采购助手」（2026-11-17）

店主定的方案：**选品走采购助手，铺货仍走逸淘「立即铺货」**。

### 为什么换数据源

旧 `pdd_sel1688` 靠「详情页相关推荐扩散」——受 1688 搜索列表不渲染所限，候选少、
全是同质货源，也拿不到下游热度。采购助手（Edge 插件 `1688官方采购助手`）的
`代发下游榜单` 直接把三件事一起给了：下游热销商品 + 可铺货的 1688 货源
（offerId / 采购价 / 48h 揽收 / 支持哪些平台铺货）。`店铺上新` 再补上关注供应商的新品。

### 插件随 Edge 自动加载

`edge.py` 启动时加 `--load-extension=pdd_workbench/vendor/ext/1688caigou`，
所以所有 pdd 工具用的 Edge 都自带采购助手（解包目录在仓库里，不依赖个人 Edge 配置）。
可用 `config.json` 的 `browser.extensions` 覆盖或置空。

```bash
python -m pdd_workbench.cli caigou status           # 浏览器/登录/榜单接口自检
python -m pdd_workbench.cli caigou cats             # 类目名 → categoryId
python -m pdd_workbench.cli caigou rank --size 10   # 看下游榜单前 10 条
```

### 选品 → 铺货

```bash
# 默认：热销榜+趋势榜 × 2 页 + 店铺上新，按店主方向（丝袜/打底/情趣/cos）打分
python -m pdd_workbench.cli sel1688 --max 200
# 指定类目（默认已在 config.json 的 caigou.categories 里配好）
python -m pdd_workbench.cli sel1688 --category 女士内衣/男士内衣/家居服 --category 成人用品/情趣用品
# 选完直接铺前 3 个（只挑支持拼多多的）
python -m pdd_workbench.cli puhuo --from-selection --only-pdd --top 3
```

- 输出：`output/1688选品结果.xlsx`（得分 / 下游标题 / 周销量 / 1688 标题 / offerId /
  采购价 / 48h 揽收 / 支持铺货平台 / 详情链接）
- 插件工具：`pdd_sel1688`（参数 source/platform/category/keyword/pages/shops/max）、
  `pdd_caigou`（status/rank/shops/pool/cats）、`pdd_puhuo`（新增 fromSelection/top/onlyPdd）

### 实测边界（2026-11-17）

1. **采购助手「铺货中心」不支持拼多多**：官方铺货只支持淘宝/天猫 + 跨境
   （TikTok/Shopee/AliExpress/Temu/OZON），绑店页也没有拼多多。所以铺货只能继续走
   详情页「立即铺货」（逸淘弹窗，`pdd_puhuo`）。
2. **下游榜单的平台下拉里，抖音/拼多多是 `disabled`**（源码 `options` 里写死），
   目前只有淘宝榜单可用。榜单条目里的 `puHuoModels` 会标明该货源支持哪些平台铺货
   （含拼多多时脚本会加分并标 `支持拼多多`）。
3. **实现方式**：插件页面背后的 mtop 接口可直接复用浏览器登录态调用
   （`_m_h5_tk` + `md5(token&t&appKey&data)` 签名），数据与插件页面一致；
   不点 UI，避免下拉/浮层坐标漂移。见 `engine/caigou.py`。
4. `caigou status` 返回 `rank_ok=false` 时，先确认 Edge 里登录了 1688 且能打开
   `air.1688.com/kapp/1688-pc-front/procurement-center/businessOpportunity/downstreamList`。


#### 2026-11-17 实测修订（重要）

1. **确认店铺已经是右侧抽屉**（shoelace 组件，shadow DOM），不是居中弹窗。旧代码等「按钮变橙」会一直超时；
   现在改成：JS 点「立即铺货」→ 等抽屉出现 → 点 `sl-checkbox` 勾店铺 → 点「立即铺货（单店）」→ 等「铺货成功」文字。
   每一步都用 DOM 断言，失败会明确返回 `no-button` / `modal-timeout` / `checkbox-miss` / `no-submit`。
2. **提交成功 ≠ 已到 PDD**：逸淘分销在后台铺货约 5 分钟，**提交后等 10 分钟**再去 PDD「已下架」核对，
   否则 puhuo-check 会显示 0 条（不是失败）。
3. **没有「立即铺货」按钮 = 该货源不支持铺货**：自动记录到 `data/puhuo_skipped.json` 并跳过，不阻塞后面的批次。
   返回结果里 `skipped` 是跳过数，`skip_file` 是记录文件。
4. 多标签时要先 `Page.bringToFront`；窗口最小化/被遮挡时真实鼠标会点空。

### v1.3.0 商品映射 + 价格红线（2026-11-18）

| 工具 | 作用 | CLI |
|---|---|---|
| `pdd_mapping` | PDD 商品 ↔ 1688 货源映射（商品编码=offerId 直连 + 标题相似度核验） | `pddmap build\\|show` |
| `pdd_price_redline` | 商品价格管理批量设红线价（拼单价 × ratio，默认 0.99） | `redline apply\\|list` |

**映射表** `output/商品映射表.xlsx/.json`：60 件商品，59 件直连匹配（平均相似度 0.93），1 件无编码、3 件低相似待人工确认。

**红线价接口**（实测可用）::

    POST /madrid/red_line_price/query  {goods_ids:[...], threshold_value_type:3}
    POST /madrid/red_line_price/batch_save
         {request_source:1, red_line_price_list:[{goods_id, sku_id,
          threshold_value: 分值(=拼单价×0.99), threshold_value_type:3}]}

坑：`query` 只对「已在价格管理范围内/已有红线」的商品返回 SKU，普通商品可能返回空；
页面上的「批量设置红线价」弹窗是虚拟列表，只渲染可见行，`批量填写` 也只填可见行，
所以整店批量要么走 API（拿到全部 SKU），要么滚动逐段填。


**补充（2026-11-18 实测）**：发现商品要用列表接口（每页最多 10 条）::

    POST /madrid/price_manage/query_goods_price_with_page
         {page_num, page_size:10, only_low_price_warn_goods:false,
          only_red_line_goods:false, consult_price_scene_list:[7], source_type:"PriceManagent"}
         -> goods_price_info_list[].sku_promo_list[] {sku_id, sku_spec, group_price(分)}

``/madrid/red_line_price/query`` 只返回「已有红线」的商品，不能用来发现商品。
页面上的「批量设置红线价」弹窗是虚拟列表，只渲染可见行，所以整店批量走 API。

实测：60 个商品 / 118 个 SKU 全部写入（拼单价×0.99），回查 ``has_red_line_price`` 60/60。

### v1.4.0 店铺会话切换（2026-11-19）

`pdd_session` 工具 / `cli session`：

| 动作 | 说明 |
|---|---|
| `save` | 保存当前店铺的 pinduoduo cookie 快照到 `data/pdd_sessions/<店名>.json` |
| `list` | 列出已保存快照 |
| `switch <店名>` | 清 cookie → 写快照 → 跳商品列表 → 回读店名校验 |
| `login <店名>` | **方案1**：退出当前账号 → 截登录二维码发微信 → 等扫码 → 自动保存快照 |
| `current` | 看当前店铺 |

重要限制：**同一主账号下的多个店铺，拼多多只保留一个有效会话**——登录 A 店会把 B 店踢掉，
所以 B 店的 cookie 快照会失效，`switch` 回去会停在登录页。这种情况用 `login`（扫码）。

实测：两店快照各 16 个 cookie；`switch 神秘小屋` 成功并校验店名。
