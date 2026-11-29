/**
 * Client half: 店铺实时看板（输入框下方常驻条）。
 * 每 60 秒自动刷新一次；数据全部来自 Host 路由 /pdd-cs/board（网页版 mms 为准）。
 */

window.__ModuleLoader__.load({
  id: '@local/pdd-cs',
  factory(require) {
    const React = require('react')
    const h = React.createElement

    const ROUTE = '/pdd-cs/board'
    const REFRESH_MS = 60000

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
      sub: { color: 'var(--dsw-alias-label-secondary)', fontSize: 12 },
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
      soft: { color: 'var(--dsw-alias-label-secondary)' },
      err: { color: 'var(--dsw-alias-state-error-primary)', fontSize: 12 },
    }

    const TONES = {
      在售中: 'var(--dsw-alias-state-success-primary)',
      已下架: 'var(--dsw-alias-state-idle-primary)',
      发布中: 'var(--dsw-alias-brand-primary)',
      已驳回: 'var(--dsw-alias-state-error-primary)',
      草稿箱: 'var(--dsw-alias-state-warn-primary)',
    }

    function Panel() {
      const [state, setState] = React.useState({ loading: true, error: null, data: null })

      const load = React.useCallback(() => {
        setState((prev) => ({ ...prev, loading: true, error: null }))
        fetch(ROUTE, { headers: { accept: 'application/json' } })
          .then((r) => r.json())
          .then((body) => {
            if (!body) {
              setState({ loading: false, error: '无返回', data: null })
              return
            }
            setState({ loading: false, error: null, data: body })
          })
          .catch((e) => setState({ loading: false, error: '读取失败: ' + e.message, data: null }))
      }, [])

      React.useEffect(() => {
        load()
        const timer = setInterval(load, REFRESH_MS)
        return () => clearInterval(timer)
      }, [load])

      const data = state.data || {}
      const counts = (data.status && data.status.counts) || null
      const redline = data.redline || null
      const mapping = data.mapping || null

      const head = h(
        'div',
        { style: styles.head },
        h('span', { style: styles.title }, '店铺看板'),
        h('span', { style: styles.sub }, counts ? '网页版实时' : state.loading ? '读取中…' : '无数据'),
        h('span', { style: styles.meta }, data.at ? '更新于 ' + data.at.slice(11) : ''),
        h('button', { type: 'button', style: { ...styles.btn, marginLeft: 8 }, onClick: load, disabled: state.loading }, state.loading ? '刷新中' : '刷新'),
      )

      if (state.error) {
        return h('div', { style: styles.card }, head, h('div', { style: styles.err }, state.error))
      }

      const chips = []
      if (counts) {
        for (const key of ['在售中', '已下架', '发布中', '已驳回', '草稿箱']) {
          if (!(key in counts)) continue
          chips.push(
            h('span', { key, style: styles.chip },
              h('b', { style: { color: TONES[key] || 'inherit' } }, key),
              h('span', null, counts[key] + ' 件')),
          )
        }
      }
      if (redline && redline.ok) {
        chips.push(
          h('span', { key: 'red', style: styles.chip },
            h('b', { style: { color: 'var(--dsw-alias-brand-primary)' } }, '价格红线'),
            h('span', null, redline.covered + '/' + redline.goods)),
        )
      }
      if (mapping && mapping.ok) {
        chips.push(
          h('span', { key: 'map', style: styles.chip },
            h('b', { style: { color: 'var(--dsw-alias-state-success-primary)' } }, '1688 映射'),
            h('span', null, (mapping.mapped || 0) + '/' + (mapping.total || 0)),
            h('span', { style: styles.soft }, '相似度 ' + (mapping.avg_score ?? '-')),
          ),
        )
      }

      return h('div', { style: styles.card }, head, h('div', { style: styles.row }, chips))
    }

    return {
      inject: ['slots'],
      apply(ctx) {
        ctx.slots.inject('conversation.composer.dock', () =>
          ctx.slots.register(
            { name: 'conversation.composer.dock', id: 'pdd-cs-board', order: 21 },
            Panel,
          ),
        )
      },
    }
  },
})
