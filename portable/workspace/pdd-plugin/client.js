/**
 * Client half: 售后同步面板（会话输入框下方的常驻条）。
 *
 * 只做两件事：把 Host 给的 A/B/C/D 结果画成可读的卡片，以及手动刷新。
 * 所有判断逻辑都在 Python 侧，这里不重复实现任何业务规则。
 * 配色只用 --dsw-alias-* 主题 token，跟随浅色/深色切换。
 */

window.__ModuleLoader__.load({
  id: '@local/pdd-aftersale-sync',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const ROUTE = '/pdd-aftersale/data'

    // A 可操作 / B 等退货 / C 仅退款 / D 已完结 —— 颜色语义化，用 token
    const TONES = {
      A: { color: 'var(--dsw-alias-state-warn-primary)', label: '可操作' },
      B: { color: 'var(--dsw-alias-state-idle-primary)', label: '等退货' },
      C: { color: 'var(--dsw-alias-brand-primary)', label: '仅退款' },
      D: { color: 'var(--dsw-alias-state-success-primary)', label: '已完结' },
    }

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
      head: { display: 'flex', alignItems: 'center', gap: 8, marginBottom: 8 },
      title: { fontWeight: 600, fontSize: 13 },
      sub: {
        color: 'var(--dsw-alias-label-secondary)',
        fontSize: 12,
      },
      meta: {
        marginLeft: 'auto',
        color: 'var(--dsw-alias-label-secondary)',
        fontSize: 11,
        fontVariantNumeric: 'tabular-nums',
      },
      row: { display: 'flex', gap: 8, flexWrap: 'wrap' },
      chip: {
        display: 'inline-flex',
        alignItems: 'baseline',
        gap: 6,
        padding: '3px 9px',
        borderRadius: 999,
        fontSize: 12,
        whiteSpace: 'nowrap',
        background: 'var(--dsw-alias-bg-layer-2)',
        border: '1px solid var(--dsw-alias-border-l1)',
      },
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
        maxHeight: 168,
        overflowY: 'auto',
        fontVariantNumeric: 'tabular-nums',
      },
      item: { display: 'flex', gap: 10, padding: '2px 0', fontSize: 12, alignItems: 'baseline' },
      mono: { fontFamily: 'ui-monospace, Consolas, monospace', fontSize: 11.5 },
      soft: { color: 'var(--dsw-alias-label-secondary)' },
      err: { color: 'var(--dsw-alias-state-error-primary)', fontSize: 12 },
    }

    function money(n) {
      return '¥' + Number(n || 0).toFixed(2)
    }

    function Panel() {
      const [state, setState] = React.useState({ loading: true, error: null, data: null })
      const [open, setOpen] = React.useState(true)

      const load = React.useCallback(() => {
        setState((prev) => ({ ...prev, loading: true, error: null }))
        fetch(ROUTE + '?what=gaps', { headers: { accept: 'application/json' } })
          .then((r) => r.json())
          .then((body) => {
            if (!body || body.ok === false) {
              setState({
                loading: false,
                error: (body && (body.error || body.detail)) || '未知错误',
                data: null,
              })
              return
            }
            setState({ loading: false, error: null, data: body })
          })
          .catch((error) => {
            setState({ loading: false, error: '读取失败: ' + error.message, data: null })
          })
      }, [])

      React.useEffect(() => {
        load()
      }, [load])

      const summary = (state.data && state.data.summary) || null
      const groups = (state.data && state.data.groups) || null

      const head = h(
        'div',
        { style: styles.head },
        h('span', { style: styles.title }, '售后台账'),
        h(
          'span',
          { style: styles.sub },
          summary
            ? 'PDD ' + summary.total + ' 单 · 待同步 ' + (summary.A_n + summary.B_n) + ' 单'
            : state.loading
              ? '读取中…'
              : '无数据',
        ),
        summary
          ? h('span', { style: styles.meta }, '退货退款敞口 ' + money(summary.waiting_1698))
          : null,
        h(
          'button',
          {
            type: 'button',
            style: { ...styles.btn, marginLeft: 8 },
            onClick: load,
            disabled: state.loading,
          },
          state.loading ? '刷新中' : '刷新',
        ),
        h(
          'button',
          { type: 'button', style: styles.btn, onClick: () => setOpen((v) => !v) },
          open ? '收起' : '展开',
        ),
      )

      if (state.error) {
        return h('div', { style: styles.card }, head, h('div', { style: styles.err }, state.error))
      }
      if (!summary) {
        return h('div', { style: styles.card }, head)
      }

      const chips = h(
        'div',
        { style: styles.row },
        ['A', 'B', 'C', 'D'].map((key) => {
          const tone = TONES[key]
          return h(
            'span',
            { key, style: styles.chip, title: tone.label },
            h('b', { style: { color: tone.color } }, key + ' ' + tone.label),
            h('span', null, (summary[key + '_n'] || 0) + ' 单'),
            h('span', { style: styles.soft }, money(summary[key + '_amount'])),
          )
        }),
      )

      let detail = null
      if (open && groups) {
        const rows = []
        for (const key of ['A', 'B']) {
          for (const item of groups[key] || []) {
            rows.push(
              h(
                'div',
                { key: key + '-' + item.aftersale_no, style: styles.item },
                h(
                  'span',
                  { style: { ...styles.mono, color: TONES[key].color } },
                  key + ' ' + item.aftersale_no,
                ),
                h('span', { style: { width: 74, textAlign: 'right' } }, money(item.refund)),
                h('span', { style: styles.soft }, item.return_express || item.as_status || ''),
              ),
            )
          }
        }
        if (rows.length === 0) {
          rows.push(h('div', { key: 'empty', style: styles.soft }, '当前没有待同步的退货退款单'))
        }
        detail = h('div', { style: styles.list }, rows)
      }

      return h('div', { style: styles.card }, head, chips, detail)
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('conversation.composer.dock', () =>
          ctx.slots.register(
            { name: 'conversation.composer.dock', id: 'pdd-aftersale-sync', order: 20 },
            Panel,
          ),
        )
      },
    }
  },
})
