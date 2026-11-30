/**
 * 1688 铺货插件：CDP 开抽屉 + UIA 真实点击（勾店铺 / 立即铺货）。
 */
import { spawn } from 'node:child_process'

export const name = 's1688-puhuo'
export const inject = []

const DEFAULTS = { projectDir: '', pythonPath: 'python', shop: '神思喵情趣小店' }

function resolveConfig(raw) {
  const c = { ...DEFAULTS, ...(raw || {}) }
  if (!c.projectDir) c.projectDir = process.cwd()
  return c
}

function runPy(config, ids, shop, platform, timeoutMs = 1800000) {
  return new Promise((resolve) => {
    let out = ''
    let err = ''
    const child = spawn(config.pythonPath || 'python',
      ['-m', 'pdd_workbench.engine.puhuo_uia', '--shop', shop, '--platform', platform, ...ids], {
        cwd: config.projectDir,
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      })
    const timer = setTimeout(() => { try { child.kill() } catch {} }, timeoutMs)
    child.stdout.on('data', (d) => { out += d.toString('utf8') })
    child.stderr.on('data', (d) => { err += d.toString('utf8') })
    child.on('close', () => {
      clearTimeout(timer)
      const lines = out.split(/\r?\n/).map((s) => s.trim()).filter(Boolean)
      const last = lines[lines.length - 1] || ''
      try {
        resolve({ ok: true, results: JSON.parse(last) })
      } catch {
        resolve({ ok: false, raw: last, err: err.slice(-800) })
      }
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const tools = ctx.get('tools')
  if (!tools) return

  ctx.effect(() => tools.register({
    name: 's1688_puhuo',
    description: '1688 铺货（真实点击）：传入 1688 offerId 列表，自动打开详情、点立即铺货、勾选店铺、提交；返回逐条结果。',
    parameters: {
      type: 'object',
      properties: {
        offers: { type: 'string', description: '1688 offerId，多个用空格或逗号分隔' },
        shop: { type: 'string', description: '目标店铺名，默认 神思喵情趣小店' },
        platform: { type: 'string', description: '目标平台密文面单，默认 拼多多' },
      },
      required: ['offers'],
      additionalProperties: false,
    },
    output: { schema: { type: 'object' }, render: (_a, v) => [{ type: 'text', text: JSON.stringify(v, null, 2) }] },
    timeoutMs: 1800000,
    async execute(args) {
      const ids = String(args.offers || '').split(/[\s,，]+/).map((s) => s.trim()).filter(Boolean)
      if (!ids.length) return { ok: false, error: 'offers 为空' }
      const shop = String(args.shop || config.shop)
      const platform = String(args.platform || '拼多多')
      return await runPy(config, ids, shop, platform)
    },
  }))

  ctx.logger?.info?.('s1688-puhuo: 已加载（UIA 真实点击铺货）')
}
