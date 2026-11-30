/**
 * 多平台客服插件（第一阶段：拼多多商家客服）。
 *
 * 数据来源：工作区文件（不实时爬 1688）
 *   - output/商品映射表.json   PDD 商品 ↔ 1688 货源 + SKU 明细
 *   - output/pdd_goods.json    PDD 商品列表快照（可选）
 *   - data/话术库.json          话术（首次自动生成默认库）
 *
 * 工具：
 *   cs_product  查商品（按商品ID / 标题关键词），返回价格、SKU、货源
 *   cs_suggest  买家问题 + 可选商品ID → 建议回复（默认不自动发送）
 *   cs_scripts  查看话术库
 */
import { spawn } from 'node:child_process'
import { createHash } from 'node:crypto'
import fs from 'node:fs'
import path from 'node:path'

export { loadCatalog, findGoods, detectIntent, summarize, loadScripts, fill }

export const name = 'pdd-cs'

export const inject = ['webServer']

const DEFAULTS = {
  workspace: '',
  routePath: '/pdd-cs/data',
  projectDir: 'C:\\Users\\z1137\\Documents\\deepseek-harness\\default-workspace',
  pythonPath: 'python',
}

function resolveConfig(raw) {
  const config = { ...DEFAULTS, ...(raw || {}) }
  if (!config.workspace) config.workspace = process.cwd()
  return config
}

// ---------------------------------------------------------------- 数据

function readJson(file, fallback) {
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'))
  } catch {
    return fallback
  }
}

function loadCatalog(config) {
  const file = path.join(config.workspace, 'output', '商品映射表.json')
  const data = readJson(file, null)
  if (!data || !Array.isArray(data.rows)) return { ok: false, error: `读不到映射表：${file}` }
  return { ok: true, file, summary: data.summary || {}, rows: data.rows }
}

const DEFAULT_SCRIPTS = {
  version: 1,
  intents: [
    {
      key: 'ship_time',
      match: ['什么时候发货', '几天发货', '多久发货', '发货时间', '今天发', '能尽快发'],
      reply: '亲，这款现货，下单后 48 小时内发出（节假日顺延），发出后会有物流单号，您可以在订单里查看～',
    },
    {
      key: 'size',
      match: ['尺码', '码数', '多高', '多重', '身高', '体重', '均码', '穿多大'],
      reply: '亲，这款是均码/弹力款，适合身高 {height}、体重 {weight} 左右；您把身高体重发我，我帮您确认更稳～',
      placeholders: { height: '150-175cm', weight: '80-140斤' },
    },
    {
      key: 'material',
      match: ['什么材质', '面料', '成分', '会不会过敏', '透气吗', '厚薄'],
      reply: '亲，这款面料是 {material}，{thickness}，贴身柔软透气；具体参数我也可以发您详情页截图～',
      placeholders: { material: '天鹅绒/包芯丝', thickness: '薄款' },
    },
    {
      key: 'price',
      match: ['多少钱', '便宜点', '优惠', '活动', '包邮吗', '运费'],
      reply: '亲，当前价格是 {price}，店铺活动会自动抵扣；满 {freeShip} 包邮，您拍下就是活动价～',
      placeholders: { price: '见商品页', freeShip: '20 元' },
    },
    {
      key: 'return',
      match: ['退货', '退款', '换货', '不合适', '七天', '无理由'],
      reply: '亲，支持 7 天无理由退换（不影响二次销售）；有质量问题我们承担运费，您放心拍～',
    },
    {
      key: 'urge',
      match: ['催', '怎么还没发', '什么时候到', '物流不动'],
      reply: '亲，我帮您查了，包裹已在途中/已催仓库加急，今天会有物流更新；给您添麻烦了～',
    },
    {
      key: 'invoice',
      match: ['发票', '开票'],
      reply: '亲，支持开电子发票，您下单后把抬头和税号发我，我这边帮您登记～',
    },
  ],
  fallback: '亲，收到～我看下您问的这个问题，马上回复您（如未及时回复可直接留言，看到第一时间处理）。',
}

function loadScripts(config) {
  const dir = path.join(config.workspace, 'data')
  const file = path.join(dir, '话术库.json')
  const data = readJson(file, null)
  if (data && Array.isArray(data.intents)) return { file, data, created: false }
  try {
    fs.mkdirSync(dir, { recursive: true })
    fs.writeFileSync(file, JSON.stringify(DEFAULT_SCRIPTS, null, 2), 'utf8')
  } catch {
    /* 只读工作区时忽略 */
  }
  return { file, data: DEFAULT_SCRIPTS, created: true }
}

const AUTO_DEFAULTS = {
  enabled: false,
  autoSend: false,
  cooldownMs: 8000,
  blockedIntents: ['refund', 'return', 'invoice'],
  shops: [],
  seen: {},
  last: null,
}

function autoFile(config) {
  return path.join(config.workspace, 'data', '自动回复配置.json')
}

function loadAuto(config) {
  const data = readJson(autoFile(config), null)
  return { ...AUTO_DEFAULTS, ...(data || {}), blockedIntents: (data && data.blockedIntents) || AUTO_DEFAULTS.blockedIntents }
}

function saveAuto(config, data) {
  const file = autoFile(config)
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true })
    fs.writeFileSync(file, JSON.stringify(data, null, 2), 'utf8')
    return true
  } catch {
    return false
  }
}

function productVars(row) {
  const title = `${row.offer_title || ''} ${row.pdd_title || ''}`
  const material = title.includes('马油') ? '马油/油亮面料'
    : title.includes('包芯丝') ? '包芯丝'
      : title.includes('天鹅绒') ? '天鹅绒'
        : title.includes('棉') ? '棉质'
          : '弹力面料'
  const thickness = /加绒|加厚|保暖/.test(title) ? '加绒加厚款'
    : /薄|夏|超薄|冰丝/.test(title) ? '薄款'
      : '常规厚度'
  return {
    price: row.offer_price ? `¥${row.offer_price}` : '见商品页',
    material,
    thickness,
    stock: row.offer_stock != null ? String(row.offer_stock) : '',
    offer_title: row.offer_title || row.pdd_title || '',
  }
}

function priceRange(row) {
  const prices = (row.pdd_skus || []).map((s) => Number(s.price)).filter((n) => n > 0)
  if (!prices.length) return ''
  const min = Math.min(...prices)
  const max = Math.max(...prices)
  return min === max ? `¥${min}` : `¥${min}~¥${max}`
}

function summarize(row) {
  return {
    goods_id: row.pdd_goods_id,
    title: row.pdd_title,
    price: priceRange(row),
    sku_count: (row.pdd_skus || []).length,
    offer_id: row.offer_id,
    offer_title: row.offer_title,
    match: row.match_type,
    score: row.score,
  }
}

function findGoods(rows, query) {
  const q = String(query || '').trim()
  if (!q) return []
  if (/^\d{6,}$/.test(q)) {
    const hit = rows.filter((r) => String(r.pdd_goods_id) === q)
    if (hit.length) return hit
    // 也允许按 1688 offerId 查
    return rows.filter((r) => String(r.offer_id) === q)
  }
  const words = q.split(/\s+/).filter(Boolean)
  return rows.filter((r) => {
    const hay = `${r.pdd_title || ''} ${r.offer_title || ''}`
    return words.every((w) => hay.includes(w))
  })
}

function detectIntent(scripts, question) {
  const q = String(question || '')
  for (const intent of scripts.intents || []) {
    if ((intent.match || []).some((k) => q.includes(k))) return intent
  }
  return null
}

function fill(template, vars) {
  return String(template).replace(/\{(\w+)\}/g, (_, k) => (vars[k] != null ? vars[k] : `{${k}}`))
}


function runPy(config, argv, timeoutMs = 60000) {
  return new Promise((resolve) => {
    const moduleName = argv[0] === 'board'
      ? 'pdd_workbench.engine.pdd_board'
      : argv[0] === 'shop_scan'
        ? 'pdd_workbench.engine.cs_shop_scan'
        : 'pdd_workbench.engine.cs_client'
    const args = ['board', 'shop_scan'].includes(argv[0]) ? [] : argv
    const child = spawn(config.pythonPath || 'python',
      ['-m', moduleName, ...args],
      { cwd: config.projectDir, windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' } })
    let out = ''
    let err = ''
    const timer = setTimeout(() => { try { child.kill() } catch {} }, timeoutMs)
    child.stdout?.on('data', (c) => { out += c })
    child.stderr?.on('data', (c) => { err += c })
    child.on('error', (e) => { clearTimeout(timer); resolve({ ok: false, error: e.message }) })
    child.on('close', (code) => {
      clearTimeout(timer)
      const line = out.trim().split(/\r?\n/).filter(Boolean).pop() || ''
      try { resolve(JSON.parse(line)) }
      catch { resolve({ ok: code === 0, raw: out.slice(-800), err: err.slice(-300) }) }
    })
  })
}

// ---------------------------------------------------------------- 插件

const SYSTEM_RE = /服务用语|了解更多|机器人|快捷回复|请输入|点击左侧|窗口最大化|商品推荐|查询消费者|发送$|^发送/
function pickBuyerMessage(msgs) {
  for (let i = msgs.length - 1; i >= 0; i -= 1) {
    const m = msgs[i]
    if (Number(m.x || 0) >= 620) continue
    const t = String(m.text || '').trim()
    if (t.length < 2 || SYSTEM_RE.test(t)) continue
    return t
  }
  return ''
}

async function autoOnce(config) {
  const cfg = loadAuto(config)
  if (!cfg.enabled) return
  const shops = Array.isArray(cfg.shops) && cfg.shops.length ? cfg.shops : ['']
  const seen = cfg.seen || {}
  const catalog = loadCatalog(config)
  const scripts = loadScripts(config)
  for (const shop of shops) {
    const read = shop
      ? await runPy(config, ['switch_shop', shop], 110000)
      : await runPy(config, ['read'], 110000)
    if (!read || !read.ok) continue
    const msgs = read.messages || []
    const question = pickBuyerMessage(msgs)
    if (!question) continue
    if (/将窗口最大化|请点击左侧会话|暂无会话|无相关订单|近90天无相关订单/.test(question)) continue
    const key = shop || read.shop || 'current'
    if (seen[key] === question) continue
    let productId = ''
    const allText = msgs.map((m) => m.text || '').join('\n')
    const m = allText.match(/商品ID[:：]?\s*(\d{6,})/) || allText.match(/\b(\d{12,})\b/)
    if (m) productId = m[1]
    let product = null
    if (catalog.ok) {
      let hit = productId ? findGoods(catalog.rows, productId)[0] : null
      if (!hit) {
        hit = catalog.rows.find((r) => {
          const t = String(r.pdd_title || r.offer_title || '')
          return t && question.includes(t.slice(0, Math.min(8, t.length)))
        })
      }
      if (hit) product = { ...summarize(hit), offer_title: hit.offer_title,
        offer_stock: hit.offer_stock, offer_price: hit.offer_price }
    }
    const intent = detectIntent(scripts.data, question)
    const blocked = (intent && (cfg.blockedIntents || []).includes(intent.key))
      || /退款|退货|换货|地址|投诉|差评|发票/.test(question)
    const vars = { ...(intent?.placeholders || {}) }
    if (product) Object.assign(vars, productVars(product))
    const reply = intent ? fill(intent.reply, vars) : fill(scripts.data.fallback || '', vars)
    let sent = false
    if (cfg.autoSend && !blocked) {
      const r = await runPy(config, ['send', reply], 110000)
      sent = !!(r && r.ok)
    }
    seen[key] = question
    cfg.last = { shop: key, question, reply, sent, at: Date.now() }
  }
  cfg.seen = seen
  saveAuto(config, cfg)
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)

  ctx.effect(() =>
    ctx.webServer.register({
      kind: 'exact',
      path: config.routePath,
      handler: async (req, res) => {
        const url = new URL(req.url || '/', 'http://localhost')
        const what = url.searchParams.get('what') || 'catalog'
        const catalog = loadCatalog(config)
        res.setHeader('content-type', 'application/json; charset=utf-8')
        if (what === 'catalog') {
          res.end(JSON.stringify({ ok: catalog.ok, summary: catalog.summary,
            count: (catalog.rows || []).length,
            rows: (catalog.rows || []).slice(0, 50).map(summarize) }))
          return
        }
        res.statusCode = 400
        res.end(JSON.stringify({ ok: false, error: `不支持: ${what}` }))
      },
    }),
  )

  // 实时看板：现拉网页版数据（商品分组 / 红线覆盖 / 映射表）
  ctx.effect(() =>
    ctx.webServer.register({
      kind: 'exact',
      path: '/pdd-cs/board',
      handler: async (req, res) => {
        res.setHeader('content-type', 'application/json; charset=utf-8')
        res.setHeader('cache-control', 'no-store')
        const data = await runPy(config, ['board'], 60000)
        res.statusCode = data && data.ok ? 200 : 500
        res.end(JSON.stringify(data))
      },
    }),
  )

  // 自动回复配置：/pdd-cs/auto-reply?action=on|off|send-on|send-off
  ctx.effect(() =>
    ctx.webServer.register({
      kind: 'exact',
      path: '/pdd-cs/auto-reply',
      handler: async (req, res) => {
        const url = new URL(req.url || '/', 'http://localhost')
        const action = url.searchParams.get('action') || ''
        const cfg = loadAuto(config)
        if (action === 'on') cfg.enabled = true
        if (action === 'off') cfg.enabled = false
        if (action === 'send-on') { cfg.enabled = true; cfg.autoSend = true }
        if (action === 'send-off') cfg.autoSend = false
        if (action) saveAuto(config, cfg)
        const catalog = loadCatalog(config)
        res.setHeader('content-type', 'application/json; charset=utf-8')
        res.end(JSON.stringify({
          ok: true,
          enabled: !!cfg.enabled,
          autoSend: !!cfg.autoSend,
          cooldownMs: cfg.cooldownMs,
          blockedIntents: cfg.blockedIntents,
          last: cfg.last || null,
          mapping_rows: catalog.ok ? (catalog.rows || []).length : 0,
        }))
      },
    }),
  )

  const tools = ctx.get('tools')
  if (!tools) return
  const json = (value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }]
  const clean = (value) => JSON.parse(JSON.stringify(value))

  const reg = (def) => ctx.effect(() => tools.register(def))

  reg({
    name: 'cs_product',
    description:
      '客服商品库查询（数据来自工作区 商品映射表.json，不实时爬 1688）：按 PDD 商品ID、1688 offerId 或标题关键词查商品，返回价格区间、SKU 数量、1688 货源与映射质量。',
    parameters: {
      type: 'object',
      properties: {
        query: { type: 'string', description: '商品ID / 1688 offerId / 标题关键词' },
        limit: { type: 'number', description: '返回条数，默认 10' },
      },
      required: ['query'],
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    async execute(args) {
      const catalog = loadCatalog(config)
      if (!catalog.ok) return { ok: false, error: catalog.error }
      const hits = findGoods(catalog.rows, args.query).slice(0, Number(args.limit) || 10)
      return { ok: true, count: hits.length, rows: hits.map((r) => ({ ...summarize(r),
        skus: (r.pdd_skus || []).slice(0, 20) })) }
    },
  })

  reg({
    name: 'cs_suggest',
    description:
      '客服建议回复：给买家问题（可带商品ID），按工作区话术库匹配意图并填充商品信息，输出一条可直接发送的回复。默认只生成建议，不自动发送。',
    parameters: {
      type: 'object',
      properties: {
        question: { type: 'string', description: '买家原话' },
        productId: { type: 'string', description: '可选的 PDD 商品ID（用来填价格/尺码）' },
      },
      required: ['question'],
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    async execute(args) {
      const catalog = loadCatalog(config)
      const scripts = loadScripts(config)
      const intent = detectIntent(scripts.data, args.question)
      const vars = { ...(intent?.placeholders || {}) }
      let product = null
      if (args.productId && catalog.ok) {
        const hit = findGoods(catalog.rows, args.productId)[0]
        if (hit) {
          product = summarize(hit)
          vars.price = product.price || vars.price
          vars.material = (hit.offer_title || '').includes('马油') ? '马油/油亮面料' : vars.material
        }
      }
      const reply = intent ? fill(intent.reply, vars) : fill(scripts.data.fallback || '', vars)
      return {
        ok: true,
        intent: intent?.key || 'fallback',
        reply,
        product,
        scripts_file: scripts.file,
        scripts_created: scripts.created,
        note: '默认只生成建议，不自动发送',
      }
    },
  })

  reg({
    name: 'cs_scripts',
    description: '查看/校验客服话术库（工作区 data/话术库.json），返回意图列表与关键词；首次调用会自动生成默认话术库。',
    parameters: {
      type: 'object',
      properties: {
        intent: { type: 'string', description: '只看某个意图的完整话术' },
      },
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    async execute(args) {
      const scripts = loadScripts(config)
      const intents = scripts.data.intents || []
      if (args.intent) {
        const hit = intents.find((i) => i.key === args.intent)
        return { ok: !!hit, file: scripts.file, intent: hit || null }
      }
      return {
        ok: true,
        file: scripts.file,
        created: scripts.created,
        fallback: scripts.data.fallback,
        intents: intents.map((i) => ({ key: i.key, match: i.match, reply: i.reply })),
      }
    },
  })

  reg({
    name: 'cs_auto_config',
    description:
      '客服自动回复开关：enabled 控制是否生成自动回复，autoSend 控制是否直接发送。默认关闭自动发送，只生成建议。',
    parameters: {
      type: 'object',
      properties: {
        enabled: { type: 'boolean', description: '开启/关闭自动回复' },
        autoSend: { type: 'boolean', description: '是否允许直接发送（默认 false）' },
        blockedIntents: { type: 'array', items: { type: 'string' }, description: '禁止自动发送的意图 key' },
        shops: { type: 'array', items: { type: 'string' }, description: '多店铺自动回复的店铺页签名列表' },
      },
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    async execute(args) {
      const cfg = loadAuto(config)
      if (typeof args.enabled === 'boolean') cfg.enabled = args.enabled
      if (typeof args.autoSend === 'boolean') cfg.autoSend = args.autoSend
      if (Array.isArray(args.blockedIntents)) cfg.blockedIntents = args.blockedIntents
      if (Array.isArray(args.shops)) cfg.shops = args.shops
      const saved = saveAuto(config, cfg)
      return { ok: true, saved, enabled: !!cfg.enabled, autoSend: !!cfg.autoSend,
        blockedIntents: cfg.blockedIntents, shops: cfg.shops }
    },
  })

  reg({
    name: 'cs_auto_reply',
    description:
      '客服自动回复（商品信息来自映射的 1688 商品）：读取当前会话最后一条买家消息（或传入 question），按 商品映射表.json 找到对应 1688 货源，用话术库生成回复；默认只返回建议，autoSend 开启且意图安全时才发送。',
    parameters: {
      type: 'object',
      properties: {
        question: { type: 'string', description: '买家问题；不传则读取当前聊天窗口最后一条' },
        productId: { type: 'string', description: '可选 PDD 商品ID / 1688 offerId' },
        send: { type: 'boolean', description: '是否发送（仍需 autoSend 开启）' },
        force: { type: 'boolean', description: '忽略 enabled 开关，仅生成建议' },
      },
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 180000,
    async execute(args) {
      const cfg = loadAuto(config)
      if (!cfg.enabled && !args.force) {
        return { ok: false, disabled: true, hint: '自动回复未开启：先调用 cs_auto_config {enabled:true}，或传 force:true 只生成建议' }
      }
      const catalog = loadCatalog(config)
      const scripts = loadScripts(config)
      let question = String(args.question || '').trim()
      let productId = String(args.productId || '').trim()
      let read = null
      if (!question) {
        read = await runPy(config, ['read'], 110000)
        if (!read || !read.ok) return { ok: false, error: '读取客服窗口失败', detail: read }
        const msgs = read.messages || []
        question = pickBuyerMessage(msgs)
        if (!productId) {
          const allText = msgs.map((m) => m.text || '').join('\n')
          const m = allText.match(/商品ID[:：]?\s*(\d{6,})/) || allText.match(/\b(\d{12,})\b/)
          if (m) productId = m[1]
        }
      }
      if (!question) return { ok: false, error: '没有读到买家问题' }
      if (/将窗口最大化|请点击左侧会话|暂无会话|无相关订单|近90天无相关订单/.test(question)) {
        return { ok: false, error: '当前没有打开买家会话：请在左侧会话列表点击一个买家，再试' }
      }

      let product = null
      if (catalog.ok && (productId || question)) {
        let hit = productId ? findGoods(catalog.rows, productId)[0] : null
        if (!hit) {
          hit = catalog.rows.find((r) => {
            const t = String(r.pdd_title || r.offer_title || '')
            return t && question.includes(t.slice(0, Math.min(8, t.length)))
          })
        }
        if (hit) product = { ...summarize(hit), offer_title: hit.offer_title, offer_cost: hit.offer_cost,
          offer_stock: hit.offer_stock, offer_price: hit.offer_price }
      }

      const intent = detectIntent(scripts.data, question)
      const blocked = !intent || (cfg.blockedIntents || []).includes(intent.key)
        || /退款|退货|换货|地址|投诉|差评|发票/.test(question)
      const vars = { ...(intent?.placeholders || {}) }
      if (product) Object.assign(vars, productVars(product))
      const reply = intent ? fill(intent.reply, vars) : fill(scripts.data.fallback || '', vars)

      const hash = createHash('sha1').update(question + '|' + (product?.goods_id || '')).digest('hex').slice(0, 12)
      const last = cfg.last || {}
      if (last.hash === hash && Date.now() - Number(last.at || 0) < Number(cfg.cooldownMs || 8000)) {
        return clean({ ok: true, duplicate: true, reply, product, intent: intent?.key || 'fallback', sent: false })
      }

      const wantSend = !!args.send && !!cfg.autoSend && !blocked
      let sent = false
      let sendResult = null
      if (wantSend) {
        sendResult = await runPy(config, ['send', reply], 110000)
        sent = !!(sendResult && sendResult.ok)
      }
      cfg.last = { hash, at: Date.now(), reply, sent, question: question.slice(0, 120) }
      saveAuto(config, cfg)

      return clean({
        ok: true,
        reply,
        intent: intent?.key || 'fallback',
        blocked,
        sent,
        send_result: sendResult,
        product,
        question,
        source: '商品映射表.json → 1688 货源',
        note: cfg.autoSend ? (blocked ? '意图敏感，仅建议不自动发送' : 'autoSend 已开启') : '仅生成建议，未发送',
      })
    },
  })

  reg({
    name: 'cs_shop_scan',
    description: '多店铺扫描（只读）：依次切换拼多多工作台各店铺页签，返回每个店铺最后一条买家消息、超时提醒，不回复。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 180000,
    async execute() {
      return await runPy(config, ['shop_scan'], 170000)
    },
  })

  reg({
    name: 'cs_client_read',
    description: '读拼多多工作台客户端当前聊天窗口（截图+OCR）：返回聊天区最后几条消息。需工作台开着并停在客服聊天页。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 120000,
    async execute() {
      return await runPy(config, ['read'], 110000)
    },
  })

  reg({
    name: 'cs_client_send',
    description: '在拼多多工作台客户端当前会话发送一条消息（点输入框→粘贴→点发送）。dryRun=true 只填入不发送；自动发送前请先用 cs_suggest 生成内容并人工确认。',
    parameters: {
      type: 'object',
      properties: {
        text: { type: 'string', description: '要发送的内容' },
        dryRun: { type: 'boolean', description: '只填入不发送' },
      },
      required: ['text'],
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 120000,
    async execute(args) {
      const argv = ['send', String(args.text)]
      if (args.dryRun) argv.push('--dry-run')
      return await runPy(config, argv, 110000)
    },
  })

  // 自动回复轮询：默认关闭；enabled=true 后每 15 秒看一次会话
  ctx.effect(() => {
    const timer = setInterval(() => { autoOnce(config).catch(() => {}) }, 15000)
    return () => clearInterval(timer)
  })

  ctx.logger?.info?.('pdd-cs: 客服插件已加载（数据源：工作区商品映射表）')
}
