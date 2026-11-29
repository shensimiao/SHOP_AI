/**
 * 拼多多扫码登录插件（Host half）。
 *
 * 把「打开商家后台 → 截取完整二维码 → 发微信 → 等扫码 → 保存 cookie」
 * 固化成一条工具调用，避免每次临时写脚本、截半张二维码。
 */
import { spawn } from 'node:child_process'
import { fileURLToPath } from 'node:url'

export const inject = ['tools']

const DEFAULT_CONFIG = {
  projectDir: '',
  pythonPath: 'python',
  port: 9600,
  target: 'God of Cat',
  timeoutSec: 240,
}

function normalize(raw) {
  const config = { ...DEFAULT_CONFIG, ...(raw || {}) }
  if (!config.projectDir) config.projectDir = process.cwd()
  config.port = Number(config.port) || 9600
  config.timeoutSec = Math.max(60, Math.min(300, Number(config.timeoutSec) || 240))
  return config
}

function runLogin(config, timeout, send) {
  const script = fileURLToPath(new URL('./qr_login.py', import.meta.url))
  const args = [
    script,
    '--timeout', String(timeout),
    '--port', String(config.port),
    '--target', String(config.target || 'God of Cat'),
  ]
  if (!send) args.push('--no-send')

  return new Promise((resolve) => {
    let child
    try {
      child = spawn(config.pythonPath || 'python', args, {
        cwd: config.projectDir,
        windowsHide: true,
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
          ...process.env,
          PYTHONPATH: config.projectDir,
          PYTHONIOENCODING: 'utf-8',
          PDD_LOG_STREAM: 'stderr',
        },
      })
    } catch (error) {
      resolve({ ok: false, error: `无法启动 Python: ${error.message}` })
      return
    }

    let out = ''
    let err = ''
    const timer = setTimeout(() => {
      try { child.kill() } catch { /* ignore */ }
    }, (timeout + 35) * 1000)

    child.stdout?.on('data', (chunk) => { out += chunk })
    child.stderr?.on('data', (chunk) => { err += chunk })
    child.on('error', (error) => {
      clearTimeout(timer)
      resolve({ ok: false, error: error.message })
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      const line = out.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).reverse()
        .find((l) => l.startsWith('{'))
      if (line) {
        try { resolve(JSON.parse(line)); return } catch { /* fall through */ }
      }
      const tail = err.trim().split(/\r?\n/).pop() || ''
      resolve({
        ok: false,
        exitCode: code,
        error: tail.slice(0, 300) || `登录脚本未返回结果（exit ${code}）`,
      })
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = normalize(rawConfig)
  const tools = ctx.get('tools')
  if (!tools) throw new Error('pdd-login 需要 tools 服务')

  ctx.effect(() =>
    tools.register({
      name: 'pdd_qr_login',
      description:
        '拼多多商家后台扫码登录：打开登录页，截取完整且可解码的二维码发到微信，等店主扫码后保存 cookie。'
        + '二维码只会在 OpenCV 解码成功后发送，避免截半张；默认 4 分钟超时，可重复调用刷新二维码。',
      parameters: {
        type: 'object',
        properties: {
          timeout: {
            type: 'number',
            description: '等待扫码的秒数，60–300，默认 240',
          },
          send: {
            type: 'boolean',
            description: '是否把二维码发到微信；false 时只截图校验并返回路径，默认 true',
          },
        },
        additionalProperties: false,
      },
      output: {
        schema: { type: 'object' },
        render: (_args, value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }],
      },
      async execute(args) {
        const timeout = Math.max(60, Math.min(300, Number(args?.timeout) || config.timeoutSec))
        const send = args?.send !== false
        return runLogin(config, timeout, send)
      },
    }),
  )
}
