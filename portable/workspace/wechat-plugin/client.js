/**
 * Client half —— 微信通道面板（会话输入框上方的常驻条）。
 *
 * 显示监控状态、最近的往来消息，并能直接发一条。
 * 只做展示和转发，所有判断都在 Host 与 Python 侧。
 * 配色只用 --dsw-alias-* 主题 token，跟随浅色/深色。
 */

window.__ModuleLoader__.load({
  id: '@local/wechat-channel',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const BASE = '/wechat-channel'

    const styles = {
      card: {
        margin: '8px auto 0',
        maxWidth: 880,
        padding: '10px 14px',
        border: '1px solid var(--dsw-alias-border-l1)',
        borderRadius: 10,
        background: 'var(--dsw-alias-bg-layer-1)',
        color: 'var(--dsw-alias-label-primary)',
        fontSize: 13,
        lineHeight: 1.5,
      },
      head: { display: 'flex', alignItems: 'center', gap: 8 },
      title: { fontWeight: 600, fontSize: 13 },
      sub: { color: 'var(--dsw-alias-label-secondary)', fontSize: 12 },
      meta: {
        marginLeft: 'auto',
        color: 'var(--dsw-alias-label-secondary)',
        fontSize: 11,
        fontVariantNumeric: 'tabular-nums',
      },
      dot: (on) => ({
        width: 8,
        height: 8,
        borderRadius: 999,
        background: on
          ? 'var(--dsw-alias-state-success-primary)'
          : 'var(--dsw-alias-state-error-primary)',
        display: 'inline-block',
      }),
      btn: {
        appearance: 'none',
        border: '1px solid var(--dsw-alias-border-l1)',
        background: 'transparent',
        color: 'var(--dsw-alias-label-primary)',
        borderRadius: 6,
        padding: '2px 10px',
        fontSize: 12,
        cursor: 'pointer',
      },
      list: {
        marginTop: 8,
        paddingTop: 8,
        borderTop: '1px dashed var(--dsw-alias-border-l1)',
        maxHeight: 180,
        overflowY: 'auto',
        display: 'flex',
        flexDirection: 'column',
        gap: 4,
      },
      row: (mine) => ({
        display: 'flex',
        gap: 8,
        alignItems: 'baseline',
        justifyContent: mine ? 'flex-end' : 'flex-start',
      }),
      bubble: (mine) => ({
        maxWidth: '78%',
        padding: '4px 9px',
        borderRadius: 8,
        fontSize: 12,
        background: mine
          ? 'var(--dsw-alias-brand-primary)'
          : 'var(--dsw-alias-bg-layer-2)',
        color: mine ? '#fff' : 'var(--dsw-alias-label-primary)',
        border: mine ? 'none' : '1px solid var(--dsw-alias-border-l1)',
        wordBreak: 'break-word',
        whiteSpace: 'pre-wrap',
      }),
      time: {
        color: 'var(--dsw-alias-label-secondary)',
        fontSize: 10.5,
        fontVariantNumeric: 'tabular-nums',
      },
      form: { display: 'flex', gap: 6, marginTop: 8 },
      input: {
        flex: 1,
        padding: '5px 9px',
        fontSize: 12,
        borderRadius: 6,
        border: '1px solid var(--dsw-alias-border-l1)',
        background: 'var(--dsw-alias-bg-layer-2)',
        color: 'var(--dsw-alias-label-primary)',
        outline: 'none',
      },
      err: { color: 'var(--dsw-alias-state-error-primary)', fontSize: 12 },
      soft: { color: 'var(--dsw-alias-label-secondary)' },
    }

    function hhmm(iso) {
      if (!iso) return ''
      const m = String(iso).match(/(\d{2}:\d{2})/)
      return m ? m[1] : ''
    }

    function Panel() {
      const [state, setState] = React.useState({ loading: true, error: null, data: null })
      const [draft, setDraft] = React.useState('')
      const [sending, setSending] = React.useState(false)
      const [note, setNote] = React.useState(null)
      const [open, setOpen] = React.useState(true)

      const load = React.useCallback(() => {
        fetch(BASE + '/state', { headers: { accept: 'application/json' } })
          .then((r) => r.json())
          .then((body) => setState({ loading: false, error: null, data: body }))
          .catch((error) =>
            setState({ loading: false, error: '读取失败: ' + error.message, data: null }),
          )
      }, [])

      React.useEffect(() => {
        load()
        const timer = setInterval(load, 4000)
        return () => clearInterval(timer)
      }, [load])

      const send = React.useCallback(() => {
        const text = draft.trim()
        if (!text || sending) return
        setSending(true)
        setNote(null)
        fetch(BASE + '/send', {
          method: 'POST',
          headers: { 'content-type': 'application/json' },
          body: JSON.stringify({ text }),
        })
          .then((r) => r.json())
          .then((body) => {
            if (body.ok) {
              setDraft('')
              setNote(body.sent ? '已发送' : '已提交，但没在会话里确认到')
              load()
            } else {
              setNote('发送失败: ' + (body.error || '未知错误'))
            }
          })
          .catch((error) => setNote('发送失败: ' + error.message))
          .finally(() => setSending(false))
      }, [draft, sending, load])

      const data = state.data || {}
      const status = data.status || {}
      const online = Boolean(status.running && status.window)
      const messages = data.messages || []

      const head = h(
        'div',
        { style: styles.head },
        h('span', { style: styles.dot(online) }),
        h('span', { style: styles.title }, '微信通道'),
        h(
          'span',
          { style: styles.sub },
          status.running
            ? status.window
              ? '监控中 · ' + (data.target || '')
              : '进程在跑，但微信窗口没抓到'
            : '桥接进程未运行',
        ),
        h(
          'span',
          { style: styles.meta },
          status.lastPollAt ? '上次 ' + hhmm(status.lastPollAt) : '—',
        ),
        h(
          'button',
          { type: 'button', style: styles.btn, onClick: () => setOpen((v) => !v) },
          open ? '收起' : '展开',
        ),
        h('button', { type: 'button', style: styles.btn, onClick: load }, '刷新'),
      )

      if (state.error) {
        return h('div', { style: styles.card }, head, h('div', { style: styles.err }, state.error))
      }

      const rows = []
      if (open) {
        for (let i = Math.max(0, messages.length - 8); i < messages.length; i += 1) {
          const m = messages[i]
          const mine = m.dir === 'out'
          rows.push(
            h(
              'div',
              { key: i, style: styles.row(mine) },
              h('span', { style: styles.time }, hhmm(m.at)),
              h('span', { style: styles.bubble(mine) }, m.text),
            ),
          )
        }
        if (rows.length === 0) {
          rows.push(h('div', { key: 'empty', style: styles.soft }, '还没有往来消息'))
        }
      }

      const body = h(
        'div',
        null,
        open ? h('div', { style: styles.list }, rows) : null,
        h(
          'div',
          { style: styles.form },
          h('input', {
            style: styles.input,
            value: draft,
            placeholder: '发给 ' + (data.target || '联系人') + '…',
            onChange: (e) => setDraft(e.target.value),
            onKeyDown: (e) => {
              if (e.key === 'Enter') send()
            },
          }),
          h(
            'button',
            {
              type: 'button',
              style: styles.btn,
              onClick: send,
              disabled: sending || !draft.trim(),
            },
            sending ? '发送中' : '发送',
          ),
        ),
        note
          ? h(
              'div',
              {
                style: {
                  marginTop: 6,
                  fontSize: 12,
                  color: note.startsWith('发送失败')
                    ? 'var(--dsw-alias-state-error-primary)'
                    : 'var(--dsw-alias-label-secondary)',
                },
              },
              note,
            )
          : null,
      )

      return h('div', { style: styles.card }, head, body)
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('conversation.composer.dock', () =>
          ctx.slots.register(
            { name: 'conversation.composer.dock', id: 'wechat-channel', order: 30 },
            Panel,
          ),
        )
      },
    }
  },
})
