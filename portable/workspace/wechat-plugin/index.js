/**
 * Host half —— 微信交互通道（会话驻留）。
 *
 * 职责：
 *   1. 托管一个常驻 Python 桥接进程（pdd_workbench.wechat.bridge），
 *      由它每 N 秒 OCR 一次微信窗口；Host 只消费它输出的 NDJSON。
 *      进程随插件激活而启动、随插件卸载而结束——这就是「驻留」的含义，
 *      不再依赖外部手工拉起的脚本，也不占用户一个终端窗口。
 *   2. 把收到的消息和监控状态暂存在内存里，向 Client 面板提供同源 JSON。
 *   3. 注册三个工具，让 Agent 不经过 shell 就能查收件箱、发消息、看状态。
 */
import { spawn } from 'node:child_process'
import { randomUUID } from 'node:crypto'
import { appendFileSync, mkdirSync, readFileSync, writeFileSync, existsSync } from 'node:fs'
import path from 'node:path'

export const name = 'wechat-channel'

/** 没有 webServer 的 profile 里保持不激活，而不是抛错。 */
export const inject = ['webServer']

const DEFAULTS = {
  projectDir: '',
  pythonPath: 'python',
  target: 'God of Cat',
  // 监控窗口标题；留空=读 data/wechat/window.json，再回退「微信」
  windowTitle: '',
  pollIntervalSec: 6,
  routePath: '/wechat-channel',
  restartDelayMs: 5000,
  maxMessages: 200,
  // 把收到的微信消息投递给会话（否则消息只停在内存里，没人处理）
  deliverPrompt: true,
  // 投递目标会话；留空 = 最近活跃的顶层会话
  sessionId: '',
  // 单前缀（兼容旧配置）；多前缀用 routes: [{prefix, sessionId}]
  prefix: '',
  routes: [],
  // 运行中的会话用 steer（最近一个 step 边界插话），空闲会话用 queue
  steerWhileRunning: true,
}

const CONTENT_TYPE = 'application/json; charset=utf-8'

function resolveConfig(raw) {
  const config = { ...DEFAULTS, ...(raw || {}) }
  if (!config.projectDir) config.projectDir = process.cwd()
  if (!config.routePath) config.routePath = '/wechat-channel'
  return config
}

/** 常驻桥接进程的托管器。 */
class Bridge {
  constructor(ctx, config, hooks = {}) {
    this.ctx = ctx
    this.config = config
    this.onInbound = typeof hooks.onInbound === 'function' ? hooks.onInbound : null
    this.child = null
    this.buffer = ''
    this.seq = 0
    this.pending = new Map()
    this.messages = []
    this.status = {
      running: false,
      ready: false,
      window: false,
      lastPollAt: null,
      lastError: null,
      lastStderr: null,
      startedAt: null,
      restarts: 0,
      delivered: 0,
      lastDeliverAt: null,
      lastDeliverTo: null,
      lastDeliverError: null,
    }
    this.disposed = false
  }

  start() {
    if (this.disposed) return
    const bin = this.config.pythonPath || 'python'
    const args = [
      '-m', 'pdd_workbench.wechat.bridge',
      '--target', this.config.target,
      '--interval', String(this.config.pollIntervalSec),
    ]
    let child
    try {
      child = spawn(bin, args, {
        cwd: this.config.projectDir,
        windowsHide: true,
        // 关键：stdin 绝不能接管道。实测接管道 + 后台线程阻塞读，
        // 会把子进程里 onnxruntime 的推理卡死（analyze 30s 不返回）；
        // 改成 ignore 后同样的调用 2.4s 完成。命令改走文件信箱。
        stdio: ['ignore', 'pipe', 'pipe'],
        env: {
          ...process.env,
          PYTHONIOENCODING: 'utf-8',
          WECHAT_WINDOW_TITLE: this.config.windowTitle || '',
          // NDJSON 协议要求 stdout 干净，日志改走 stderr
          PDD_LOG_STREAM: 'stderr',
        },
      })
    } catch (error) {
      this.status.lastError = `无法启动 Python: ${error.message}`
      this.scheduleRestart()
      return
    }

    this.child = child
    this.status.running = true
    this.status.startedAt = new Date().toISOString()
    this.startedAtMs = Date.now()
    this.ctx.logger?.info?.(`wechat-channel: 桥接进程已启动 pid=${child.pid}`)

    child.stdout?.setEncoding('utf8')
    child.stdout?.on('data', (chunk) => this.onData(chunk))
    child.stderr?.setEncoding('utf8')
    child.stderr?.on('data', (chunk) => {
      const line = String(chunk).trim().split(/\r?\n/).pop()
      if (!line) return
      this.status.lastStderr = line.slice(0, 200)
      // 桥接进程把日志走 stderr（stdout 只放 NDJSON），
      // 所以不能把任何一行 stderr 都当成错误。
      if (/ERROR|Traceback|Exception/i.test(line)) {
        this.status.lastError = line.slice(0, 200)
      }
    })
    child.on('error', (error) => {
      this.status.running = false
      this.status.lastError = `桥接进程错误: ${error.message}`
    })
    child.on('close', (code) => {
      this.status.running = false
      this.child = null
      for (const [, resolve] of this.pending) resolve({ ok: false, error: '桥接进程已退出' })
      this.pending.clear()
      if (!this.disposed) {
        this.ctx.logger?.warn?.(`wechat-channel: 桥接进程退出 code=${code}，准备重启`)
        this.scheduleRestart()
      }
    })
  }

  scheduleRestart() {
    if (this.disposed) return
    const delay = Number(this.config.restartDelayMs) || 5000
    this.status.restarts += 1
    const timer = setTimeout(() => {
      if (!this.disposed) this.start()
    }, delay)
    timer.unref?.()
  }

  onData(chunk) {
    this.buffer += chunk
    let idx
    while ((idx = this.buffer.indexOf('\n')) >= 0) {
      const line = this.buffer.slice(0, idx).trim()
      this.buffer = this.buffer.slice(idx + 1)
      if (!line) continue
      let msg
      try {
        msg = JSON.parse(line)
      } catch {
        continue
      }
      this.onMessage(msg)
    }
  }

  onMessage(msg) {
    if (msg.type === 'ready') {
      this.status.ready = true
      return
    }
    if (msg.type === 'poll') {
      this.status.window = Boolean(msg.ok)
      this.status.lastPollAt = new Date().toISOString()
      // 成功一次就清掉旧错误，否则面板会一直挂着早已恢复的报错
      this.status.lastError = msg.error ? String(msg.error).slice(0, 200) : null
      return
    }
    if (msg.type === 'message') {
      const item = {
        at: msg.at || new Date().toISOString(),
        from: msg.from || this.config.target,
        text: msg.text || '',
        dir: 'in',
      }
      // 重启时桥接进程会重发历史消息；同一个 (at,text) 只保留一条，
      // 否则每重启一次面板就多一份重复记录。
      const dup = this.messages.some(
        (m) => m.at === item.at && m.text === item.text && m.dir === item.dir,
      )
      if (dup) return
      this.messages.push(item)
      if (this.messages.length > this.config.maxMessages) {
        this.messages = this.messages.slice(-this.config.maxMessages)
      }
      // 直接投递给会话：不投递的话消息只停在内存里，店主等不到任何回复。
      // 桥接进程启动时会重放历史，所以只投递「启动之后」的消息。
      const atMs = Date.parse(String(item.at).replace(' ', 'T'))
      const since = this.startedAtMs || 0
      // 前缀路由：命中哪个前缀就投递到对应会话，其它消息直接忽略
      const rawRoutes = Array.isArray(this.config.routes) && this.config.routes.length
        ? this.config.routes
        : [{ prefix: this.config.prefix, sessionId: this.config.sessionId }]
      const routes = rawRoutes
        .map((r) => ({ prefix: String(r.prefix || '').trim(), sessionId: r.sessionId || '' }))
        .filter((r) => r.prefix)
      let matched = null
      let deliverText = item.text
      if (routes.length) {
        const t = String(item.text || '').trim()
        matched = routes.find((r) => t.startsWith(r.prefix)) || null
        if (!matched) {
          this.status.skipped = (this.status.skipped || 0) + 1
          this.status.lastSkippedAt = new Date().toISOString()
          return
        }
        deliverText = t.slice(matched.prefix.length).replace(/^[\s:：,，、-]+/, '')
      }
      if (this.onInbound && Number.isFinite(atMs) && atMs >= since - 5000) {
        Promise.resolve()
          .then(() => this.onInbound({ ...item, text: deliverText }, matched && matched.sessionId))
          .catch((error) => {
            this.status.lastDeliverError = String(error?.message || error).slice(0, 200)
          })
      }
      return
    }
    if (msg.type === 'sent' && msg.id != null) {
      const resolve = this.pending.get(msg.id)
      if (resolve) {
        this.pending.delete(msg.id)
        resolve(msg)
      }
      if (msg.ok && msg.text) {
        this.messages.push({
          at: new Date().toISOString(),
          from: 'me',
          text: msg.text,
          dir: 'out',
        })
      }
      return
    }
    if (msg.type === 'status' && msg.id != null) {
      const resolve = this.pending.get(msg.id)
      if (resolve) {
        this.pending.delete(msg.id)
        resolve(msg)
      }
    }
  }

  get cmdFile() {
    return path.join(this.config.projectDir, 'pdd_workbench', 'data', 'wechat', 'cmd.jsonl')
  }

  /** 发命令给桥接进程（写文件信箱），等它回一行同 id 的 NDJSON。 */
  // 发消息走「截图 + OCR 校验」，慢的时候单次就 20s+，25s 会把已经发出去的
  // 消息误报成超时（实测店主收到消息但工具返回失败）。放宽到 60s。
  request(payload, timeoutMs = 60000) {
    return new Promise((resolve) => {
      if (!this.child) {
        resolve({ ok: false, error: '桥接进程未运行' })
        return
      }
      const id = ++this.seq
      const timer = setTimeout(() => {
        this.pending.delete(id)
        resolve({ ok: false, error: '等待桥接进程响应超时' })
      }, timeoutMs)
      timer.unref?.()
      this.pending.set(id, (result) => {
        clearTimeout(timer)
        resolve(result)
      })
      try {
        const file = this.cmdFile
        mkdirSync(path.dirname(file), { recursive: true })
        appendFileSync(file, JSON.stringify({ ...payload, id }) + '\n', 'utf8')
      } catch (error) {
        clearTimeout(timer)
        this.pending.delete(id)
        resolve({ ok: false, error: `写入信箱失败: ${error.message}` })
      }
    })
  }

  async send(text) {
    const result = await this.request({ cmd: 'send', text })
    // 只放确定的字段：带 undefined 的对象不是 lossless JSON，
    // 工具返回值会被 Harness 判为非法。
    const out = { ok: Boolean(result.ok), sent: Boolean(result.sent) }
    if (typeof result.error === 'string' && result.error) out.error = result.error
    if (typeof result.conversation_tail === 'string' && result.conversation_tail) {
      out.tail = result.conversation_tail
    }
    return out
  }

  snapshot() {
    const warming = this.status.running && this.status.lastPollAt === null
    return {
      ok: true,
      target: this.config.target,
      intervalSec: this.config.pollIntervalSec,
      status: { ...this.status, warming },
      messages: this.messages.slice(-30),
    }
  }

  stop() {
    this.disposed = true
    const child = this.child
    this.child = null
    if (!child) return
    const killTimer = setTimeout(() => {
      try {
        child.kill()
      } catch {
        /* ignore */
      }
    }, 1200)
    killTimer.unref?.()
  }
}

function readJsonBody(req) {
  return new Promise((resolve) => {
    let body = ''
    req.on('data', (chunk) => {
      body += chunk
      if (body.length > 1e6) body = body.slice(0, 1e6)
    })
    req.on('end', () => {
      try {
        resolve(body ? JSON.parse(body) : {})
      } catch {
        resolve({})
      }
    })
    req.on('error', () => resolve({}))
  })
}


/** 跑一条 python CLI，拿最后一行 JSON。 */
function runCli(config, argv, timeoutMs = 180000) {
  return new Promise((resolve) => {
    let child
    try {
      child = spawn(config.pythonPath || 'python',
                     ['-m', 'pdd_workbench.cli', ...argv], {
        cwd: config.projectDir || process.cwd(),
        windowsHide: true,
        env: { ...process.env, PYTHONIOENCODING: 'utf-8' },
      })
    } catch (error) {
      resolve({ ok: false, error: `无法启动 Python: ${error.message}` })
      return
    }
    let out = ''
    let err = ''
    const timer = setTimeout(() => { try { child.kill() } catch { /* ignore */ } }, timeoutMs)
    child.stdout?.on('data', (c) => { out += c })
    child.stderr?.on('data', (c) => { err += c })
    child.on('error', (e) => {
      clearTimeout(timer)
      resolve({ ok: false, error: e.message })
    })
    child.on('close', (code) => {
      clearTimeout(timer)
      const line = out.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).reverse()
        .find((l) => l.startsWith('{'))
      if (line) {
        try { resolve(JSON.parse(line)); return } catch { /* fallthrough */ }
      }
      resolve({ ok: code === 0, exitCode: code,
                detail: err.trim().split(/\r?\n/).pop()?.slice(0, 200) || '' })
    })
  })
}

export function apply(ctx, rawConfig) {
  const config = resolveConfig(rawConfig)
  const base = (config.routePath || '/wechat-channel').replace(/\/$/, '')
  const bridge = new Bridge(ctx, config, {
    onInbound: (item, sessionId) => deliverInbound(item, sessionId),
  })

  /**
   * 把一条微信消息变成一个真正的用户回合。
   *
   * 为什么必须这么做：桥接进程只把消息写进内存，之前没有任何东西把它交给
   * Agent，于是店主发完消息就一直在等——实测隔了 12 小时没人理。这里走
   * `sessionController.prompt`：空闲会话会立刻开启一回合，运行中的会话用
   * steer 在最近一个 step 边界插话，长任务等待期间也能收到消息。
   */
  async function deliverInbound(item, routeSessionId) {
    const status = bridge.status
    if (!config.deliverPrompt) return
    const sc = ctx.get('sessionController')
    if (!sc?.prompt) {
      status.lastDeliverError = 'sessionController 不可用，无法投递'
      return
    }
    const sessionId = routeSessionId || pickSessionId()
    if (!sessionId) {
      status.lastDeliverError = '找不到可投递的会话'
      return
    }
    let mode = 'queue'
    if (config.steerWhileRunning) {
      try {
        const probe = withTimeout(5000)
        const state = await sc.state({ sessionId }, probe.signal)
        probe.done()
        if (state && state.running) mode = 'steer'
      } catch {
        // 读不到状态就退回 queue，宁可晚一步也不要投递失败
      }
    }
    const content = [{
      type: 'text',
      text: `【微信·店主】${item.text}\n\n（这条来自微信通道；店主手机上只收得到 wechat_send 发出去的内容。）`,
    }]
    // 注意：prompt(request, signal) 的 signal 是必填的，漏了会在内部
    // throwIfAborted 上炸（实测报错 Cannot read properties of undefined）。
    const call = withTimeout(20000)
    try {
      await sc.prompt({
        requestId: randomUUID(),
        sessionId,
        mode,
        content,
        clientTimeZone: 'Asia/Shanghai',
      }, call.signal)
      status.delivered += 1
      status.lastDeliverAt = new Date().toISOString()
      status.lastDeliverTo = String(sessionId)
      status.lastDeliverError = null
      ctx.logger?.info?.(`wechat-channel: 已投递微信消息到会话 ${sessionId}（${mode}）`)
    } catch (error) {
      status.lastDeliverError = String(error?.message || error).slice(0, 200)
      ctx.logger?.warn?.(`wechat-channel: 投递失败 ${error?.message || error}`)
    } finally {
      call.done()
    }
  }

  function withTimeout(ms) {
    const controller = new AbortController()
    const timer = setTimeout(() => controller.abort(), ms)
    timer.unref?.()
    return { signal: controller.signal, done: () => clearTimeout(timer) }
  }

  function pickSessionId() {
    if (config.sessionId) return config.sessionId
    const agents = ctx.get('agents')
    if (agents?.roots) {
      const roots = agents.roots()
      if (roots?.length) return roots[roots.length - 1].id
    }
    const sessions = ctx.get('sessions')
    if (sessions?.list) {
      const list = sessions.list()
      if (list?.length) return list[list.length - 1].id
    }
    return ''
  }

  ctx.effect(() => {
    bridge.start()
    return () => bridge.stop()
  })

  // ---- HTTP：给 Client 面板用 ----
  ctx.effect(() =>
    ctx.webServer.register({
      kind: 'prefix',
      path: base,
      handler: async (req, res) => {
        const url = new URL(req.url || '/', 'http://localhost')
        const tail = url.pathname.slice(base.length) || '/'
        res.setHeader('content-type', CONTENT_TYPE)
        res.setHeader('cache-control', 'no-store')

        if (tail === '/state') {
          res.statusCode = 200
          res.end(JSON.stringify(bridge.snapshot()))
          return
        }
        if (tail === '/send' && req.method === 'POST') {
          const body = await readJsonBody(req)
          const text = String(body.text || '').trim()
          if (!text) {
            res.statusCode = 400
            res.end(JSON.stringify({ ok: false, error: '内容不能为空' }))
            return
          }
          const result = await bridge.send(text)
          res.statusCode = result.ok ? 200 : 500
          res.end(JSON.stringify(result))
          return
        }
        res.statusCode = 404
        res.end(JSON.stringify({ ok: false, error: `未知路径 ${tail}` }))
      },
    }),
  )

  // ---- 工具：让 Agent 直接用，不必走 shell ----
  const tools = ctx.get('tools')
  if (tools) {
    const json = (value) => [{ type: 'text', text: JSON.stringify(value, null, 2) }]

    ctx.effect(() =>
      tools.register({
        name: 'wechat_inbox',
        description:
          '读取微信交互通道收到的消息。返回监控状态与最近的消息（dir=in 是对方发来的）。神思喵袜铺的店主通过这个渠道下发指令。',
        parameters: {
          type: 'object',
          properties: {
            limit: { type: 'number', description: '最多返回多少条，默认 10' },
            onlyIncoming: { type: 'boolean', description: '只返回对方发来的，默认 true' },
          },
          additionalProperties: false,
        },
        output: {
          schema: { type: 'object' },
          render: (_args, value) => json(value),
        },
        async execute(args) {
          const limit = Number(args?.limit) > 0 ? Number(args.limit) : 10
          const onlyIn = args?.onlyIncoming !== false
          const snap = bridge.snapshot()
          let list = snap.messages
          if (onlyIn) list = list.filter((m) => m.dir === 'in')
          return {
            ok: true,
            status: snap.status,
            target: snap.target,
            messages: list.slice(-limit),
          }
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_send',
        description:
          '通过微信向店主回复一条消息。只在当前打开的会话确实是指定联系人时才发送，避免发错人。',
        parameters: {
          type: 'object',
          properties: { text: { type: 'string', description: '要发送的正文' } },
          required: ['text'],
          additionalProperties: false,
        },
        output: {
          schema: { type: 'object' },
          render: (_args, value) => json(value),
        },
        async execute(args) {
          const text = String(args?.text || '').trim()
          if (!text) return { ok: false, error: 'text 不能为空' }
          return await bridge.send(text)
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_status',
        description: '查看微信通道监控是否在跑、窗口是否可见、上次轮询时间。',
        parameters: { type: 'object', properties: {}, additionalProperties: false },
        output: {
          schema: { type: 'object' },
          render: (_args, value) => json(value),
        },
        async execute() {
          const snap = bridge.snapshot()
          return { ok: true, target: snap.target, status: snap.status }
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_windows',
        description: '列出当前可见的窗口标题，用于选择微信监控窗口。',
        parameters: { type: 'object', properties: {}, additionalProperties: false },
        output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
        async execute() {
          const titles = await new Promise((resolve) => {
            const ps = spawn('powershell', ['-NoProfile', '-Command',
              "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Process | Where-Object { $_.MainWindowTitle -ne '' } | ForEach-Object { $_.MainWindowTitle }"],
              { windowsHide: true })
            let out = ''
            ps.stdout.on('data', (d) => { out += d.toString('utf8') })
            ps.on('close', () => resolve([...new Set(out.split(/\r?\n/).map((s) => s.trim()).filter(Boolean))]))
            ps.on('error', () => resolve([]))
          })
          return { ok: true, count: titles.length, titles }
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_select_window',
        description: '选择微信监控窗口：把窗口标题写入 data/wechat/window.json，桥接下一轮轮询自动生效（无需重启）。',
        parameters: {
          type: 'object',
          properties: { title: { type: 'string', description: '完整或部分窗口标题，例如 微信 / WeChat' } },
          required: ['title'],
          additionalProperties: false,
        },
        output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
        async execute(args) {
          const title = String(args.title || '').trim()
          if (!title) return { ok: false, error: 'title 不能为空' }
          const file = path.join(config.projectDir, 'pdd_workbench', 'data', 'wechat', 'window.json')
          mkdirSync(path.dirname(file), { recursive: true })
          writeFileSync(file, JSON.stringify({ title, at: new Date().toISOString() }, null, 2), 'utf8')
          return { ok: true, title, file, note: '下一轮轮询生效' }
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_select_contact',
        description: '选择微信目标联系人：写入 data/wechat/target.json，桥接下一轮轮询/发送自动生效。',
        parameters: {
          type: 'object',
          properties: { target: { type: 'string', description: '联系人备注名，例如 喵 / God of Cat' } },
          required: ['target'],
          additionalProperties: false,
        },
        output: { schema: { type: 'object' }, render: (_a, v) => json(v) },
        async execute(args) {
          const target = String(args.target || '').trim()
          if (!target) return { ok: false, error: 'target 不能为空' }
          const file = path.join(config.projectDir, 'pdd_workbench', 'data', 'wechat', 'target.json')
          mkdirSync(path.dirname(file), { recursive: true })
          writeFileSync(file, JSON.stringify({ target, at: new Date().toISOString() }, null, 2), 'utf8')
          return { ok: true, target, file, note: '下一轮生效' }
        },
      }),
    )

    ctx.effect(() =>
      tools.register({
        name: 'wechat_send_image',
        description:
          '把本地图片发到微信（走提权 worker 的剪贴板贴图，绕过 UIPI）。可附一句说明文字，会作为单独一条发出。',
        parameters: {
          type: 'object',
          properties: {
            path: { type: 'string', description: '图片绝对路径或相对工作目录' },
            caption: { type: 'string', description: '可选说明文字' },
          },
          required: ['path'],
          additionalProperties: false,
        },
        output: {
          schema: { type: 'object' },
          render: (_args, value) => json(value),
        },
        async execute(args) {
          const p = String(args?.path || '').trim()
          if (!p) return { ok: false, error: 'path 不能为空' }
          const argv = ['wechat', 'send-image', '--path', p]
          if (args?.caption) argv.push('--text', String(args.caption))
          return await runCli(config, argv, 120000)
        },
      }),
    )
  }

  ctx.logger?.info?.(`wechat-channel: 已挂载 ${base}（目标 ${config.target}）`)
}
