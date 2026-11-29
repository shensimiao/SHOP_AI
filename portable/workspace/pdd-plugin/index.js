/**
 * Host half —— 1688 ↔ 拼多多 售后同步 + 桌面客户端/ERP 操作。
 *
 * 两类能力：
 *   1. 只读查询：GET /pdd-aftersale/data?what=gaps|reconcile|ping
 *   2. 可执行动作（Agent 工具）：ERP 导出、核对、客户端点击/输入
 *
 * 所有真正的逻辑都在 Python 侧，这里只负责把参数转成命令行调用，
 * 这样 CLI、面板、Agent 工具三者永远是同一套行为。
 */
import { spawn } from 'node:child_process'

export const name = 'pdd-aftersale-sync'

/** 没有 webServer 的 profile 里保持不激活，而不是抛错。 */
export const inject = ['webServer']

const DEFAULTS = {
  projectDir: '',
  pythonPath: 'python',
  routePath: '/pdd-aftersale/data',
  timeoutMs: 60000,
}

function resolveConfig(raw) {
  const config = { ...DEFAULTS, ...(raw || {}) }
  if (!config.projectDir) config.projectDir = process.cwd()
  return config
}

const ALLOWED = new Set(['gaps', 'reconcile', 'ping'])

/** 跑一条 python CLI，返回最后一行 JSON（没 JSON 就返回 ok:false）。 */
function runCli(config, argv, timeoutMs) {
  return new Promise((resolve) => {
    const cwd = config.projectDir
    const bin = config.pythonPath || 'python'
    const timeout = Number(timeoutMs) > 0 ? Number(timeoutMs) : 120000
    let child
    try {
      child = spawn(bin, ['-m', 'pdd_workbench.cli', ...argv], {
        cwd,
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      })
    } catch (error) {
      resolve({ ok: false, error: `无法启动 Python: ${error.message}` })
      return
    }

    let stdout = ''
    let stderr = ''
    const timer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        /* ignore */
      }
    }, timeout)

    child.stdout?.on('data', (chunk) => {
      stdout += chunk
    })
    child.stderr?.on('data', (chunk) => {
      stderr += chunk
    })
    child.on('error', (error) => {
      clearTimeout(timer)
      resolve({ ok: false, error: `Python 启动失败: ${error.message}` })
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      const lines = stdout.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
      const jsonLine = [...lines].reverse().find((l) => l.startsWith('{'))
      if (jsonLine) {
        try {
          resolve(JSON.parse(jsonLine))
          return
        } catch {
          /* fallthrough */
        }
      }
      resolve({
        ok: code === 0,
        exitCode: code,
        output: lines.slice(-12),
        detail: stderr.trim().split(/\r?\n/).pop()?.slice(0, 300) || '',
      })
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const routePath = config.routePath || '/pdd-aftersale/data'

  ctx.effect(() =>
    ctx.webServer.register({
      kind: 'exact',
      path: routePath,
      handler: async (req, res) => {
        const url = new URL(req.url || '/', 'http://localhost')
        const what = url.searchParams.get('what') || 'gaps'

        res.setHeader('content-type', 'application/json; charset=utf-8')
        res.setHeader('cache-control', 'no-store')

        if (!ALLOWED.has(what)) {
          res.statusCode = 400
          res.end(JSON.stringify({ ok: false, error: `不支持的操作: ${what}` }))
          return
        }
        const payload = await runCli(config, ['api', what], config.timeoutMs)
        res.statusCode = payload.ok ? 200 : 500
        res.end(JSON.stringify(payload))
      },
    }),
  )

  // ---- Agent 工具 ----
  const tools = ctx.get('tools')
  if (tools) {
    const json = (value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }]
    const reg = (def) => ctx.effect(() => tools.register(def))

    reg({
      name: 'pdd_erp_export',
      description:
        '自动导出拼多多官方ERP「售后单处理」的数据（点击导出数据→确认对话框→下载中心→下载）。需先启动提权 worker（client elevate）。返回保存到 data/import/ 的 xlsx 路径。',
      parameters: { type: 'object', properties: {}, additionalProperties: false },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 180000,
      async execute() {
        return await runCli(config, ['erp', 'export'], 170000)
      },
    })

    reg({
      name: 'pdd_erp_import',
      description:
        '把 ERP 导出的售后 Excel 导入数据库（含 1688 订单号、退回运单号等字段）。',
      parameters: {
        type: 'object',
        properties: { file: { type: 'string', description: 'xlsx 路径' } },
        required: ['file'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 120000,
      async execute(args) {
        return await runCli(config, ['erp', 'import', '--file', String(args.file)], 110000)
      },
    })

    reg({
      name: 'pdd_erp_check',
      description:
        '用 ERP 的售后数据核对 1688 侧退款状态，输出四象限（1688已退/ERP未退 等）。',
      parameters: { type: 'object', properties: {}, additionalProperties: false },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 120000,
      async execute() {
        return await runCli(config, ['erp', 'check'], 110000)
      },
    })

    reg({
      name: 'pdd_erp_knowledge',
      description:
        '返回拼多多官方ERP的功能地图：各模块作用、售后单处理字段、利润报表两步流程、以及实测踩过的坑（含坐标速查）。学习/操作ERP前先调这个。',
      parameters: { type: 'object', properties: {}, additionalProperties: false },
      output: { schema: { type: 'object' }, render: (_a, v) => [{ type: 'text', text: v.text || '' }] },
      timeoutMs: 60000,
      async execute() {
        const r = await runCli(config, ['erp', 'knowledge'], 50000)
        const text = (r.output || []).join('\n')
        return { text: text || JSON.stringify(r) }
      },
    })

    reg({
      name: 'pdd_full_reconcile',
      description:
        '一键对账：检查/扫码登录 → 导出货款账单 → 导入 ERP → 读利润报表五项。任何一步失败就停在那一步并说明原因，结果自动推微信。',
      parameters: {
        type: 'object',
        properties: {
          days: { type: 'number', description: '账单回溯天数，默认 10' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 900000,
      async execute(args) {
        const d = Number(args.days) > 0 ? Number(args.days) : 10
        return await runCli(config, ['reconcile', '--days', String(d)], 880000)
      },
    })

    reg({
      name: 'pdd_login',
      description:
        'PDD 网页扫码登录：起浏览器打开登录页，把二维码推到微信，轮询扫码结果并保存 cookie。店主指定网页登录一律走扫码，不要用账号密码。',
      parameters: {
        type: 'object',
        properties: {
          timeout: { type: 'number', description: '等待扫码的秒数，默认 300' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 400000,
      async execute(args) {
        const t = Number(args.timeout) > 0 ? Number(args.timeout) : 300
        return await runCli(config, ['login', '--timeout', String(t)], t * 1000 + 60000)
      },
    })

    reg({
      name: 'pdd_bill_export',
      description:
        '导出 PDD 货款账单：打开对账中心，选日期范围，生成导出任务，下载 zip 并解压成 CSV。返回 CSV 路径与明细条数（GBK 编码）。',
      parameters: {
        type: 'object',
        properties: {
          days: { type: 'number', description: '回溯天数，默认 10' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 300000,
      async execute(args) {
        const d = Number(args.days) > 0 ? Number(args.days) : 10
        return await runCli(config, ['bill', 'export', '--days', String(d)], 280000)
      },
    })

    reg({
      name: 'pdd_bill_import',
      description:
        '把货款账单 CSV 导入 ERP（点导入货款账单明细→上传文件→原生对话框粘路径→查看后台任务状态）。导入后技术服务费等改按账单实际值计算。',
      parameters: {
        type: 'object',
        properties: {
          file: { type: 'string', description: 'CSV 路径（pdd_bill_export 返回的那个）' },
        },
        required: ['file'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 240000,
      async execute(args) {
        return await runCli(config, ['bill', 'import', '--file', String(args.file)], 230000)
      },
    })

    reg({
      name: 'pdd_profit_read',
      description:
        '读 ERP 利润报表实时指标（退款金额/收入/成本/费用/利润）。会先关掉挡住点击的「后台任务列表」模态框，再从左侧报表菜单进入。',
      parameters: {
        type: 'object',
        properties: {
          open: { type: 'boolean', description: 'true 表示先导航到利润报表再读' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 180000,
      async execute(args) {
        const action = args.open ? 'open' : 'read'
        return await runCli(config, ['profit', action], 170000)
      },
    })

    reg({
      name: 'pdd_client_click',
      description:
        '在拼多多桌面客户端窗口内按相对坐标点击。必须已启动提权 worker，否则普通进程的点击会被 UIPI 丢掉。',
      parameters: {
        type: 'object',
        properties: {
          x: { type: 'number', description: '窗口内 X（像素）' },
          y: { type: 'number', description: '窗口内 Y（像素）' },
        },
        required: ['x', 'y'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 60000,
      async execute(args) {
        return await runCli(
          config,
          ['client', 'click', '--x', String(args.x), '--y', String(args.y)],
          50000,
        )
      },
    })

    reg({
      name: 'pdd_client_type',
      description:
        '向拼多多桌面客户端当前焦点输入框粘贴文字（走剪贴板，键盘注入对 Qt 控件无效）。需提权 worker。',
      parameters: {
        type: 'object',
        properties: { text: { type: 'string' } },
        required: ['text'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 60000,
      async execute(args) {
        return await runCli(config, ['client', 'type', '--text', String(args.text)], 50000)
      },
    })

    reg({
      name: 'pdd_attr',
      description:
        '商品属性工具。action=scan 扫描在售商品缺失的重要属性；map 用 1688 详情参数生成 PDD 对照表；apply 对单件商品填值（submit=true 才真正提交，提交后会刷新校验）。注意 PDD 属性页自定义下拉不稳定，apply 仅作尝试。',
      parameters: {
        type: 'object',
        properties: {
          action: { type: 'string', enum: ['scan', 'map', 'apply'] },
          goods: { type: 'string', description: 'apply 时的商品ID' },
          set: { type: 'string', description: 'apply 时填 属性=值，多组用空格分隔' },
          submit: { type: 'boolean', description: 'apply 时是否真的点提交' },
        },
        required: ['action'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 600000,
      async execute(args) {
        const argv = ['attr', String(args.action)]
        if (args.goods) argv.push('--goods', String(args.goods))
        if (args.set) argv.push('--set', ...String(args.set).split(/\s+/).filter(Boolean))
        if (args.submit) argv.push('--submit')
        return await runCli(config, argv, 580000)
      },
    })

    reg({
      name: 'pdd_refund_list',
      description:
        '生成 1688 待退款清单：PDD 已退货退款、1688 侧还没退的单据（A 类）。返回 1688 订单号、金额、正确退货单号（不是发货单号）、PDD 售后单号，并写出 Excel 到 output/1688待退款清单.xlsx。',
      parameters: { type: 'object', properties: {}, additionalProperties: false },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 180000,
      async execute() {
        return await runCli(config, ['refund-list'], 170000)
      },
    })

    reg({
      name: 'pdd_sel1688',
      description:
        '1688 选品（采购助手版）：从 Edge 里的「1688 官方采购助手」取数据 —— 代发下游榜单（下游平台热销/趋势商品，已附可铺货的 1688 货源、采购价、48h 揽收、支持铺货平台）+ 店铺上新（关注供应商的新品），按本店方向（丝袜/打底裤/情趣/cos）打分，输出 output/1688选品结果.xlsx。source=related 时退回旧的详情页相关推荐扩散；auto 在采购助手不可用时自动退回。',
      parameters: {
        type: 'object',
        properties: {
          source: { type: 'string', enum: ['caigou', 'related', 'auto'], description: 'caigou=采购助手（默认），related=旧扩散法，auto=失败自动退回' },
          platform: { type: 'string', description: '下游平台，默认 taobao（插件里抖音/拼多多仍是 disabled）' },
          category: { type: 'string', description: '类目名或 categoryId，多个用空格分隔；默认女士内衣/男士内衣/家居服 + 成人用品/情趣用品' },
          keyword: { type: 'string', description: '只看标题含这些关键词的候选，多个用空格分隔' },
          billboard: { type: 'string', description: 'hotSale 热销榜 / trend 趋势榜 / both（默认 both）' },
          pages: { type: 'number', description: '每个榜单抓几页，默认 2' },
          shops: { type: 'number', description: '店铺上新取前几个供应商，默认 8' },
          max: { type: 'number', description: '最多输出多少条候选，默认 200' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 1800000,
      async execute(args) {
        const argv = ['sel1688']
        if (args.source) argv.push('--source', String(args.source))
        if (args.platform) argv.push('--platform', String(args.platform))
        if (args.category) argv.push('--category', ...String(args.category).split(/\s+/).filter(Boolean))
        if (args.keyword) argv.push('--keyword', ...String(args.keyword).split(/\s+/).filter(Boolean))
        const bb = String(args.billboard || 'both')
        if (bb === 'both') argv.push('--billboard', 'hotSale', '--billboard', 'trend')
        else argv.push('--billboard', bb)
        const pages = Number(args.pages) > 0 ? Number(args.pages) : 2
        const shops = Number(args.shops) > 0 ? Number(args.shops) : 8
        const max = Number(args.max) > 0 ? Number(args.max) : 200
        argv.push('--pages', String(pages), '--shops', String(shops), '--max', String(max))
        return await runCli(config, argv, 1780000)
      },
    })

    reg({
      name: 'pdd_caigou',
      description:
        '1688 官方采购助手（Edge 插件）只读查询：status 检查浏览器/登录/榜单接口是否就绪；rank 看下游榜单前 N 条（标题、周销量、可铺货货源）；shops 看今日店铺上新供应商；pool 看全网选品库；cats 列类目名→categoryId。需要带采购助手的 Edge（默认 9600）并已登录 1688。',
      parameters: {
        type: 'object',
        properties: {
          action: { type: 'string', enum: ['status', 'rank', 'shops', 'pool', 'cats'], description: '查询动作' },
          platform: { type: 'string', description: 'rank 用：下游平台，默认 taobao' },
          billboard: { type: 'string', enum: ['hotSale', 'trend'], description: 'rank 用：榜单类型' },
          size: { type: 'number', description: 'rank 用：条数，默认 10' },
          port: { type: 'number', description: 'Edge 调试端口，默认 9600' },
        },
        required: ['action'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 240000,
      async execute(args) {
        const argv = ['caigou', String(args.action)]
        if (args.platform) argv.push('--platform', String(args.platform))
        if (args.billboard) argv.push('--billboard', String(args.billboard))
        if (Number(args.size) > 0) argv.push('--size', String(Number(args.size)))
        if (Number(args.port) > 0) argv.push('--port', String(Number(args.port)))
        return await runCli(config, argv, 230000)
      },
    })

    reg({
      name: 'pdd_puhuo_check',
      description:
        '核对 1688「立即铺货」结果：铺货成功的商品默认落到 PDD 商品列表的「已下架」分组（不是草稿箱）。按 1688 offer id（=PDD 商品编码）匹配，返回 PDD 商品ID、价格、库存、创建时间。注意逸淘后台铺货约 5 分钟，提交后等 10 分钟再查，否则会显示 0 条。',
      parameters: {
        type: 'object',
        properties: {
          offers: { type: 'string', description: '1688 offer id，多个用空格分隔；留空则列出全部已下架' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 300000,
      async execute(args) {
        const argv = ['puhuo-check']
        if (args.offers) argv.push(...String(args.offers).split(/\s+/).filter(Boolean))
        return await runCli(config, argv, 290000)
      },
    })

    reg({
      name: 'pdd_s1688_status',
      description:
        '刷新并核对 1688 退款售后的真实状态：拉退款售后列表（pageSize=50），再逐单打开退款详情页读「当前退款状态」——列表接口里的 refundStatus 是滞后的，只有详情页准。返回按状态分组的单数/金额、待买家寄回清单（按剩余时限排序）与紧急项，并写出 output/1688退款状态核对.xlsx。',
      parameters: {
        type: 'object',
        properties: {
          detail: { type: 'boolean', description: '是否逐单开详情页（默认 true；false 只拉列表，快但状态滞后）' },
          limit: { type: 'number', description: '只核对前 N 单' },
          throttle: { type: 'number', description: '每单间隔秒数，默认 4.5（太小容易触发滑块）' },
          pauseOnCaptcha: { type: 'number', description: '遇滑块等待人工处理的最长秒数，默认 0' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 1800000,
      async execute(args) {
        const argv = ['s1688-status']
        if (args.detail === false) argv.push('--no-detail')
        if (Number(args.limit) > 0) argv.push('--limit', String(Number(args.limit)))
        if (Number(args.throttle) > 0) argv.push('--throttle', String(Number(args.throttle)))
        if (Number(args.pauseOnCaptcha) > 0) argv.push('--pause-on-captcha', String(Number(args.pauseOnCaptcha)))
        return await runCli(config, argv, 1780000)
      },
    })

    reg({
      name: 'pdd_puhuo',
      description:
        '1688 一键铺货（批量）：逐个打开 1688 详情页点「立即铺货」→ 确认店铺抽屉里勾选店铺 → 点「立即铺货（单店）」，弹出「铺货成功」即算提交。**重要：逸淘分销在后台铺货约需 5 分钟，提交后请等 10 分钟再去 PDD 商品列表「已下架」核对（pdd_puhuo_check），不要立刻查。** 传 offers，或 fromSelection=true 直接铺最近一次 pdd_sel1688 的头部候选（可加 onlyPdd 只挑支持拼多多的）。依赖带调试端口的 Edge（默认 9600）且已登录 1688，窗口需可见不最小化。',
      parameters: {
        type: 'object',
        properties: {
          offers: { type: 'string', description: '1688 offer id，多个用空格分隔' },
          fromSelection: { type: 'boolean', description: 'true=不传 offers，直接取 output/1688选品结果.json 的头部候选' },
          top: { type: 'number', description: 'fromSelection 时取前几个，默认 3' },
          onlyPdd: { type: 'boolean', description: 'fromSelection 时只取支持拼多多的候选' },
          port: { type: 'number', description: 'Edge 调试端口，默认 9600' },
          dryRun: { type: 'boolean', description: '只校验环境，不点任何东西' },
        },
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 900000,
      async execute(args) {
        const ids = String(args.offers || '').split(/\s+/).filter(Boolean)
        if (!ids.length && !args.fromSelection) return { ok: false, error: 'offers 不能为空（或用 fromSelection）' }
        const argv = ['puhuo', ...ids, '--port', String(Number(args.port) || 9600)]
        if (args.fromSelection) argv.push('--from-selection', '--top', String(Number(args.top) || 3))
        if (args.onlyPdd) argv.push('--only-pdd')
        if (args.dryRun) argv.push('--dry-run')
        return await runCli(config, argv, 880000)
      },
    })

    reg({
      name: 'pdd_mapping',
      description:
        'PDD 商品 ↔ 1688 货源映射表：action=build 抓取 PDD 商品列表（商品编码=1688 offerId 直连）并逐条到 1688 详情核验标题相似度，写出 output/商品映射表.json/.xlsx；action=show 读取现有映射（可用 goods 只看某个 PDD 商品ID）。',
      parameters: {
        type: 'object',
        properties: {
          action: { type: 'string', enum: ['build', 'show'], description: 'build=重建映射表，show=读取' },
          goods: { type: 'string', description: 'show 时只看某个 PDD 商品ID' },
          limit: { type: 'number', description: 'build 限制条数 / show 返回条数' },
          port: { type: 'number', description: 'Edge 调试端口，默认 9600' },
        },
        required: ['action'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 1800000,
      async execute(args) {
        const argv = ['pddmap', String(args.action)]
        if (args.goods) argv.push('--goods', String(args.goods))
        if (Number(args.limit) > 0) argv.push('--limit', String(Number(args.limit)))
        if (Number(args.port) > 0) argv.push('--port', String(Number(args.port)))
        return await runCli(config, argv, 1780000)
      },
    })

    reg({
      name: 'pdd_price_redline',
      description:
        'PDD 商品价格管理红线价：action=list 列出价格管理页面的商品；action=apply 用 API 批量把「红线价 = 拼单价 × ratio」写进去（默认 0.99，即 9.9 折），提交后自动回查校验。红线价是平台活动价的底线，设置后任何优惠都不能低于它。',
      parameters: {
        type: 'object',
        properties: {
          action: { type: 'string', enum: ['apply', 'list'], description: 'apply=设置，list=列出商品' },
          goods: { type: 'string', description: 'apply 时指定商品ID（空格分隔）；不传则取价格管理页面全部商品' },
          ratio: { type: 'number', description: '红线价 = 拼单价 × ratio，默认 0.99' },
          dryRun: { type: 'boolean', description: '只算不提交' },
          port: { type: 'number', description: 'Edge 调试端口，默认 9600' },
        },
        required: ['action'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 900000,
      async execute(args) {
        const argv = ['redline', String(args.action)]
        if (args.goods) argv.push('--goods', String(args.goods))
        if (Number(args.ratio) > 0) argv.push('--ratio', String(Number(args.ratio)))
        if (args.dryRun) argv.push('--dry-run')
        if (Number(args.port) > 0) argv.push('--port', String(Number(args.port)))
        return await runCli(config, argv, 880000)
      },
    })


    reg({
      name: 'pdd_session',
      description:
        'PDD 商家后台会话（店铺）切换：list 列出已保存快照；save 保存当前店铺登录态；switch 用 cookie 快照切到指定店铺（会话失效会失败）；login 退出当前账号→把登录二维码发到微信→等你扫码→自动保存快照（同主账号多店时用这个）；current 看当前店铺。',
      parameters: {
        type: 'object',
        properties: {
          action: { type: 'string', enum: ['list', 'save', 'switch', 'current', 'login'] },
          name: { type: 'string', description: '店铺/快照名（switch 必填；save 缺省用当前店名）' },
          port: { type: 'number', description: 'Edge 调试端口，默认 9600' },
        },
        required: ['action'],
        additionalProperties: false,
      },
      output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
      timeoutMs: 120000,
      async execute(args) {
        const argv = ['session', String(args.action)]
        if (args.action === 'switch' || args.action === 'login') {
          if (args.name) argv.push(String(args.name))
        } else if (args.action === 'save' && args.name) {
          argv.push(String(args.name))
        }
        if (Number(args.port) > 0) argv.push('--port', String(Number(args.port)))
        return await runCli(config, argv, 110000)
      },
    })

  }

  ctx.logger?.info?.(`pdd-aftersale-sync: 已挂载 ${routePath}`)
}
