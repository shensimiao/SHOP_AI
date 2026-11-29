/**
 * 拼多多新商品发布插件（@local/pdd-publish）
 *
 * 把工作区已验证的发布脚本包装成 DSH 工具：
 *   pdd_publish_one    发布单个商品（类目关键词 + 标题 + 编码 + 图片编码）
 *   pdd_publish_batch  批量发布（调用 batch_publish.py，limit 条）
 *   pdd_publish_state  读取最近一次批量结果
 *
 * 依赖：Edge 以 --remote-debugging-port=9600 启动并已登录商家后台。
 */
import { spawn } from 'node:child_process'
import fs from 'node:fs'
import path from 'node:path'

export const name = 'pdd-publish'
export const inject = []

const DEFAULTS = {
  workspace: 'C:\\Users\\z1137\\Desktop\\qq pdd work',
  pythonPath: 'C:\\Users\\z1137\\AppData\\Local\\Programs\\Python\\Python310\\python.exe',
  timeoutMs: 300000,
}

function resolveConfig(raw) {
  return { ...DEFAULTS, ...(raw || {}) }
}

function json(v) {
  return [{ type: 'text', text: JSON.stringify(v, null, 2) }]
}

function runPy(config, argv, timeoutMs) {
  return new Promise((resolve) => {
    const child = spawn(config.pythonPath, argv, {
      cwd: config.workspace,
      windowsHide: true,
      stdio: ['ignore', 'pipe', 'pipe'],
    })
    let out = ''
    let err = ''
    const timer = setTimeout(() => {
      try { child.kill() } catch {}
    }, timeoutMs || config.timeoutMs)
    child.stdout.on('data', (d) => { out += d.toString('utf8') })
    child.stderr.on('data', (d) => { err += d.toString('utf8') })
    child.on('close', (code) => {
      clearTimeout(timer)
      resolve({ ok: code === 0, code, stdout: out.slice(-4000), stderr: err.slice(-2000) })
    })
    child.on('error', (e) => {
      clearTimeout(timer)
      resolve({ ok: false, code: -1, stdout: out, stderr: String(e) })
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const tools = ctx.get('tools')
  if (!tools) {
    ctx.logger?.warn?.('pdd-publish: tools 服务不可用')
    return
  }
  const reg = (def) => ctx.effect(() => tools.register(def))

  reg({
    name: 'pdd_publish_one',
    description: '在拼多多商家后台发布 1 个新商品：自动选类目（关键词）、填标题与价格 999、按编码从图片空间勾选 800×800 图、提交并上架。要求 Edge 已开 9600 调试端口并登录。',
    parameters: {
      type: 'object',
      properties: {
        code: { type: 'string', description: '商品编码（用于图片搜索与记录，如 107125-107127）' },
        title: { type: 'string', description: '商品标题（≤30 汉字）' },
        categoryKeyword: { type: 'string', description: '类目搜索关键词，默认“润滑液”' },
        imageCode: { type: 'string', description: '图片搜索用的编码，默认同 code' },
      },
      required: ['code', 'title'],
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 300000,
    async execute(args) {
      const cat = args.categoryKeyword || '润滑液'
      const img = args.imageCode || args.code
      const r = await runPy(config, ['scripts/publish_product.py', cat, args.code, args.title, img], 290000)
      const m = /goods_add\/success\?goods_id=(\d+)/.exec(r.stdout || '')
      return { ok: r.ok && !!m, goodsId: m ? m[1] : null, stdout: r.stdout, stderr: r.stderr }
    },
  })

  reg({
    name: 'pdd_publish_batch',
    description: '批量发布批次01 剩余商品（跳过喷剂与已处理项），limit 控制本次条数。',
    parameters: {
      type: 'object',
      properties: { limit: { type: 'number', description: '本次发布条数，默认 3' } },
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    timeoutMs: 3600000,
    async execute(args) {
      const limit = String(args.limit || 3)
      const r = await runPy(config, ['scripts/batch_publish.py', limit], 3500000)
      return { ok: r.ok, stdout: r.stdout, stderr: r.stderr }
    },
  })

  reg({
    name: 'pdd_publish_state',
    description: '读取批量发布结果（output/batch01_result.json）与发布记录（发布批次/发布记录.csv 行数）。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
    async execute() {
      const f = path.join(config.workspace, 'output', 'batch01_result.json')
      let data = null
      try { data = JSON.parse(fs.readFileSync(f, 'utf8')) } catch {}
      return { ok: !!data, file: f, done: data?.done?.length ?? 0, skipped: data?.skipped?.length ?? 0 }
    },
  })

  ctx.logger?.info?.('pdd-publish: 发布插件已加载')
}
