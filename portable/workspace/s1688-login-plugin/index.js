/**
 * 1688 扫码登录插件：二维码自动发微信，轮询登录结果。
 */
import { spawn } from 'node:child_process'

export const name = 's1688-login'
export const inject = []

const DEFAULTS = {
  projectDir: '',
  pythonPath: 'python',
}

function resolveConfig(raw) {
  const c = { ...DEFAULTS, ...(raw || {}) }
  if (!c.projectDir) c.projectDir = process.cwd()
  return c
}

function runPy(config, args = [], timeoutMs = 280000) {
  return new Promise((resolve) => {
    let out = ''
    let err = ''
    const child = spawn(config.pythonPath || 'python',
      ['-m', 'pdd_workbench.engine.s1688_login', ...args], {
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
        resolve(JSON.parse(last))
      } catch {
        resolve({ ok: false, raw: last, err: err.slice(-500) })
      }
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const tools = ctx.get('tools')
  if (!tools) return

  ctx.effect(() => tools.register({
    name: 's1688_login',
    description: '1688 扫码登录：打开登录页，把二维码发到微信，并轮询直到登录成功（最长 4 分钟）。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: { schema: { type: 'object' }, render: (_a, v) => [{ type: 'text', text: JSON.stringify(v, null, 2) }] },
    timeoutMs: 300000,
    async execute() {
      return await runPy(config, [], 290000)
    },
  }))

  ctx.effect(() => tools.register({
    name: 's1688_status',
    description: '检查自动化 Edge 的 1688 登录状态（详情页是否还要求登录）。',
    parameters: { type: 'object', properties: {}, additionalProperties: false },
    output: { schema: { type: 'object' }, render: (_a, v) => [{ type: 'text', text: JSON.stringify(v, null, 2) }] },
    timeoutMs: 90000,
    async execute() {
      return await runPy(config, ['status'], 80000)
    },
  }))

  ctx.logger?.info?.('s1688-login: 已加载（二维码自动发微信）')
}
