/* 店脉 ShopPulse — 多平台店铺看板（纯本地单页应用） */
(function () {
  "use strict";

  const LS_KEY = "shoppulse.v1";

  const PLATFORMS = {
    douyin: { name: "抖店", short: "抖", color: "#1f2430", bg: "#eceef2", cls: "douyin" },
    pdd:    { name: "拼多多", short: "拼", color: "#c92a21", bg: "#fdecea", cls: "pdd" },
    taobao: { name: "淘宝", short: "淘", color: "#d9480f", bg: "#fff0e8", cls: "taobao" },
    shopee: { name: "虾皮", short: "虾", color: "#d33c1c", bg: "#ffefe9", cls: "shopee", todo: true }
  };

  const STATUS = {
    pending: { label: "待上架", color: "#767d8d", dot: "#9aa2b6", badge: "badge-gray" },
    review:  { label: "审核中", color: "#c47b06", dot: "#e5a53a", badge: "badge-amber" },
    active:  { label: "在售",   color: "#0f9d58", dot: "#2fb673", badge: "badge-green" },
    offline: { label: "已下架", color: "#8b93a7", dot: "#b3bac7", badge: "badge-gray" }
  };

  const SHOP_STATUS = ["正常", "限流", "待授权", "装修中", "已关闭"];

  const $ = (s, root) => (root || document).querySelector(s);
  const $$ = (s, root) => Array.from((root || document).querySelectorAll(s));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const uid = (p) => p + "-" + Date.now().toString(36) + Math.random().toString(36).slice(2, 5);
  const num = (v, d) => { const n = parseFloat(v); return isFinite(n) ? n : (d || 0); };
  const int = (v, d) => { const n = parseInt(v, 10); return isFinite(n) ? n : (d || 0); };

  const fmtMoney = (n) => "¥" + Math.round(n).toLocaleString("zh-CN");
  const fmtPrice = (n) => "¥" + Number(n || 0).toLocaleString("zh-CN", { maximumFractionDigits: 2 });
  const fmtCompact = (n) => {
    if (n >= 100000000) return "¥" + (n / 100000000).toFixed(2) + "亿";
    if (n >= 10000) return "¥" + (n / 10000).toFixed(1) + "万";
    return "¥" + Math.round(n).toLocaleString("zh-CN");
  };
  const fmtNum = (n) => Number(n || 0).toLocaleString("zh-CN");
  const pad = (n) => String(n).padStart(2, "0");
  const nowISO = () => new Date().toISOString();

  function daysUntil(dateStr) {
    if (!dateStr) return null;
    const end = new Date(dateStr + "T23:59:59");
    if (isNaN(end)) return null;
    return Math.ceil((end - new Date()) / 86400000);
  }

  function timeAgo(iso) {
    const t = new Date(iso).getTime();
    if (!isFinite(t)) return "";
    const diff = Date.now() - t;
    if (diff < 60000) return "刚刚";
    if (diff < 3600000) return Math.floor(diff / 60000) + " 分钟前";
    if (diff < 86400000) return Math.floor(diff / 3600000) + " 小时前";
    if (diff < 86400000 * 7) return Math.floor(diff / 86400000) + " 天前";
    const d = new Date(iso);
    return `${d.getMonth() + 1}/${d.getDate()}`;
  }

  /* ---------------- state ---------------- */
  let state;
  const authStore = { user: null, required: false, users: [], audit: [], loaded: false };

  function seedState() {
    const s = JSON.parse(JSON.stringify(window.SEED));
    const today = new Date();
    s.trend = s.trend.map((d, i) => {
      const dt = new Date(today);
      dt.setDate(today.getDate() - (s.trend.length - 1 - i));
      return { label: `${dt.getMonth() + 1}/${dt.getDate()}`, value: d.value };
    });
    return Object.assign(s, { ui: { productQuery: "", productPlatform: "all", productSource: "all", shopQuery: "", shopPlatform: "all", boardShop: "all" } });
  }

  function load() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (raw) {
        const data = JSON.parse(raw);
        if (data && Array.isArray(data.shops) && Array.isArray(data.products)) {
          data.ui = { productQuery: "", productPlatform: "all", productSource: "all", shopQuery: "", shopPlatform: "all", boardShop: "all" };
          return data;
        }
      }
    } catch (e) { console.warn("读取本地数据失败，使用演示数据", e); }
    return seedState();
  }

  function save() {
    try {
      localStorage.setItem(LS_KEY, JSON.stringify({
        version: 1, shops: state.shops, products: state.products,
        trend: state.trend, activities: state.activities
      }));
    } catch (e) {
      toast("本地存储写入失败：" + e.message);
    }
  }

  function logActivity(type, text) {
    state.activities.unshift({ type, text, time: nowISO() });
    state.activities = state.activities.slice(0, 60);
  }

  /* ---------------- derived ---------------- */
  const shopById = (id) => state.shops.find((s) => s.id === id);
  const productById = (id) => state.products.find((p) => p.id === id);
  const productsOfShop = (id) => state.products.filter((p) => (p.shopIds || []).includes(id));
  const activeProducts = () => state.products.filter((p) => p.status === "active");

  function totals() {
    const t = state.shops.reduce((a, s) => {
      a.sales += num(s.sales30d); a.orders += num(s.orders30d);
      a.pendingShip += num(s.pendingShip); a.afterSale += num(s.afterSale); return a;
    }, { sales: 0, orders: 0, pendingShip: 0, afterSale: 0 });
    t.shops = state.shops.length;
    t.platforms = new Set(state.shops.map((s) => s.platform)).size;
    t.products = state.products.length;
    t.active = activeProducts().length;
    t.pendingProducts = state.products.filter((p) => p.status === "pending").length;
    t.todo = state.shops.filter((s) => s.status === "待授权").length;
    const rate = activeProducts().reduce((sum, p) => sum + (num(p.price) > 0 ? (num(p.price) - num(p.cost)) / num(p.price) : 0), 0) / (activeProducts().length || 1);
    t.marginRate = rate;
    t.gross = t.sales * rate;
    return t;
  }

  function platformSales() {
    const map = {};
    state.shops.forEach((s) => { map[s.platform] = (map[s.platform] || 0) + num(s.sales30d); });
    return map;
  }

  function buildAlerts() {
    const out = [];
    state.shops.forEach((s) => {
      const d = daysUntil(s.expireAt);
      if (d !== null && d <= 45) {
        out.push({
          level: d <= 20 ? "red" : "amber", icon: "clock",
          title: `${s.name} 的${s.platform === "pdd" ? "店铺保证金" : "类目资质"}需要续期`,
          sub: d < 0 ? `已过期 ${Math.abs(d)} 天，请尽快处理` : `还有 ${d} 天到期（${s.expireAt}）`,
          tag: PLATFORMS[s.platform] ? PLATFORMS[s.platform].name : s.platform
        });
      }
      if (s.status === "限流") {
        out.push({ level: "amber", icon: "trend", title: `${s.name} 目前处于限流状态`, sub: "近 7 天搜索流量下降 18%，建议优化标题与主图", tag: "流量" });
      }
      if (num(s.afterSale) >= 5) {
        out.push({ level: "red", icon: "flag", title: `${s.name} 有 ${s.afterSale} 笔售后待处理`, sub: "售后响应超时会拉低店铺体验分", tag: "售后" });
      }
    });
    state.products.forEach((p) => {
      if (p.status === "active" && num(p.stock) <= 15) {
        out.push({
          level: "amber", icon: "box",
          title: `「${p.title}」库存仅剩 ${p.stock} 件`, sub: "建议补货或调整活动力度，避免断货掉权重", tag: "库存"
        });
      }
      if (p.status === "pending" && !(p.shopIds || []).length) {
        out.push({ level: "blue", icon: "box", title: `「${p.title}」尚未铺货`, sub: "商品资料已就绪，可以发布到店铺", tag: "铺货" });
      }
    });
    const order = { red: 0, amber: 1, blue: 2 };
    return out.sort((a, b) => order[a.level] - order[b.level]).slice(0, 8);
  }

  /* ---------------- icons ---------------- */
  const ICONS = {
    plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
    edit: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M4 20h4l10.5-10.5a2.1 2.1 0 0 0-3-3L5 17v3Z"/><path d="m14.5 5.5 3 3"/></svg>',
    trash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M4 7h16M9 7V5h6v2M6.5 7l1 13h9l1-13"/></svg>',
    close: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="m6 6 12 12M18 6 6 18"/></svg>',
    arrow: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14M13 6l6 6-6 6"/></svg>',
    up: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 14l5-5 5 5"/></svg>',
    down: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M7 10l5 5 5-5"/></svg>',
    shop: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M3 9.5 5 4h14l2 5.5"/><path d="M3 9.5h18v2a2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-3 0v-2Z"/><path d="M4.5 13v7h15v-7"/></svg>',
    box: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M21 8.5 12 4 3 8.5v7L12 20l9-4.5v-7Z"/><path d="m3 8.5 9 4.5 9-4.5M12 13v7"/></svg>',
    money: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"><path d="M12 2v20M17 6.5C17 4.6 14.8 3 12 3S7 4.6 7 6.5 9.2 10 12 10s5 1.6 5 3.5S14.8 17 12 17s-5-1.6-5-3.5"/></svg>',
    bag: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M5 8h14l1 12H4L5 8Z"/><path d="M9 8V6a3 3 0 0 1 6 0v2"/></svg>',
    clock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><path d="M12 7.5V12l3 2"/></svg>',
    flag: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linejoin="round"><path d="M5 21V4h13l-2.5 4.5L18 13H5"/></svg>',
    trend: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 17l6-6 4 4 6-7"/><path d="M15 8h5v5"/></svg>',
    database: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"><ellipse cx="12" cy="6" rx="7.5" ry="3"/><path d="M4.5 6v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3V6"/><path d="M4.5 12v6c0 1.66 3.36 3 7.5 3s7.5-1.34 7.5-3v-6"/></svg>',
    upload: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 16V4M7 9l5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>',
    download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v12M7 11l5 5 5-5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/></svg>',
    file: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><path d="M14 3H6v18h12V7l-4-4Z"/><path d="M14 3v4h4M9 12h6M9 16h6"/></svg>',
    refresh: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M20 11a8 8 0 0 0-14-4.5L4 9"/><path d="M4 4v5h5M4 13a8 8 0 0 0 14 4.5L20 15"/><path d="M20 20v-5h-5"/></svg>',
    check: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>',
    link: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 1 0-5.7-5.7l-1.6 1.6"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 1 0 5.7 5.7l1.6-1.6"/></svg>',
    info: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/></svg>',
    copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"><rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/></svg>'
  };

  function badgePlatform(platform, withName) {
    const p = PLATFORMS[platform] || { name: platform, short: "?", cls: "" };
    return `<span class="badge badge-platform ${p.cls}">${withName === false ? p.short : p.name}</span>`;
  }

  function badgeStatus(status) {
    const s = STATUS[status] || STATUS.pending;
    return `<span class="badge ${s.badge}"><i class="dot"></i>${s.label}</span>`;
  }

  function shopStatusBadge(status) {
    const map = { "正常": "badge-green", "限流": "badge-amber", "待授权": "badge-gray", "装修中": "badge-blue", "已关闭": "badge-red" };
    return `<span class="badge ${map[status] || "badge-gray"}"><i class="dot"></i>${esc(status)}</span>`;
  }

  function shopAvatar(shop) {
    const p = PLATFORMS[shop.platform] || { short: "?" };
    return `<div class="shop-avatar" style="background:${p.color || "#555"}">${p.short}</div>`;
  }

  /* ---------------- router ---------------- */
  const ROUTES = {
    overview: { title: "总览", sub: "多平台店铺经营概况", render: renderOverview },
    reports: { title: "经营报表", sub: "收入 / 成本 / 费用 / 利润，按天、店铺、商品拆解", render: renderReports },
    marketing: { title: "推广", sub: "广告花费、店铺收入与 ROI", render: renderMarketing },
    shops: { title: "店铺", sub: "统一维护所有平台店铺", render: renderShops },
    products: { title: "商品库", sub: "统一商品资料 · 1688 货源与本地商品", render: renderProducts },
    inventory: { title: "库存", sub: "库存数量、出入库流水与低库存预警", render: renderInventory },
    purchases: { title: "采购", sub: "供应商、采购单、在途与入库", render: renderPurchases },
    tickets: { title: "售后工单", sub: "售后处理状态、负责人与备注", render: renderTickets },
    orders: { title: "订单与售后", sub: "拼多多 / 淘宝订单与售后同步 · 抖店后置", render: renderOrders },
    board: { title: "铺货看板", sub: "拖动卡片推进商品在各店铺的发布状态", render: renderBoard },
    data: { title: "数据管理", sub: "导入 / 导出 / 备份，数据只保存在本机浏览器", render: renderData },
    integrations: { title: "集成中心", sub: "把 DSH 的微信通道、拼多多登录与抓单能力接进看板", render: renderIntegrations },
    license: { title: "授权与版本", sub: "试用期、授权码与套餐额度", render: renderLicense },
    team: { title: "团队", sub: "成员、角色与登录保护", render: renderTeam }
  };

  function currentRoute() {
    const h = (location.hash || "").replace(/^#\/?/, "");
    return ROUTES[h] ? h : "overview";
  }

  function navigate(route) {
    if (currentRoute() === route) { render(); return; }
    location.hash = "#/" + route;
  }

  function loadAuth() {
    fetch("/api/auth/me", { headers: localStorage.getItem("shoppulse.token")
      ? { "Authorization": "Bearer " + localStorage.getItem("shoppulse.token") } : {} })
      .then((r) => r.json()).then((body) => {
        if (body && body.ok) {
          authStore.user = body.data.user || null;
          authStore.required = !!body.data.required;
        }
        authStore.loaded = true;
        render();
      }).catch(() => { authStore.loaded = true; });
  }

  async function loginUser(username, password) {
    const data = await api("/api/auth/login", {
      method: "POST", body: JSON.stringify({ username, password })
    });
    localStorage.setItem("shoppulse.token", data.token);
    authStore.user = data.user;
    toast("已登录：" + (data.user.name || data.user.username));
    loadAuth();
  }

  function logoutUser() {
    localStorage.removeItem("shoppulse.token");
    authStore.user = null;
    toast("已退出登录");
    render();
  }

  function renderLoginGate(view) {
    view.innerHTML = `
      <div style="max-width:380px;margin:8vh auto">
        <section class="card" style="padding:26px">
          <h2 style="font-size:20px;margin:0 0 6px">登录店脉</h2>
          <p class="muted" style="font-size:12px;margin-bottom:18px">请使用团队账号登录；登录后可管理成员与登录保护。</p>
          <div class="field"><label>账号</label><input id="loginUser" autocomplete="username" placeholder="admin" /></div>
          <div class="field"><label>密码</label><input id="loginPass" type="password" autocomplete="current-password" placeholder="密码" /></div>
          <button class="btn btn-primary" style="width:100%;margin-top:6px" data-act="do-login">登录</button>
          <p class="file-note" style="margin-top:12px">初始账号 admin / admin123，登录后请到「团队」修改密码。</p>
        </section>
      </div>`;
  }

  function render() {
    const route = currentRoute();
    const r = ROUTES[route];
    const view = $("#view");
    if (authStore.required && !authStore.user && route !== "team") {
      $("#pageTitle").textContent = "登录";
      $("#pageSub").textContent = "看板已开启登录保护";
      view.innerHTML = "";
      renderLoginGate(view);
      return;
    }
    $("#pageTitle").textContent = r.title;
    $("#pageSub").textContent = r.sub;
    $$(".nav-item").forEach((b) => b.classList.toggle("active", b.dataset.route === route));
    view.innerHTML = "";
    r.render(view);
    if ($("#licenseBanner")) loadLicenseBanner();
    renderSidebar();
    window.scrollTo(0, 0);
  }

  function renderSidebar() {
    const counts = state.shops.reduce((a, s) => { a[s.platform] = (a[s.platform] || 0) + 1; return a; }, {});
    $("#platformMini").innerHTML = ["pdd", "douyin", "taobao", "shopee"].map((k) => {
      const p = PLATFORMS[k];
      return `<div class="pmini" title="${p.name}店铺数"><b>${counts[k] || 0}</b><span>${p.name}${p.todo ? " · 待定" : ""}</span></div>`;
    }).join("");
    const alertCount = buildAlerts().length;
    $("#alertBtn").classList.toggle("has-dot", alertCount > 0);
  }

  /* ---------------- overview ---------------- */
  function loadLicenseBanner() {
    fetch("/api/license", { headers: authHeaders() }).then((r) => r.json()).then((body) => {
      const box = $("#licenseBanner");
      if (!box || !body || !body.ok) return;
      const d = body.data;
      const left = Number(d.days_left || 0);
      if (d.active && left > 7) { box.innerHTML = ""; return; }
      const label = d.active
        ? `${d.plan_name || d.plan} 还剩 ${left} 天`
        : "试用/授权已到期，写操作已暂停";
      box.innerHTML = `<div class="banner ${d.active ? "" : "red"}" style="margin-bottom:14px">${ICONS.info}
        <div><b>${esc(label)}</b> 去「授权」页续费或激活，避免影响同步与铺货。
        <button class="link-btn" data-act="nav" data-route="license" style="margin-left:8px">去处理 ${ICONS.arrow}</button></div></div>`;
    }).catch(() => {});
  }

  /* ---------------- tickets ---------------- */
  const ticketStore = { data: null, q: "", status: "", loading: false };

  function loadTickets(force) {
    if (ticketStore.loading) return;
    if (ticketStore.data && !force) return;
    ticketStore.loading = true;
    const qs = "?q=" + encodeURIComponent(ticketStore.q) + "&status=" + encodeURIComponent(ticketStore.status);
    api("/api/tickets" + qs).then((data) => {
      ticketStore.data = data;
    }).catch(() => {}).finally(() => {
      ticketStore.loading = false;
      if (currentRoute() === "tickets") render();
    });
  }

  function renderTickets(view) {
    if (!ticketStore.data && !ticketStore.loading) loadTickets();
    const d = ticketStore.data;
    if (!d) {
      view.innerHTML = `<div class="card empty" style="margin-top:20px"><strong>正在读取售后工单…</strong></div>`;
      return;
    }
    const s = d.summary || {};
    const badge = (st) => `<span class="badge ${st === "待处理" ? "badge-amber" : st === "处理中" ? "badge-blue" : st === "已解决" ? "badge-green" : "badge-gray"}">${esc(st)}</span>`;
    view.innerHTML = `
      <div class="kpi-grid" style="margin-top:12px">
        ${kpi("待处理", s["待处理"] || 0, "单", ICONS.clock, "amber", "")}
        ${kpi("处理中", s["处理中"] || 0, "单", ICONS.refresh, "violet", "")}
        ${kpi("已解决", s["已解决"] || 0, "单", ICONS.check, "green", "")}
        ${kpi("已关闭", s["已关闭"] || 0, "单", ICONS.box, "", "")}
      </div>
      <div class="toolbar" style="margin-top:12px">
        <div class="btn-row">
          ${["", "待处理", "处理中", "已解决", "已关闭"].map((x) => `<button class="btn ${ticketStore.status === x ? "btn-primary" : ""}" data-act="ticket-filter" data-status="${x}">${x || "全部"}</button>`).join("")}
        </div>
        <div class="btn-row">
          <input id="ticketSearch" placeholder="搜索订单/售后单/商品" value="${esc(ticketStore.q)}" style="width:220px" />
          <button class="btn" data-act="ticket-search">查询</button>
          <button class="btn" data-act="ticket-refresh">${ICONS.refresh}</button>
        </div>
      </div>
      <section class="card" style="padding:14px 18px;margin-top:12px">
        <table class="table"><thead><tr><th>售后单</th><th>店铺</th><th>商品</th><th>金额</th><th>售后状态</th><th>工单</th><th>负责人</th><th>更新</th><th></th></tr></thead>
        <tbody>${(d.items || []).map((t) => `<tr>
          <td><b>${esc(t.aftersale_id || t.order_sn || "")}</b><div class="file-note">${esc(t.order_sn || "")}</div></td>
          <td>${esc(t.shop || "")}</td><td>${esc((t.goods || "").slice(0, 26))}</td>
          <td>¥${fmtMoney(t.amount)}</td><td>${esc(t.status_text || "")}</td>
          <td>${badge(t.ticket_status)}</td><td>${esc(t.assignee || "-")}</td>
          <td class="file-note">${esc(t.updated_at || "")}</td>
          <td><button class="mini-btn" data-act="ticket-update" data-key="${esc(t.key)}" data-status="${esc(t.ticket_status)}" data-assignee="${esc(t.assignee || "")}" data-note="${esc(t.note || "")}">处理</button></td>
        </tr>`).join("") || '<tr><td colspan="9" class="muted">没有工单</td></tr>'}</tbody></table>
      </section>
      <p class="file-note" style="margin-top:10px">工单状态独立于平台售后状态，用于客服跟进；可指定负责人和备注。</p>`;
  }

  async function updateTicket(key, status, assignee, note) {
    try {
      await api("/api/tickets", { method: "POST", body: JSON.stringify({ key, status, assignee, note }) });
      toast("工单已更新");
      ticketStore.data = null;
      loadTickets(true);
    } catch (e) {
      toast("更新失败：" + e.message);
    }
  }

  /* ---------------- purchasing ---------------- */
  const purchaseStore = { suppliers: null, purchases: null, tab: "orders", draft: [], loading: false };

  function loadPurchases(force) {
    if (purchaseStore.loading) return;
    if (purchaseStore.suppliers && !force) return;
    purchaseStore.loading = true;
    Promise.all([api("/api/suppliers"), api("/api/purchases")]).then(([sup, po]) => {
      purchaseStore.suppliers = sup || [];
      purchaseStore.purchases = po || [];
    }).catch(() => {}).finally(() => {
      purchaseStore.loading = false;
      if (currentRoute() === "purchases") render();
    });
  }

  function renderPurchases(view) {
    if (!purchaseStore.suppliers && !purchaseStore.loading) loadPurchases();
    const sup = purchaseStore.suppliers || [];
    const po = purchaseStore.purchases || [];
    const draft = purchaseStore.draft || [];
    const tab = purchaseStore.tab;
    const total = draft.reduce((a, x) => a + x.qty * x.cost, 0);
    view.innerHTML = `
      <div class="toolbar" style="margin-top:12px">
        <div class="btn-row">
          <button class="btn ${tab === "orders" ? "btn-primary" : ""}" data-act="purchase-tab" data-tab="orders">采购单</button>
          <button class="btn ${tab === "suppliers" ? "btn-primary" : ""}" data-act="purchase-tab" data-tab="suppliers">供应商</button>
        </div>
        <button class="btn" data-act="purchase-refresh">${ICONS.refresh} 刷新</button>
      </div>
      ${tab === "suppliers" ? `
        <section class="card" style="padding:16px 18px;margin-top:12px">
          <h3 style="font-size:14px;margin:0 0 10px">新增供应商</h3>
          <div class="btn-row" style="flex-wrap:wrap">
            <input id="supName" placeholder="名称（必填）" style="width:180px" />
            <input id="supContact" placeholder="联系人" style="width:120px" />
            <input id="supPhone" placeholder="电话" style="width:130px" />
            <input id="supUrl" placeholder="1688 店铺链接" style="width:240px" />
            <button class="btn btn-primary" data-act="sup-add">${ICONS.plus} 添加</button>
          </div>
        </section>
        <section class="card" style="padding:14px 18px;margin-top:12px">
          <table class="table"><thead><tr><th>名称</th><th>联系人</th><th>电话</th><th>平台</th><th>操作</th></tr></thead>
          <tbody>${sup.map((s) => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(s.contact || "")}</td><td>${esc(s.phone || "")}</td><td>${esc(s.platform || "")}</td>
            <td><button class="mini-btn" data-act="sup-del" data-id="${s.id}">${ICONS.trash}</button></td></tr>`).join("") || '<tr><td colspan="5" class="muted">还没有供应商</td></tr>'}</tbody></table>
        </section>` : `
        <section class="card" style="padding:16px 18px;margin-top:12px">
          <h3 style="font-size:14px;margin:0 0 10px">新建采购单</h3>
          <div class="btn-row" style="flex-wrap:wrap">
            <select id="poSupplier" style="width:180px">
              <option value="">选择供应商</option>
              ${sup.map((s) => `<option value="${s.id}|${esc(s.name)}">${esc(s.name)}</option>`).join("")}
            </select>
            <select id="poProduct" style="width:300px">
              ${(state.products || []).slice(0, 200).map((p) => `<option value="${p.id}|${esc(p.title)}">${esc((p.title || "").slice(0, 36))}</option>`).join("")}
            </select>
            <input id="poQty" type="number" min="1" value="10" style="width:80px" />
            <input id="poCost" type="number" step="0.01" placeholder="成本" style="width:90px" />
            <button class="btn" data-act="po-add-item">${ICONS.plus} 加入</button>
          </div>
          ${draft.length ? `<table class="table" style="margin-top:12px"><thead><tr><th>商品</th><th>数量</th><th>成本</th><th>小计</th><th></th></tr></thead>
            <tbody>${draft.map((x, i) => `<tr><td>${esc((x.title || "").slice(0, 34))}</td><td>${x.qty}</td><td>¥${fmtMoney(x.cost)}</td><td>¥${fmtMoney(x.qty * x.cost)}</td>
              <td><button class="mini-btn" data-act="po-del-item" data-index="${i}">${ICONS.trash}</button></td></tr>`).join("")}</tbody></table>
            <div class="btn-row" style="margin-top:10px"><b>合计 ¥${fmtMoney(total)}</b><button class="btn btn-primary" data-act="po-create">创建采购单</button></div>` : `<div class="file-note" style="margin-top:8px">先选择商品和数量加入采购单</div>`}
        </section>
        <div class="section-head"><h2>采购单</h2><p>共 ${po.length} 单</p></div>
        <section class="card" style="padding:14px 18px">
          <table class="table"><thead><tr><th>单号</th><th>供应商</th><th>商品</th><th>金额</th><th>状态</th><th>操作</th></tr></thead>
          <tbody>${po.slice().reverse().map((x) => {
            const amount = (x.items || []).reduce((a, it) => a + (it.cost || 0) * (it.qty || 0), 0);
            const next = {"待下单": "已下单", "已下单": "在途", "在途": "已入库"}[x.status];
            return `<tr><td><b>${esc(x.no)}</b><div class="file-note">${esc(x.created_at)}</div></td>
              <td>${esc(x.supplier_name || "")}</td><td>${(x.items || []).length} 种 / ${(x.items || []).reduce((a, it) => a + (it.qty || 0), 0)} 件</td>
              <td>¥${fmtMoney(amount)}</td><td><span class="badge ${x.status === "已入库" ? "badge-green" : x.status === "已取消" ? "badge-gray" : "badge-blue"}">${esc(x.status)}</span></td>
              <td class="btn-row">
                ${next ? `<button class="mini-btn" data-act="po-status" data-id="${x.id}" data-status="${next}" data-tracking="${esc(x.tracking || "")}">${next === "已入库" ? "入库" : "转" + next}</button>` : ""}
                <button class="mini-btn" data-act="po-del" data-id="${x.id}">${ICONS.trash}</button>
              </td></tr>`;
          }).join("") || '<tr><td colspan="6" class="muted">还没有采购单</td></tr>'}</tbody></table>
        </section>`}`;
  }

  async function saveSupplier() {
    try {
      await api("/api/suppliers", {
        method: "POST",
        body: JSON.stringify({
          action: "save",
          name: ($("#supName") || {}).value || "",
          contact: ($("#supContact") || {}).value || "",
          phone: ($("#supPhone") || {}).value || "",
          url: ($("#supUrl") || {}).value || ""
        })
      });
      toast("供应商已添加");
      purchaseStore.suppliers = null;
      loadPurchases(true);
    } catch (e) {
      toast("添加失败：" + e.message);
    }
  }

  function addPoItem() {
    const prod = ($("#poProduct") || {}).value || "";
    const [pid, title] = prod.split("|");
    const qty = Number(($("#poQty") || {}).value || 0);
    const cost = Number(($("#poCost") || {}).value || 0);
    if (!pid || !qty || qty <= 0) return toast("选择商品并填写数量");
    purchaseStore.draft.push({ product_id: pid, title: title || "", qty, cost: cost || 0 });
    render();
  }

  async function createPurchase() {
    const sel = ($("#poSupplier") || {}).value || "";
    const [supplier_id, supplier_name] = sel.split("|");
    if (!purchaseStore.draft.length) return toast("先加入商品");
    try {
      await api("/api/purchases", {
        method: "POST",
        body: JSON.stringify({ action: "create", supplier_id, supplier_name, items: purchaseStore.draft })
      });
      purchaseStore.draft = [];
      toast("采购单已创建");
      purchaseStore.purchases = null;
      loadPurchases(true);
    } catch (e) {
      toast("创建失败：" + e.message);
    }
  }

  async function setPurchaseStatus(id, status) {
    if (status === "已入库" && !confirm("确认入库？将自动增加对应商品库存。")) return;
    try {
      await api("/api/purchases", { method: "POST", body: JSON.stringify({ action: "status", id, status }) });
      toast("状态已更新为 " + status);
      purchaseStore.purchases = null;
      loadPurchases(true);
    } catch (e) {
      toast("更新失败：" + e.message);
    }
  }

  /* ---------------- inventory ---------------- */
  const inventoryStore = { data: null, loading: false, q: "", low: false };

  function loadInventory(force) {
    if (inventoryStore.loading) return;
    if (inventoryStore.data && !force) return;
    inventoryStore.loading = true;
    const qs = "?q=" + encodeURIComponent(inventoryStore.q) + (inventoryStore.low ? "&low=1" : "");
    api("/api/inventory" + qs).then((data) => {
      inventoryStore.data = data;
    }).catch(() => {}).finally(() => {
      inventoryStore.loading = false;
      if (currentRoute() === "inventory") render();
    });
  }

  function renderInventory(view) {
    if (!inventoryStore.data && !inventoryStore.loading) loadInventory();
    const d = inventoryStore.data;
    if (!d) {
      view.innerHTML = `<div class="card empty" style="margin-top:20px"><strong>正在读取库存…</strong></div>`;
      return;
    }
    const items = d.items || [];
    view.innerHTML = `
      <div class="toolbar" style="margin-top:12px">
        <div class="btn-row">
          <input id="invSearch" placeholder="搜索商品名称 / ID" value="${esc(inventoryStore.q)}" style="width:240px" />
          <button class="btn" data-act="inv-search">${ICONS.refresh} 查询</button>
          <button class="btn ${inventoryStore.low ? "btn-primary" : ""}" data-act="inv-low">低库存</button>
        </div>
        <button class="btn" data-act="inv-refresh">${ICONS.refresh} 刷新</button>
      </div>
      <section class="card" style="padding:14px 18px;margin-top:12px">
        <table class="table">
          <thead><tr><th>商品</th><th>分类</th><th>库存</th><th>成本 / 售价</th><th>操作</th></tr></thead>
          <tbody>${items.map((p) => `<tr>
            <td><b>${esc((p.title || "").slice(0, 34))}</b><div class="file-note">${esc(p.id)}</div></td>
            <td>${esc(p.category || "")}</td>
            <td><span class="badge ${p.stock <= 20 ? "badge-amber" : "badge-green"}">${fmtNum(p.stock)}</span></td>
            <td>¥${fmtMoney(p.cost)} / ¥${fmtMoney(p.price)}</td>
            <td><div class="inv-actions">
              <button class="mini-btn" data-act="inv-adjust" data-id="${p.id}" data-delta="10" title="入库10">+10</button>
              <button class="mini-btn" data-act="inv-adjust" data-id="${p.id}" data-delta="-1" title="出库1">-1</button>
              <button class="mini-btn" data-act="inv-adjust" data-id="${p.id}" title="自定义">调整</button>
            </div></td>
          </tr>`).join("") || '<tr><td colspan="5" class="muted">没有匹配商品</td></tr>'}</tbody>
        </table>
      </section>
      <div class="section-head"><h2>出入库流水</h2><p>最近 80 条</p></div>
      <section class="card" style="padding:12px 18px">
        <table class="table"><thead><tr><th>时间</th><th>商品</th><th>变动</th><th>结存</th><th>原因</th><th>操作人</th></tr></thead>
        <tbody>${(d.logs || []).map((l) => `<tr><td>${esc(l.at)}</td><td>${esc((l.title || "").slice(0, 26))}</td>
          <td><b>${l.delta > 0 ? "+" : ""}${l.delta}</b></td><td>${l.after}</td><td>${esc(l.reason || "")}</td><td>${esc(l.user || "-")}</td></tr>`).join("") || '<tr><td colspan="6" class="muted">暂无流水</td></tr>'}</tbody></table>
      </section>`;
  }

  async function adjustStock(id, delta, reason) {
    try {
      await api("/api/inventory/adjust", { method: "POST", body: JSON.stringify({ id, delta, reason }) });
      toast("库存已更新");
      inventoryStore.data = null;
      loadInventory(true);
    } catch (e) {
      toast("调整失败：" + e.message);
    }
  }

  /* ---------------- marketing ---------------- */
  const marketingStore = { data: null, days: 30, loading: false };

  function loadMarketing(days, force) {
    days = days || marketingStore.days;
    if (marketingStore.loading) return;
    marketingStore.days = days;
    marketingStore.loading = true;
    api("/api/marketing?days=" + days).then((data) => {
      marketingStore.data = data;
    }).catch(() => {}).finally(() => {
      marketingStore.loading = false;
      if (currentRoute() === "marketing") render();
    });
  }

  function renderMarketing(view) {
    if (!marketingStore.data && !marketingStore.loading) loadMarketing(marketingStore.days);
    const d = marketingStore.data;
    if (!d) {
      view.innerHTML = `<div class="card empty" style="margin-top:20px"><strong>正在汇总推广数据…</strong></div>`;
      return;
    }
    const today = new Date().toISOString().slice(0, 10);
    const s = d.summary;
    const shopNames = Array.from(new Set((state.shops || []).map((x) => x.name)));
    view.innerHTML = `
      <div class="toolbar" style="margin-top:12px">
        <div class="btn-row">
          ${[7, 30, 90].map((n) => `<button class="btn ${d.days === n ? "btn-primary" : ""}" data-act="mkt-days" data-days="${n}">近 ${n} 天</button>`).join("")}
        </div>
        <button class="btn" data-act="mkt-refresh">${ICONS.refresh} 刷新</button>
      </div>
      <section class="kpi-grid" style="margin-top:12px">
        ${kpi("广告花费", fmtMoney(s.spend), "", ICONS.money, "amber", "")}
        ${kpi("店铺收入", fmtMoney(s.revenue), "", ICONS.trend, "green", "")}
        ${kpi("ROI", s.roi == null ? "—" : s.roi, "", ICONS.flag, "violet", "收入 / 花费")}
        ${kpi("ACOS", s.acos == null ? "—" : s.acos + "%", "", ICONS.clock, "", "花费 / 收入")}
      </section>
      <section class="card" style="padding:16px 18px;margin-top:12px">
        <h3 style="font-size:14px;margin:0 0 10px">登记广告花费</h3>
        <div class="btn-row" style="flex-wrap:wrap">
          <input id="adDate" type="date" value="${today}" style="width:140px" />
          <select id="adShop" style="width:160px">${shopNames.map((n) => `<option>${esc(n)}</option>`).join("") || "<option>未分配店铺</option>"}</select>
          <select id="adChannel" style="width:140px">${["拼多多推广", "全站推广", "多多搜索", "场景推广", "直播推广", "其他"].map((n) => `<option>${n}</option>`).join("")}</select>
          <input id="adAmount" type="number" step="0.01" placeholder="花费" style="width:100px" />
          <input id="adNote" placeholder="备注" style="width:180px" />
          <button class="btn btn-primary" data-act="mkt-add">${ICONS.plus} 保存</button>
        </div>
      </section>
      <div class="grid-2" style="margin-top:14px">
        <section class="card" style="padding:14px 18px">
          <h3 style="font-size:14px;margin:0 0 10px">按店铺</h3>
          <table class="table"><thead><tr><th>店铺</th><th>花费</th><th>收入</th><th>ROI</th></tr></thead>
          <tbody>${d.shops.map((x) => `<tr><td>${esc(x.shop)}</td><td>${fmtMoney(x.spend)}</td><td>${fmtMoney(x.revenue)}</td>
            <td>${x.roi == null ? "—" : x.roi}</td></tr>`).join("") || '<tr><td colspan="4" class="muted">暂无数据</td></tr>'}</tbody></table>
        </section>
        <section class="card" style="padding:14px 18px">
          <h3 style="font-size:14px;margin:0 0 10px">按渠道</h3>
          <table class="table"><thead><tr><th>渠道</th><th>花费</th></tr></thead>
          <tbody>${d.channels.map((x) => `<tr><td>${esc(x.channel)}</td><td>${fmtMoney(x.spend)}</td></tr>`).join("") || '<tr><td colspan="2" class="muted">暂无数据</td></tr>'}</tbody></table>
        </section>
      </div>
      <div class="section-head"><h2>花费明细</h2><p>近 ${d.days} 天</p></div>
      <section class="card" style="padding:14px 18px">
        <table class="table"><thead><tr><th>日期</th><th>店铺</th><th>渠道</th><th>花费</th><th>备注</th><th></th></tr></thead>
        <tbody>${(d.spends || []).map((x) => `<tr><td>${esc(x.date)}</td><td>${esc(x.shop)}</td><td>${esc(x.channel)}</td>
          <td>${fmtMoney(x.amount)}</td><td>${esc(x.note || "")}</td>
          <td><button class="mini-btn" data-act="mkt-del" data-id="${x.id}">${ICONS.trash}</button></td></tr>`).join("") || '<tr><td colspan="6" class="muted">还没有登记花费</td></tr>'}</tbody></table>
      </section>`;
  }

  async function addAdSpend() {
    try {
      await api("/api/marketing", {
        method: "POST",
        body: JSON.stringify({
          date: ($("#adDate") || {}).value || "",
          shop: ($("#adShop") || {}).value || "",
          channel: ($("#adChannel") || {}).value || "",
          amount: Number(($("#adAmount") || {}).value || 0),
          note: ($("#adNote") || {}).value || ""
        })
      });
      toast("花费已登记");
      marketingStore.data = null;
      loadMarketing(marketingStore.days, true);
    } catch (e) {
      toast("保存失败：" + e.message);
    }
  }

  /* ---------------- reports ---------------- */
  const reportStore = { data: null, days: 30, loading: false, error: "" };

  function loadReport(days, force) {
    days = days || reportStore.days;
    if (reportStore.loading) return;
    reportStore.days = days;
    reportStore.loading = true;
    api("/api/reports/profit?days=" + days).then((data) => {
      reportStore.data = data;
      reportStore.error = "";
    }).catch((e) => {
      reportStore.error = e.message;
    }).finally(() => {
      reportStore.loading = false;
      if (currentRoute() === "reports") render();
    });
  }

  function renderReports(view) {
    if (!reportStore.data && !reportStore.loading) loadReport(reportStore.days);
    const d = reportStore.data;
    if (!d) {
      view.innerHTML = reportStore.error
        ? `<div class="banner red">${ICONS.info}<div>${esc(reportStore.error)}</div></div>`
        : `<div class="card empty" style="margin-top:20px"><strong>正在计算经营报表…</strong></div>`;
      return;
    }
    const s = d.summary;
    const maxProfit = Math.max.apply(null, d.series.map((x) => Math.abs(x.profit)).concat([1]));
    view.innerHTML = `
      <div class="toolbar" style="margin-top:12px">
        <div class="btn-row">
          ${[7, 30, 90].map((n) => `<button class="btn ${d.days === n ? "btn-primary" : ""}" data-act="report-days" data-days="${n}">近 ${n} 天</button>`).join("")}
        </div>
        <div class="btn-row">
          <button class="btn" data-act="report-refresh">${ICONS.refresh} 刷新</button>
          <button class="btn" data-act="report-export">${ICONS.download} 导出 CSV</button>
        </div>
      </div>
      <section class="kpi-grid" style="margin-top:12px">
        ${kpi("订单收入", fmtMoney(s.revenue), "", ICONS.money, "green", `${fmtNum(s.orders)} 单 · 净收入 ${fmtMoney(s.net)}`)}
        ${kpi("退款", fmtMoney(s.refund), "", ICONS.refresh, "amber", `退款率 ${s.revenue ? ((s.refund / s.revenue) * 100).toFixed(1) : 0}%`)}
        ${kpi("商品成本", fmtMoney(s.cost), "", ICONS.box, "violet", `运费 ${fmtMoney(s.freight)} · 平台费 ${fmtMoney(s.fee)}`)}
        ${kpi("预估利润", fmtMoney(s.profit), "", ICONS.trend, "", `利润率 ${s.margin}%`)}
      </section>
      <div class="section-head"><h2>每日利润</h2><p>近 ${d.days} 天，按订单创建日期</p></div>
      <section class="card chart-card" style="padding:16px 18px">
        <div class="bars" style="height:180px">
          ${d.series.map((x) => `<div class="bar-col" title="${x.date} · 利润 ${fmtMoney(x.profit)} · 收入 ${fmtMoney(x.revenue)}">
            <div class="bar ${x.profit < 0 ? "neg" : ""}" style="height:${Math.max(4, Math.round(Math.abs(x.profit) / maxProfit * 100))}%"></div>
            <span>${x.date.slice(5)}</span></div>`).join("")}
        </div>
      </section>
      <div class="grid-2" style="margin-top:14px">
        <section class="card" style="padding:14px 18px">
          <h3 style="font-size:14px;margin:0 0 10px">按店铺</h3>
          <table class="table"><thead><tr><th>店铺</th><th>订单</th><th>收入</th><th>退款</th><th>利润</th></tr></thead>
          <tbody>${d.shops.map((x) => `<tr><td>${esc(x.shop)}</td><td>${x.orders}</td><td>${fmtMoney(x.revenue)}</td><td>${fmtMoney(x.refund)}</td><td><b>${fmtMoney(x.profit)}</b></td></tr>`).join("") || '<tr><td colspan="5" class="muted">暂无数据</td></tr>'}</tbody></table>
        </section>
        <section class="card" style="padding:14px 18px">
          <h3 style="font-size:14px;margin:0 0 10px">库存预警（≤20）</h3>
          <table class="table"><thead><tr><th>商品</th><th>库存</th></tr></thead>
          <tbody>${d.stock_alerts.map((x) => `<tr><td>${esc((x.title || "").slice(0, 26))}</td><td><span class="badge badge-amber">${fmtNum(x.stock)}</span></td></tr>`).join("") || '<tr><td colspan="2" class="muted">库存充足</td></tr>'}</tbody></table>
        </section>
      </div>
      <div class="section-head"><h2>商品 Top 15</h2><p>按收入排序</p></div>
      <section class="card" style="padding:14px 18px">
        <table class="table"><thead><tr><th>商品</th><th>件数</th><th>收入</th><th>成本</th><th>利润</th></tr></thead>
        <tbody>${d.products.map((x) => `<tr><td>${esc((x.title || "").slice(0, 36))}</td><td>${x.qty}</td><td>${fmtMoney(x.revenue)}</td><td>${fmtMoney(x.cost)}</td><td><b>${fmtMoney(x.profit)}</b></td></tr>`).join("") || '<tr><td colspan="5" class="muted">暂无数据</td></tr>'}</tbody></table>
      </section>
      <p class="file-note" style="margin-top:10px">成本优先按商品库标题匹配；未匹配按收入 38% 估算；运费按每单 ¥3.5、平台费 0.6% 估算，仅用于经营参考。</p>`;
  }

  function exportReportCsv() {
    const d = reportStore.data;
    if (!d) return toast("报表还没加载");
    const rows = [["日期", "订单数", "收入", "净收入", "利润"]]
      .concat(d.series.map((x) => [x.date, x.orders, x.revenue, x.net, x.profit]));
    rows.push([]);
    rows.push(["店铺", "订单", "收入", "退款", "成本", "利润"]);
    d.shops.forEach((s) => rows.push([s.shop, s.orders, s.revenue, s.refund, s.cost, s.profit]));
    const csv = rows.map((r) => r.map((v) => `"${String(v == null ? "" : v).replace(/"/g, '""')}"`).join(",")).join("\n");
    const blob = new Blob(["\uFEFF" + csv], { type: "text/csv;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = `经营报表_${d.days}天_${d.since}.csv`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }

  function renderOverview(view) {
    const t = totals();
    const alerts = buildAlerts();
    const salesPct = t.sales > 0 ? Math.round((t.gross / t.sales) * 100) : 0;
    const trendTotal = state.trend.reduce((a, d) => a + num(d.value), 0);
    const maxTrend = Math.max.apply(null, state.trend.map((d) => num(d.value)).concat([1]));

    view.innerHTML = `
      <div id="licenseBanner"></div>
      <section class="kpi-grid">
        ${kpi("店铺总数", t.shops, "个", ICONS.shop, "", `${t.platforms} 个平台 · ${t.todo} 个待授权`)}
        ${kpi("在售商品", t.active, "个", ICONS.box, "violet", `共 ${t.products} 个商品 · ${t.pendingProducts} 个待上架`)}
        ${kpi("30 天销售额", fmtCompact(t.sales), "", ICONS.money, "green", `近 7 天 ${fmtCompact(trendTotal)} · ${fmtNum(t.orders)} 单`)}
        ${kpi("预估毛利", fmtCompact(t.gross), "", ICONS.trend, "amber", `按商品库平均毛利率 ${salesPct}% 估算`)}
      </section>

      <div class="grid-2" style="margin-top:14px">
        <section class="card chart-card">
          <div class="chart-head">
            <div>
              <div class="chart-title">近 7 天销售趋势</div>
              <div class="chart-sub">全部店铺合计 · 单位：元</div>
            </div>
            <div class="chart-total">${fmtCompact(trendTotal)}<span>7 天累计</span></div>
          </div>
          <div class="bars">
            ${state.trend.map((d) => {
              const v = num(d.value);
              const h = Math.max(6, Math.round((v / maxTrend) * 100));
              const peak = v === maxTrend;
              return `<div class="bar-col" title="${esc(d.label)} · ${fmtMoney(v)}">
                <div class="bar ${peak ? "peak" : ""}" style="height:${h}%"><span class="bar-val">${fmtMoney(v)}</span></div>
                <span class="bar-label">${esc(d.label)}</span>
              </div>`;
            }).join("")}
          </div>
        </section>

        <section class="card chart-card">
          <div class="chart-head">
            <div>
              <div class="chart-title">平台销售占比</div>
              <div class="chart-sub">30 天销售额分布</div>
            </div>
          </div>
          ${donut(t)}
        </section>
      </div>

      <div class="grid-2" style="margin-top:14px">
        <section class="card" style="padding:18px 20px">
          <div class="chart-head" style="margin-bottom:10px">
            <div><div class="chart-title">店铺表现</div><div class="chart-sub">按 30 天销售额排序</div></div>
            <button class="link-btn" data-act="nav" data-route="shops">全部店铺 ${ICONS.arrow}</button>
          </div>
          <div class="list-card" style="padding:0">
            ${state.shops.slice().sort((a, b) => num(b.sales30d) - num(a.sales30d)).slice(0, 5).map((s) => {
              const pct = Math.min(100, Math.round((num(s.sales30d) / (num(s.target30d) || 1)) * 100));
              return `<div class="health-row" data-act="nav" data-route="products" data-shop="${s.id}" style="cursor:pointer">
                ${shopAvatar(s)}
                <div class="health-main">
                  <div class="health-name"><span class="name">${esc(s.name)}</span>${shopStatusBadge(s.status)}</div>
                  <div class="health-meta">${esc(PLATFORMS[s.platform].name)} · 目标完成 ${pct}%</div>
                  <div class="progress ${pct >= 80 ? "green" : pct >= 55 ? "" : "amber"}" style="margin-top:6px"><i style="width:${pct}%"></i></div>
                </div>
                <div class="health-val">${fmtCompact(s.sales30d)}<span>${fmtNum(s.orders30d)} 单</span></div>
              </div>`;
            }).join("")}
          </div>
        </section>

        <section class="card" style="padding:18px 20px">
          <div class="chart-head" style="margin-bottom:10px">
            <div><div class="chart-title">待处理提醒</div><div class="chart-sub">${alerts.length} 项需要关注</div></div>
            <button class="link-btn" data-act="all-alerts">查看全部 ${ICONS.arrow}</button>
          </div>
          <div class="list-card" style="padding:0">
            ${alerts.slice(0, 4).map(alertRow).join("") || `<div class="empty"><strong>暂无待处理事项</strong>店铺和商品状态都很健康</div>`}
          </div>
        </section>
      </div>

      <div class="grid-2" style="margin-top:14px">
        <section class="card" style="padding:18px 20px">
          <div class="chart-head" style="margin-bottom:8px">
            <div><div class="chart-title">最近动态</div><div class="chart-sub">商品与店铺的关键变更</div></div>
          </div>
          <div class="timeline">
            ${state.activities.slice(0, 5).map((a) => `
              <div class="tl-row">
                <span class="tl-dot ${a.type}"></span>
                <div class="tl-body"><p>${esc(a.text)}</p><span>${timeAgo(a.time)}</span></div>
              </div>`).join("") || '<div class="empty">还没有动态</div>'}
          </div>
        </section>

        <section class="card" style="padding:18px 20px">
          <div class="chart-head" style="margin-bottom:14px">
            <div><div class="chart-title">快捷操作</div><div class="chart-sub">常用入口，一步直达</div></div>
          </div>
          <div class="quick-grid">
            <button class="quick" data-act="add-shop">${ICONS.plus}<b>新增店铺</b><span>接入抖店 / 拼多多 / 淘宝</span></button>
            <button class="quick" data-act="add-product">${ICONS.plus}<b>新增商品</b><span>1688 货源或本地资料</span></button>
            <button class="quick" data-act="nav" data-route="board">${ICONS.box}<b>铺货看板</b><span>${t.pendingProducts} 个商品待上架</span></button>
            <button class="quick" data-act="nav" data-route="data">${ICONS.database}<b>导入数据</b><span>CSV / JSON 批量维护</span></button>
          </div>
          <div class="tips" style="margin-top:14px">
            <h4>当前待办</h4>
            <ol>
              <li>${t.pendingShip} 笔订单待发货 · ${t.afterSale} 笔售后待处理</li>
              <li>${t.pendingProducts} 个商品等待铺货，可在看板中拖动推进</li>
              <li>虾皮店铺资料准备中，平台策略待定</li>
            </ol>
          </div>
        </section>
      </div>
    `;
  }

  function kpi(label, value, unit, icon, tone, foot) {
    return `<div class="card kpi">
      <div class="kpi-top"><span class="kpi-label">${label}</span><span class="kpi-ico ${tone}">${icon}</span></div>
      <div class="kpi-val">${value}${unit ? `<small>${unit}</small>` : ""}</div>
      <div class="kpi-foot">${foot}</div>
    </div>`;
  }

  function donut(t) {
    const map = platformSales();
    const keys = Object.keys(PLATFORMS).filter((k) => map[k] > 0);
    const total = keys.reduce((a, k) => a + map[k], 0) || 1;
    let acc = 0;
    const stops = keys.map((k) => {
      const from = (acc / total) * 100; acc += map[k];
      const to = (acc / total) * 100;
      return `${PLATFORMS[k].color} ${from.toFixed(2)}% ${to.toFixed(2)}%`;
    }).join(", ");
    return `<div class="donut-wrap">
      <div class="donut" style="background:conic-gradient(${stops || "#e7e9ee 0 100%"})">
        <div class="donut-center"><div><b>${fmtCompact(t.sales).replace("¥", "")}</b><span>30 天销售额</span></div></div>
      </div>
      <div class="legend">
        ${keys.map((k) => `<div class="legend-row"><i style="background:${PLATFORMS[k].color}"></i><span>${PLATFORMS[k].name}</span><b>${Math.round((map[k] / total) * 100)}%</b></div>`).join("")}
        <div class="legend-row"><i style="background:#e7e9ee"></i><span>待授权</span><b>${state.shops.filter((s) => s.status === "待授权").length} 店</b></div>
      </div>
    </div>`;
  }

  function alertRow(a) {
    const ic = a.icon === "clock" ? ICONS.clock : a.icon === "flag" ? ICONS.flag : a.icon === "trend" ? ICONS.trend : ICONS.box;
    return `<div class="alert-row">
      <div class="alert-ico ${a.level === "red" ? "red" : a.level === "blue" ? "blue" : ""}">${ic}</div>
      <div class="alert-body">
        <div class="alert-title">${esc(a.title)}</div>
        <div class="alert-sub">${esc(a.sub)}</div>
        <div class="alert-tag">${esc(a.tag)}</div>
      </div>
    </div>`;
  }

  /* ---------------- orders / sync ---------------- */
  const syncStore = {
    loaded: false, loading: false, offline: false, error: "",
    status: null, orders: [], aftersales: [], summary: null, busy: null,
    ui: { tab: "orders", platform: "all", status: "all", q: "" }
  };

  const ORDER_STATUS_META = {
    pending_ship: { label: "待发货", cls: "badge-amber" },
    shipped: { label: "已发货", cls: "badge-blue" },
    done: { label: "已完成", cls: "badge-green" },
    closed: { label: "已关闭", cls: "badge-gray" },
    pending_pay: { label: "待支付", cls: "badge-gray" },
    unknown: { label: "未知", cls: "badge-gray" }
  };
  const AFTER_STATUS_META = {
    pending: { label: "待处理", cls: "badge-amber" },
    processing: { label: "处理中", cls: "badge-blue" },
    done: { label: "已完成", cls: "badge-green" },
    closed: { label: "已关闭", cls: "badge-gray" },
    unknown: { label: "未知", cls: "badge-gray" }
  };

  function authHeaders() {
    const token = localStorage.getItem("shoppulse.token");
    return token ? { "Authorization": "Bearer " + token } : {};
  }

  async function api(path, options) {
    let res;
    const token = localStorage.getItem("shoppulse.token");
    const headers = Object.assign(
      { "Content-Type": "application/json" },
      token ? { "Authorization": "Bearer " + token } : {},
      (options && options.headers) || {}
    );
    try {
      res = await fetch(path, Object.assign({}, options || {}, { headers }));
    } catch (e) {
      throw new Error("无法连接本地同步服务");
    }
    let body;
    try { body = await res.json(); } catch (e) { throw new Error("本地服务返回异常（HTTP " + res.status + "）"); }
    if (!res.ok || body.ok === false) throw new Error(body.error || ("HTTP " + res.status));
    return body.data;
  }

  function refreshSync(force) {
    if (syncStore.loading) return;
    if (syncStore.loaded && !force) return;
    syncStore.loading = true;
    Promise.all([
      api("/api/status"),
      api("/api/orders?limit=800"),
      api("/api/aftersales?limit=800")
    ]).then(([st, orders, aftersales]) => {
      syncStore.status = st.state;
      syncStore.summary = st.summary;
      syncStore.orders = orders || [];
      syncStore.aftersales = aftersales || [];
      syncStore.offline = false;
      syncStore.error = "";
    }).catch((err) => {
      syncStore.offline = true;
      syncStore.error = err.message || "无法连接本地同步服务";
    }).finally(() => {
      syncStore.loading = false;
      syncStore.loaded = true;
      if (currentRoute() === "orders") render();
    });
  }

  function renderOrders(view) {
    if (!syncStore.loaded && !syncStore.loading) refreshSync();
    if (syncStore.offline) { view.innerHTML = syncOfflineHTML(); return; }
    if (!syncStore.status) {
      view.innerHTML = `<div class="card empty" style="margin-top:20px"><strong>正在读取同步数据…</strong>首次启动本地服务时会在 data/ 目录生成演示账号与订单</div>`;
      return;
    }

    const st = syncStore.status;
    const sm = syncStore.summary || {};
    const accounts = st.accounts || [];
    const anyMock = accounts.some((a) => a.mock);
    const busy = syncStore.busy;
    const tab = syncStore.ui.tab;
    const rows = filteredSyncRows();
    const auto = st.auto_sync_minutes || 0;
    const option = (v, label) => `<option value="${v}" ${auto === v ? "selected" : ""}>${label}</option>`;

    view.innerHTML = `
      ${anyMock && !syncStore.offline ? `<div class="banner">${ICONS.info}
        <div><b>当前包含模拟账号</b>模拟数据用于预览同步效果，不会连接平台。接入真实店铺后，可删除模拟账号，或在账号卡片上点编辑改为真实凭证。</div>
      </div>` : ""}
      ${syncStore.error ? `<div class="banner red">${ICONS.info}<div><b>同步服务返回错误</b>${esc(syncStore.error)}</div></div>` : ""}

      <div class="sync-bar">
        <button class="btn btn-primary" data-act="sync-all" ${busy ? "disabled" : ""}>${busy === "all" ? `<span class="spin">${ICONS.refresh}</span>` : ICONS.refresh} 同步全部</button>
        <select class="select" id="autoSync" title="自动同步间隔">
          ${option(0, "自动同步：关闭")}
          ${option(10, "自动同步：每 10 分钟")}
          ${option(30, "自动同步：每 30 分钟")}
          ${option(60, "自动同步：每 1 小时")}
          ${option(360, "自动同步：每 6 小时")}
        </select>
        <span class="muted">${st.last_sync ? "上次同步 " + esc(st.last_sync) : "尚未同步"}</span>
        <div class="spacer"></div>
        <button class="btn" data-act="open-import">${ICONS.upload} 导入 Excel / CSV</button>
        <button class="btn" data-act="add-account">${ICONS.plus} 接入账号</button>
      </div>

      <section class="account-grid">
        ${accounts.map(accountCard).join("")}
        <button class="card account-card" data-act="add-account" style="display:grid;place-items:center;min-height:168px;border-style:dashed;background:transparent;color:var(--muted)">
          <div style="text-align:center">
            <div style="width:36px;height:36px;border-radius:11px;background:var(--accent-soft);color:var(--accent);display:grid;place-items:center;margin:0 auto 9px">${ICONS.plus}</div>
            <div style="font-size:12.5px;font-weight:600;color:var(--ink-2)">接入新账号</div>
            <div style="font-size:11px;margin-top:4px">拼多多 / 淘宝优先</div>
          </div>
        </button>
      </section>

      <section class="kpi-grid" style="margin-top:14px">
        ${kpi("今日订单", fmtNum(sm.today_orders || 0), "笔", ICONS.bag, "", "按订单创建时间统计")}
        ${kpi("今日销售额", fmtCompact(sm.today_amount || 0), "", ICONS.money, "green", `累计同步 ${fmtNum(sm.orders || 0)} 笔订单`)}
        ${kpi("待发货", fmtNum(sm.pending_ship || 0), "笔", ICONS.box, "amber", "状态 = 待发货，建议当日处理")}
        ${kpi("售后待处理", fmtNum(sm.aftersale_pending || 0), "笔", ICONS.flag, "violet", `售后单共 ${fmtNum(sm.aftersales || 0)} 笔`)}
      </section>

      <div class="toolbar" style="margin-bottom:10px">
        <div class="seg">
          <button class="seg-btn ${tab === "orders" ? "active" : ""}" data-act="sync-tab" data-tab="orders">订单<span class="n">${syncStore.orders.length}</span></button>
          <button class="seg-btn ${tab === "aftersales" ? "active" : ""}" data-act="sync-tab" data-tab="aftersales">售后<span class="n">${syncStore.aftersales.length}</span></button>
        </div>
        <div class="search" style="width:230px">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <input id="syncSearch" type="search" placeholder="搜索订单号 / 商品 / 买家…" value="${esc(syncStore.ui.q)}" />
        </div>
        <select class="select" id="syncPlatform">
          <option value="all">全部平台</option>
          <option value="pdd" ${syncStore.ui.platform === "pdd" ? "selected" : ""}>拼多多</option>
          <option value="taobao" ${syncStore.ui.platform === "taobao" ? "selected" : ""}>淘宝</option>
          <option value="douyin" ${syncStore.ui.platform === "douyin" ? "selected" : ""}>抖店</option>
        </select>
        <select class="select" id="syncStatus">
          <option value="all">全部状态</option>
          ${Object.keys(tab === "orders" ? ORDER_STATUS_META : AFTER_STATUS_META).map((k) => {
            const m = (tab === "orders" ? ORDER_STATUS_META : AFTER_STATUS_META)[k];
            return `<option value="${k}" ${syncStore.ui.status === k ? "selected" : ""}>${m.label}</option>`;
          }).join("")}
        </select>
        <span class="muted" style="font-size:11.5px">${rows.length} 条</span>
        <div class="spacer"></div>
        <button class="link-btn" data-act="sync-refresh">${ICONS.refresh} 刷新</button>
        <button class="link-btn" data-act="sync-clear" style="color:var(--muted)">清空同步数据</button>
      </div>

      <section class="card table-card">
        <div class="table-wrap">
          ${tab === "orders" ? ordersTable(rows) : aftersalesTable(rows)}
        </div>
      </section>
      <p class="muted" style="font-size:11px;margin-top:10px;line-height:1.7">
        凭证保存在本机 <code>data/accounts.json</code>（明文，仅本机可读）。接口由本地 Python 服务直连平台，不经过第三方。
        拼多多 / 淘宝按账号配置天数拉取订单与售后（拼多多售后按 30 分钟窗口增量回看 3 小时）；抖店优先级后置，字段与适配已预留。
      </p>
    `;

    const search = $("#syncSearch");
    if (search) {
      search.addEventListener("input", (e) => {
        syncStore.ui.q = e.target.value;
        const pos = e.target.selectionStart;
        renderOrders($("#view"));
        const el = $("#syncSearch"); if (el) { el.focus(); el.setSelectionRange(pos, pos); }
      });
    }
    const pf = $("#syncPlatform");
    if (pf) pf.addEventListener("change", (e) => { syncStore.ui.platform = e.target.value; renderOrders($("#view")); });
    const sf = $("#syncStatus");
    if (sf) sf.addEventListener("change", (e) => { syncStore.ui.status = e.target.value; renderOrders($("#view")); });
    const autoSel = $("#autoSync");
    if (autoSel) {
      autoSel.addEventListener("change", async (e) => {
        const val = int(e.target.value);
        try {
          await api("/api/settings", { method: "POST", body: JSON.stringify({ auto_sync_minutes: val }) });
          if (syncStore.status) syncStore.status.auto_sync_minutes = val;
          toast(val ? `已开启自动同步：每 ${val} 分钟` : "已关闭自动同步");
        } catch (err) {
          toast("设置失败：" + err.message);
          renderOrders($("#view"));
        }
      });
    }
  }

  function syncOfflineHTML() {
    return `<div class="card offline-hero">
      <div class="big-ico">${ICONS.database}</div>
      <h2>同步服务未启动</h2>
      <p>订单与售后同步由本地 Python 服务提供。请双击 <b>启动看板.bat</b>，等待浏览器打开 <code>http://127.0.0.1:8787/</code> 后再进入本页。<br/>当前页面如果是直接双击 index.html 打开的，同步功能不可用（其余功能正常）。</p>
      <div class="btn-row">
        <button class="btn btn-primary" data-act="sync-reload">重新检测</button>
        <button class="btn" data-act="nav" data-route="data">数据管理</button>
      </div>
      <p class="muted" style="margin-top:16px;font-size:11px">${esc(syncStore.error || "")}</p>
    </div>`;
  }

  function accountStatusMeta(acc) {
    if (acc.import_only) return { cls: "badge-blue", text: "Excel 导入" };
    if (acc.mock) return { cls: "badge-violet", text: "模拟数据" };
    if (!acc.has_secret || !acc.has_token) return { cls: "badge-gray", text: "待配置" };
    if (acc.last_result === "error") return { cls: "badge-red", text: "同步失败" };
    if (acc.last_warning) return { cls: "badge-amber", text: "部分同步" };
    if (acc.last_sync) return { cls: "badge-green", text: "已连接" };
    return { cls: "badge-blue", text: "待同步" };
  }

  function accountCard(acc) {
    const p = PLATFORMS[acc.platform] || { name: acc.platform, short: "?", color: "#555" };
    const meta = accountStatusMeta(acc);
    const shop = state.shops.find((s) => s.id === acc.local_shop_id);
    const busy = syncStore.busy;
    const counts = acc.counts || { orders: 0, aftersales: 0 };
    return `<article class="card account-card">
      <div class="acct-top">
        <div class="shop-avatar" style="background:${p.color}">${p.short}</div>
        <div class="acct-info">
          <div class="acct-name" title="${esc(acc.name)}">${esc(acc.name)}</div>
          <div class="acct-tags">
            <span class="badge badge-platform ${p.cls}">${p.name}</span>
            <span class="badge ${meta.cls}"><i class="dot"></i>${meta.text}</span>
          </div>
        </div>
        <div class="acct-actions">
          ${acc.import_only ? "" : `<button class="mini-btn" title="编辑账号" data-act="edit-account" data-id="${acc.id}">${ICONS.edit}</button>`}
          <button class="mini-btn" title="删除账号" data-act="del-account" data-id="${acc.id}">${ICONS.trash}</button>
        </div>
      </div>
      <div class="acct-meta">关联店铺 · <b>${shop ? esc(shop.name) : "未关联"}</b></div>
      <div class="acct-counts">
        <div><b>${fmtNum(counts.orders)}</b><span>订单</span></div>
        <div><b>${fmtNum(counts.aftersales)}</b><span>售后</span></div>
        <div><b>${acc.import_only ? "Excel" : acc.mock ? "模拟" : (acc.days || 7) + " 天"}</b><span>${acc.import_only ? "数据来源" : "同步窗口"}</span></div>
      </div>
      <div class="acct-foot">
        <span class="${acc.last_error || acc.last_warning ? "err" : ""}" title="${esc(acc.last_error || acc.last_warning || "")}">${acc.last_error ? "⚠ " + esc(acc.last_error) : acc.last_warning ? "⚠ " + esc(acc.last_warning) : (acc.last_sync ? "上次 " + esc(acc.last_sync.slice(5, 16)) : "尚未同步")}</span>
        <button class="sync-mini" data-act="${acc.import_only ? "open-import" : "sync-account"}" data-id="${acc.id}" ${busy ? "disabled" : ""}>
          ${busy === acc.id ? `<span class="spin">${ICONS.refresh}</span>` : acc.import_only ? ICONS.upload : ICONS.refresh} ${acc.import_only ? "导入" : "同步"}
        </button>
      </div>
    </article>`;
  }

  function filteredSyncRows() {
    const ui = syncStore.ui;
    const source = ui.tab === "orders" ? syncStore.orders : syncStore.aftersales;
    const q = ui.q.trim().toLowerCase();
    return source.filter((r) => {
      if (ui.platform !== "all" && r.platform !== ui.platform) return false;
      if (ui.status !== "all" && r.status !== ui.status) return false;
      if (q) {
        const blob = [r.order_sn, r.goods_title, r.shop_name, r.receiver, r.reason, r.aftersale_id].join(" ").toLowerCase();
        if (!blob.includes(q)) return false;
      }
      return true;
    });
  }

  function ordersTable(rows) {
    return `<table class="tbl">
      <thead><tr><th>订单</th><th>店铺</th><th>商品</th><th>金额</th><th>状态</th><th>收货信息</th></tr></thead>
      <tbody>
        ${rows.map((o) => {
          const meta = ORDER_STATUS_META[o.status] || ORDER_STATUS_META.unknown;
          const p = PLATFORMS[o.platform] || { name: o.platform, color: "#888" };
          return `<tr>
            <td><div class="order-sn mono">${esc(o.order_sn)}</div><div class="order-time">${esc((o.created_at || "").slice(5, 16))}</div></td>
            <td><div class="shop-inline"><span class="shop-pin" style="background:${p.color}"></span>${esc(o.shop_name || "")}</div><div class="order-time">${p.name}</div></td>
            <td><div class="goods-name" title="${esc(o.goods_title || "")}">${esc(o.goods_title || "—")}</div><div class="goods-sub">${o.goods_count || 0} 件${o.buyer_memo ? " · 买家留言：" + esc(o.buyer_memo) : ""}</div></td>
            <td class="amount">${fmtPrice(o.amount)}</td>
            <td><span class="badge ${meta.cls}">${esc(o.status_text || meta.label)}</span></td>
            <td><div class="goods-name" style="max-width:210px">${esc(o.receiver || "—")} ${o.address ? "· " + esc(o.address) : ""}</div><div class="goods-sub">${o.tracking_no ? "运单 " + esc(o.tracking_no) : "暂无运单"}</div></td>
          </tr>`;
        }).join("") || `<tr><td colspan="6"><div class="empty"><strong>${syncStore.ui.q || syncStore.ui.status !== "all" || syncStore.ui.platform !== "all" ? "没有匹配的订单" : "还没有订单数据"}</strong>${syncStore.ui.q || syncStore.ui.status !== "all" ? "试试清除筛选条件" : "点击「同步全部」拉取淘宝数据，或用「导入 Excel / CSV」把拼多多 / ERP 订单导进来"}</div></td></tr>`}
      </tbody>
    </table>`;
  }

  function aftersalesTable(rows) {
    return `<table class="tbl">
      <thead><tr><th>售后单</th><th>店铺</th><th>商品 / 原因</th><th>退款金额</th><th>状态</th><th>更新时间</th></tr></thead>
      <tbody>
        ${rows.map((a) => {
          const meta = AFTER_STATUS_META[a.status] || AFTER_STATUS_META.unknown;
          const p = PLATFORMS[a.platform] || { name: a.platform, color: "#888" };
          return `<tr>
            <td><div class="order-sn mono">${esc(a.aftersale_id || "—")}</div><div class="order-time">订单 ${esc(a.order_sn || "—")}</div></td>
            <td><div class="shop-inline"><span class="shop-pin" style="background:${p.color}"></span>${esc(a.shop_name || "")}</div><div class="order-time">${p.name} · ${esc(a.type_text || "售后")}</div></td>
            <td><div class="goods-name" title="${esc(a.goods_title || "")}">${esc(a.goods_title || "—")}</div><div class="goods-sub">${esc(a.reason || "未填写原因")}</div></td>
            <td class="amount">${fmtPrice(a.refund_amount)}</td>
            <td><span class="badge ${meta.cls}">${esc(a.status_text || meta.label)}</span></td>
            <td><div class="order-time">${esc((a.updated_at || a.created_at || "").slice(5, 16))}</div>${a.tracking_no ? `<div class="goods-sub">退回 ${esc(a.tracking_no)}</div>` : ""}</td>
          </tr>`;
        }).join("") || `<tr><td colspan="6"><div class="empty"><strong>还没有售后数据</strong>售后会随同步一起拉取；拼多多按 30 分钟窗口增量回看 3 小时</div></td></tr>`}
      </tbody>
    </table>`;
  }

  async function runSync(accountId) {
    if (syncStore.busy) return;
    syncStore.busy = accountId || "all";
    render();
    try {
      const results = await api("/api/sync", { method: "POST", body: JSON.stringify(accountId ? { account_id: accountId } : {}) });
      const list = Array.isArray(results) ? results : [results];
      const failed = list.filter((r) => !r.ok);
      const ok = list.filter((r) => r.ok);
      if (failed.length) {
        toast(`同步完成：${ok.length} 个成功，${failed.length} 个失败 · ${failed[0].error}`);
      } else if (list.length === 1) {
        toast(`已同步 ${list[0].orders} 笔订单、${list[0].aftersales} 笔售后${list[0].warning ? "（" + list[0].warning + "）" : ""}`);
      } else {
        toast(`已同步 ${ok.length} 个账号`);
      }
    } catch (e) {
      toast("同步失败：" + e.message);
    } finally {
      syncStore.busy = null;
      syncStore.loaded = false;
      refreshSync(true);
    }
  }

  function openAccountForm(account) {
    const editing = !!account;
    const a = account || { platform: "pdd", name: "", local_shop_id: "", mock: false, days: 7, has_secret: false, has_token: false, app_key: "", shop_id: "" };
    const isMock = a.mock;
    openModal({
      wide: true,
      title: editing ? "编辑接入账号" : "接入平台账号",
      sub: "订单与售后由本地服务直连平台开放接口拉取",
      body: `<form id="acctForm" class="form-grid" autocomplete="off">
        <div class="field full">
          <label>所属平台</label>
          <div class="platform-pick" id="acctPf" style="grid-template-columns:repeat(3,1fr)">
            <button type="button" class="platform-opt ${a.platform === "pdd" ? "sel" : ""}" data-pf="pdd"><b>拼</b>拼多多</button>
            <button type="button" class="platform-opt ${a.platform === "taobao" ? "sel" : ""}" data-pf="taobao"><b>淘</b>淘宝</button>
            <button type="button" class="platform-opt ${a.platform === "douyin" ? "sel" : ""}" data-pf="douyin"><b>抖</b>抖店</button>
          </div>
          <input type="hidden" name="platform" value="${esc(a.platform)}" />
        </div>
        <div class="field">
          <label>账号备注名称 <em>*</em></label>
          <input name="name" required maxlength="40" value="${esc(a.name || "")}" placeholder="例如：神思喵袜铺" />
        </div>
        <div class="field">
          <label>关联到本地店铺</label>
          <select name="local_shop_id">
            <option value="">不关联</option>
            ${state.shops.map((s) => `<option value="${s.id}" ${a.local_shop_id === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
          </select>
        </div>
        <div class="field full">
          <div class="switch-row">
            <div>
              <div class="switch-label">使用模拟数据</div>
              <div class="switch-hint">不连接平台，生成演示订单与售后，用于先体验看板</div>
            </div>
            <label class="switch"><input type="checkbox" id="acctMock" ${isMock ? "checked" : ""}/><i></i></label>
          </div>
        </div>
        <div class="field">
          <label>同步最近天数</label>
          <input name="days" type="number" min="1" max="30" value="${a.days || 7}" />
        </div>
        <div class="field">
          <label>启用状态</label>
          <select disabled><option>启用</option></select>
          <span class="hint">停用可在删除后重新接入</span>
        </div>
        <div class="full acct-live-fields" id="liveFields" style="${isMock ? "display:none" : ""}">
          <div class="form-grid">
            <div class="field">
              <label id="keyLabel">${a.platform === "pdd" ? "client_id" : "app_key"} <em>*</em></label>
              <input name="app_key" value="${esc(a.app_key || "")}" placeholder="${a.platform === "pdd" ? "拼多多开放平台应用 client_id" : a.platform === "taobao" ? "淘宝开放平台 app_key" : "抖店开放平台 app_key"}" />
            </div>
            <div class="field">
              <label id="secretLabel">${a.platform === "pdd" ? "client_secret" : "app_secret"} <em>*</em></label>
              <input name="app_secret" type="password" placeholder="${a.has_secret ? "已保存，留空保持不变" : "平台应用密钥"}" />
            </div>
            <div class="field full">
              <label id="tokenLabel">${a.platform === "taobao" ? "session（access_token）" : "access_token"} <em>*</em></label>
              <input name="access_token" type="password" placeholder="${a.has_token ? "已保存，留空保持不变" : "店铺授权后获得的 access_token"}" />
            </div>
            <div class="field full" id="shopIdField" style="${a.platform === "douyin" ? "" : "display:none"}">
              <label>抖店 shop_id</label>
              <input name="shop_id" value="${esc(a.shop_id || "")}" placeholder="自用型应用需要，授权店铺 ID" />
            </div>
          </div>
          <div class="tips" style="margin-top:12px">
            <h4>怎么拿到这些参数？</h4>
            <ol id="credTips">
              ${a.platform === "pdd"
                ? "<li>登录拼多多开放平台，创建自研应用，获取 client_id / client_secret</li><li>完成店铺授权，拿到该店铺的 access_token</li><li>保存后点「同步」，接口会直接返回平台错误信息，便于排查</li>"
                : a.platform === "taobao"
                  ? "<li>登录淘宝开放平台（open.taobao.com），创建应用并申请「交易」「退款」权限</li><li>完成店铺授权，获得 session（即 access_token），核对授权账号与店铺一致</li><li>淘宝默认用 md5 签名，接口版本 v2.0；先用 1～3 天窗口测试</li>"
                  : "<li>登录抖店开放平台，创建自用型应用，获取 app_key / app_secret / shop_id</li><li>自用型应用可用 shop_id 生成 token；工具型应用需走授权回调拿 access_token</li><li>抖店当前优先级后置，接口已预留，建议先跑通拼多多 / 淘宝</li>"}
            </ol>
          </div>
          <p class="muted" style="font-size:10.5px;margin:10px 0 0">凭证只写入本机 data/accounts.json，不会上传到任何服务器。</p>
        </div>
      </form>`,
      foot: `<button class="btn" data-act="modal-close">取消</button><button class="btn btn-primary" id="acctSave">${editing ? "保存" : "接入账号"}</button>`,
      onMount(root) {
        const pf = $("#acctPf", root);
        pf.addEventListener("click", (e) => {
          const b = e.target.closest("[data-pf]");
          if (!b) return;
          $$(".platform-opt", root).forEach((x) => x.classList.toggle("sel", x === b));
          $('input[name="platform"]', root).value = b.dataset.pf;
          $("#keyLabel", root).textContent = b.dataset.pf === "pdd" ? "client_id *" : "app_key *";
          $("#secretLabel", root).textContent = b.dataset.pf === "pdd" ? "client_secret *" : "app_secret *";
          $("#tokenLabel", root).textContent = b.dataset.pf === "taobao" ? "session（access_token）*" : "access_token *";
          $("#shopIdField", root).style.display = b.dataset.pf === "douyin" ? "" : "none";
          const tips = {
            pdd: "<li>登录拼多多开放平台，创建自研应用，获取 client_id / client_secret</li><li>完成店铺授权，拿到该店铺的 access_token</li><li>保存后点「同步」，接口会直接返回平台错误信息，便于排查</li>",
            taobao: "<li>登录淘宝开放平台（open.taobao.com），创建应用并申请「交易」「退款」权限</li><li>完成店铺授权，获得 session（即 access_token），核对授权账号与店铺一致</li><li>淘宝默认用 md5 签名，接口版本 v2.0；先用 1～3 天窗口测试</li>",
            douyin: "<li>登录抖店开放平台，创建自用型应用，获取 app_key / app_secret / shop_id</li><li>自用型应用可用 shop_id 生成 token；工具型应用需走授权回调拿 access_token</li><li>抖店当前优先级后置，接口已预留，建议先跑通拼多多 / 淘宝</li>"
          };
          $("#credTips", root).innerHTML = tips[b.dataset.pf] || "";
        });
        $("#acctMock", root).addEventListener("change", (e) => {
          $("#liveFields", root).style.display = e.target.checked ? "none" : "";
        });
        $("#acctSave", root).addEventListener("click", async () => {
          const form = $("#acctForm", root);
          if (!form.reportValidity()) return;
          const fd = new FormData(form);
          const mock = $("#acctMock", root).checked;
          const payload = {
            id: a.id || "",
            platform: String(fd.get("platform")),
            name: String(fd.get("name") || "").trim(),
            local_shop_id: String(fd.get("local_shop_id") || ""),
            mock,
            days: int(fd.get("days"), 7),
            app_key: String(fd.get("app_key") || "").trim(),
            app_secret: String(fd.get("app_secret") || "").trim(),
            access_token: String(fd.get("access_token") || "").trim(),
            shop_id: String(fd.get("shop_id") || "").trim()
          };
          if (!mock && !payload.app_secret && !(editing && a.has_secret)) {
            toast("请填写应用密钥，或勾选「使用模拟数据」");
            return;
          }
          if (!mock && !payload.access_token && !(editing && a.has_token)) {
            toast("请填写 access_token，或勾选「使用模拟数据」");
            return;
          }
          const btn = $("#acctSave", root);
          btn.disabled = true;
          try {
            await api("/api/accounts", { method: "POST", body: JSON.stringify(payload) });
            closeModal();
            toast(editing ? "账号已更新" : "账号已接入");
            syncStore.loaded = false;
            refreshSync(true);
          } catch (e) {
            toast("保存失败：" + e.message);
            btn.disabled = false;
          }
        });
      }
    });
  }

  function fileToBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => {
        const s = String(reader.result || "");
        resolve(s.slice(s.indexOf(",") + 1));
      };
      reader.onerror = () => reject(new Error("读取文件失败"));
      reader.readAsDataURL(file);
    });
  }

  function openImportModal(presetAccountId) {
    const accounts = (syncStore.status && syncStore.status.accounts) || [];
    const preset = accounts.find((a) => a.id === presetAccountId) || null;
    const shopMap = {};
    state.shops.forEach((s) => { shopMap[s.name] = s.id; });

    openModal({
      wide: true,
      title: "导入订单 / 售后",
      sub: "支持多文件、多店铺；自动识别表头并按「店铺名称」拆分账号",
      body: `<div class="import-layout">
        <div class="form-grid">
          <div class="field">
            <label>所属平台</label>
            <select id="impPlatform">
              <option value="pdd">拼多多</option>
              <option value="taobao">淘宝</option>
              <option value="douyin">抖店</option>
            </select>
          </div>
          <div class="field">
            <label>数据类型</label>
            <select id="impKind">
              <option value="">自动识别</option>
              <option value="orders">订单</option>
              <option value="aftersales">售后</option>
            </select>
          </div>
          <div class="field full">
            <label>归属方式</label>
            <select id="impMode">
              ${preset ? `<option value="fixed" selected>导入到「${esc(preset.name)}」</option>` : ""}
              <option value="split" ${preset ? "" : "selected"}>按店铺拆分，每店一个导入账号（推荐）</option>
              <option value="single">全部归到一个导入账号</option>
            </select>
            <span class="hint">合并表带「店铺名称」列时，会按店铺分别建账号；单店表则用店铺名或文件名建账号</span>
          </div>
          <div class="field full" id="impNameWrap" style="display:none">
            <label>账号名称</label>
            <input id="impName" maxlength="40" placeholder="例如：拼多多-神思喵袜铺" />
          </div>
        </div>

        <div class="dropzone" id="dropzone">
          <div class="dz-ico">${ICONS.upload}</div>
          <div class="dz-title">点击选择文件，或拖到这里</div>
          <div class="dz-sub">可一次选多个 .xlsx / .xlsm / .csv；单文件建议小于 10MB</div>
          <input type="file" id="impFile" accept=".xlsx,.xlsm,.csv" multiple hidden />
        </div>

        <div id="importList"></div>
        <div id="importPreview"></div>
      </div>`,
      foot: `<button class="btn" data-act="modal-close">取消</button><button class="btn btn-primary" id="importGo" disabled>导入</button>`,
      onMount(root) {
        let files = [];
        let busy = false;
        const $file = $("#impFile", root);
        const $drop = $("#dropzone", root);
        const $list = $("#importList", root);
        const $preview = $("#importPreview", root);
        const $go = $("#importGo", root);
        const $mode = $("#impMode", root);
        const $nameWrap = $("#impNameWrap", root);
        const $name = $("#impName", root);
        const $kind = $("#impKind", root);
        const $platform = $("#impPlatform", root);

        if (preset) $platform.value = preset.platform;

        const baseName = (n) => String(n || "").replace(/\.[^.]+$/, "");

        const updateMode = () => {
          $nameWrap.style.display = $mode.value === "single" ? "" : "none";
        };
        $mode.addEventListener("change", updateMode);
        updateMode();

        const updateGo = () => {
          const ready = files.filter((f) => f.preview && !(f.preview.missing || []).length);
          const loading = files.some((f) => f.loading);
          $go.disabled = busy || loading || ready.length === 0;
          $go.textContent = busy ? "导入中…" : (ready.length > 1 ? `导入 ${ready.length} 个文件` : "导入");
        };

        const renderList = () => {
          if (!files.length) { $list.innerHTML = ""; updateGo(); return; }
          $list.innerHTML = `<div class="import-card">
            <div class="import-head"><b>已选 ${files.length} 个文件</b><span class="muted">识别完成后可统一导入</span></div>
            <div class="table-wrap" style="margin-top:10px"><table class="mini-tbl">
              <thead><tr><th>文件</th><th>识别</th><th>店铺</th><th>行数</th><th>状态</th><th></th></tr></thead>
              <tbody>${files.map((f, i) => {
                const p = f.preview;
                const shops = p && p.shops && p.shops.length ? p.shops.map((s) => `${s.name}(${s.count})`).join("、") : (p && p.shop_hint) || "—";
                return `<tr>
                  <td title="${esc(f.file.name)}" style="max-width:190px">${esc(f.file.name)}</td>
                  <td>${p ? esc(p.kind_label) : "—"}</td>
                  <td title="${esc(shops)}" style="max-width:200px">${esc(shops)}</td>
                  <td>${p ? fmtNum(p.total) : "—"}</td>
                  <td>${f.loading ? '<span class="badge badge-blue">识别中</span>' : f.error ? `<span class="badge badge-red" title="${esc(f.error)}">失败</span>` : p && (p.missing || []).length ? '<span class="badge badge-amber">缺单号</span>' : '<span class="badge badge-green">就绪</span>'}</td>
                  <td><button class="mini-btn" data-remove="${i}" title="移除">${ICONS.close}</button></td>
                </tr>`;
              }).join("")}</tbody>
            </table></div>
          </div>`;
        };

        const renderPreview = () => {
          const f = files.find((x) => x.preview);
          if (!f) { $preview.innerHTML = ""; return; }
          const p = f.preview;
          const cols = p.sample.length ? Object.keys(p.sample[0]) : [];
          $preview.innerHTML = `<div class="import-card">
            <div class="import-head">
              <b>${esc(f.file.name)}</b>
              <span class="badge badge-blue">${esc(p.kind_label)}</span>
              <span class="muted">匹配 ${Object.keys(p.mapping).length} 个字段</span>
            </div>
            <div class="chips" style="margin:9px 0 10px">${Object.values(p.mapping).map((m) => `<span class="chip">${esc(m)}</span>`).join("")}</div>
            ${cols.length ? `<div class="table-wrap"><table class="mini-tbl">
              <thead><tr>${cols.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>
              <tbody>${p.sample.map((row) => `<tr>${cols.map((c) => `<td>${esc(row[c] ?? "")}</td>`).join("")}</tr>`).join("")}</tbody>
            </table></div>` : ""}
            <p class="muted" style="font-size:10.5px;margin:9px 0 0">预览前 3 行；导入按单号去重，重复数据只更新。</p>
          </div>`;
        };

        const renderAll = () => { renderList(); renderPreview(); updateGo(); };

        const runPreview = async (entry) => {
          entry.loading = true;
          entry.error = "";
          entry.preview = null;
          renderAll();
          try {
            entry.preview = await api("/api/import/preview", {
              method: "POST",
              body: JSON.stringify({ filename: entry.file.name, content_b64: entry.b64, kind: $kind.value })
            });
          } catch (e) {
            entry.error = e.message;
          }
          entry.loading = false;
          renderAll();
        };

        const handleFiles = async (fileList) => {
          const incoming = Array.from(fileList || []);
          const entries = [];
          for (const f of incoming) {
            if (files.length + entries.length >= 20) { toast("一次最多 20 个文件"); break; }
            const ext = (f.name.split(".").pop() || "").toLowerCase();
            if (!["xlsx", "xlsm", "csv"].includes(ext)) { toast(`${f.name}：只支持 xlsx / csv`); continue; }
            if (f.size > 10 * 1024 * 1024) { toast(`${f.name}：超过 10MB`); continue; }
            entries.push({ file: f, b64: "", preview: null, error: "", loading: true });
          }
          if (!entries.length) return;
          // 先全部入列并置为识别中，避免只完成第一个文件时按钮就可用
          files.push(...entries);
          renderAll();
          for (const entry of entries) {
            try {
              entry.b64 = await fileToBase64(entry.file);
              await runPreview(entry);
            } catch (e) {
              entry.loading = false;
              entry.error = e.message;
              renderAll();
            }
          }
        };

        $list.addEventListener("click", (e) => {
          const b = e.target.closest("[data-remove]");
          if (!b) return;
          files.splice(int(b.dataset.remove), 1);
          renderAll();
        });

        $drop.addEventListener("click", () => $file.click());
        $file.addEventListener("change", (e) => { handleFiles(e.target.files); e.target.value = ""; });
        ["dragenter", "dragover"].forEach((ev) => $drop.addEventListener(ev, (e) => {
          e.preventDefault(); $drop.classList.add("drag");
        }));
        ["dragleave", "drop"].forEach((ev) => $drop.addEventListener(ev, (e) => {
          e.preventDefault(); $drop.classList.remove("drag");
        }));
        $drop.addEventListener("drop", (e) => {
          handleFiles(e.dataTransfer && e.dataTransfer.files);
        });

        const repreviewAll = () => {
          if (!files.length) return;
          files.forEach((f) => { f.preview = null; });
          files.forEach((f) => { if (f.b64) runPreview(f); });
        };
        $kind.addEventListener("change", repreviewAll);
        $platform.addEventListener("change", () => {
          if ($mode.value === "single" && !$name.value.trim()) {
            $name.value = PLATFORMS[$platform.value] ? PLATFORMS[$platform.value].name + "导入" : "导入数据";
          }
        });

        $go.addEventListener("click", async () => {
          const ready = files.filter((f) => f.preview && !(f.preview.missing || []).length);
          if (!ready.length) return;
          busy = true;
          updateGo();
          let total = 0, added = 0, updated = 0, skipped = 0;
          const names = [];
          const errors = [];
          for (let i = 0; i < ready.length; i++) {
            const entry = ready[i];
            $go.textContent = `导入中 ${i + 1}/${ready.length}…`;
            try {
              const isFixed = $mode.value === "fixed";
              const isSingle = $mode.value === "single";
              const result = await api("/api/import/commit", {
                method: "POST",
                body: JSON.stringify({
                  filename: entry.file.name,
                  content_b64: entry.b64,
                  kind: entry.preview.kind,
                  platform: $platform.value,
                  split_by_shop: $mode.value === "split",
                  account_id: isFixed ? presetAccountId : "",
                  account_name: isSingle ? ($name.value.trim() || (PLATFORMS[$platform.value].name + "导入")) : (entry.preview.shop_hint || baseName(entry.file.name)),
                  shop_map: shopMap
                })
              });
              total += result.total;
              added += result.added;
              updated += result.updated;
              skipped += result.skipped;
              (result.accounts || []).forEach((a) => names.push(a.name));
            } catch (e) {
              errors.push(`${entry.file.name}：${e.message}`);
            }
          }
          busy = false;
          if (!total) {
            $go.disabled = false;
            $go.textContent = "导入";
            toast("导入失败：" + (errors[0] || "没有可导入的数据"));
            return;
          }
          closeModal();
          const who = Array.from(new Set(names));
          toast(`已导入 ${total} 条：新增 ${added}，更新 ${updated}${skipped ? `，跳过 ${skipped}` : ""}${who.length ? "；账号：" + who.slice(0, 3).join("、") + (who.length > 3 ? " 等" : "") : ""}`);
          if (errors.length) setTimeout(() => toast("部分文件失败：" + errors[0]), 2600);
          syncStore.loaded = false;
          refreshSync(true);
        });

        renderAll();
      }
    });
  }

  function deleteAccount(accId) {
    const acc = (syncStore.status && syncStore.status.accounts || []).find((a) => a.id === accId);
    if (!acc) return;
    confirmDialog(`删除「${acc.name}」？`, "账号与已同步到本机的该账号订单、售后会一并删除，平台上的数据不受影响。", "删除账号", true).then(async (ok) => {
      if (!ok) return;
      try {
        await api("/api/accounts/delete", { method: "POST", body: JSON.stringify({ id: accId }) });
        toast("账号已删除");
        syncStore.loaded = false;
        refreshSync(true);
      } catch (e) {
        toast("删除失败：" + e.message);
      }
    });
  }

  function clearSyncData() {
    confirmDialog("清空同步数据？", "会删除本机已同步的全部订单与售后记录，账号配置保留。下次同步可重新拉取。", "清空数据", true).then(async (ok) => {
      if (!ok) return;
      try {
        await api("/api/clear", { method: "POST", body: JSON.stringify({ kind: "all" }) });
        toast("同步数据已清空");
        syncStore.loaded = false;
        refreshSync(true);
      } catch (e) {
        toast("清空失败：" + e.message);
      }
    });
  }

  /* ---------------- integrations ---------------- */
  const integrationStore = { data: null, loading: false, error: "", timer: null };

  function loadIntegrations(force) {
    if (integrationStore.loading) return;
    if (integrationStore.data && !force) return;
    integrationStore.loading = true;
    api("/api/integrations").then((data) => {
      integrationStore.data = data;
      integrationStore.error = "";
    }).catch((e) => {
      integrationStore.error = e.message;
    }).finally(() => {
      integrationStore.loading = false;
      if (currentRoute() === "integrations") render();
    });
  }

  function scheduleIntegrationPoll() {
    if (integrationStore.timer) clearTimeout(integrationStore.timer);
    const d = integrationStore.data;
    if (!d || !(d.jobs || []).some((j) => j.status === "running")) return;
    integrationStore.timer = setTimeout(() => {
      integrationStore.timer = null;
      if (currentRoute() === "integrations") loadIntegrations(true);
    }, 2500);
  }

  function integrationBadge(ok, okText, badText) {
    return `<span class="badge ${ok ? "badge-green" : "badge-amber"}"><i class="dot"></i>${ok ? okText : badText}</span>`;
  }

  function renderIntegrations(view) {
    if (!integrationStore.data && !integrationStore.loading) loadIntegrations();
    const d = integrationStore.data;

    if (!d) {
      view.innerHTML = integrationStore.error
        ? `<div class="banner red">${ICONS.info}<div><b>集成服务不可用</b>${esc(integrationStore.error)}</div></div>`
        : `<div class="card empty" style="margin-top:20px"><strong>正在读取集成状态…</strong>需要本地服务运行</div>`;
      return;
    }

    const wx = d.wechat || {};
    const login = d.pdd_login || {};
    const orders = d.pdd_orders || {};
    const jobs = (d.jobs || []).slice().reverse();

    view.innerHTML = `
      <div class="banner" style="margin-top:14px">${ICONS.info}
        <div><b>这些能力来自 DSH 的本地插件</b>看板直接复用 <code>pdd_workbench</code> 的登录态、微信通道和抓单脚本，不复制登录信息；DSH 与客户端共用同一份 cookie 和订单缓存。</div>
      </div>

      <div class="data-grid" style="margin-top:14px">
        <section class="card data-card">
          <div class="data-ico" style="background:var(--green-soft);color:var(--green)">${ICONS.bag}</div>
          <h3>微信通道 ${integrationBadge(!!wx.ok, "已连接", "未连接")}</h3>
          <p>${wx.ok ? `当前会话：${esc(wx.contact || "微信")}` : esc(wx.error || "微信主窗口没找到，请先打开微信")}。用于接收二维码、登录成功通知和日报。</p>
          <div class="field" style="margin-bottom:10px">
            <input id="wxTestText" maxlength="200" placeholder="给店主发一条微信…" value="店脉客户端已启动" />
          </div>
          <div class="btn-row">
            <button class="btn btn-primary" data-act="int-send">${ICONS.upload} 发微信</button>
            <button class="btn" data-act="int-refresh">${ICONS.refresh} 刷新状态</button>
          </div>
        </section>

        <section class="card data-card">
          <div class="data-ico">${ICONS.shop}</div>
          <h3>拼多多登录 ${integrationBadge(!!login.ok, "已登录", "需登录")}</h3>
          <p>cookie 保存于 ${login.saved_at ? esc(login.saved_at) : "尚未保存"}。点「扫码登录」后，完整二维码会发到微信，扫码成功自动保存，无需再手动跑脚本。</p>
          <div class="btn-row">
            <button class="btn btn-primary" data-act="int-qr">${ICONS.shop} 扫码登录</button>
            <button class="btn" data-act="int-refresh">${ICONS.refresh} 刷新状态</button>
          </div>
        </section>

        <section class="card data-card">
          <div class="data-ico" style="background:var(--violet-soft);color:var(--violet)">${ICONS.box}</div>
          <h3>拼多多订单</h3>
          <p>本地缓存 <b>${fmtNum(orders.count || 0)}</b> 笔；上次抓取 ${orders.last_sync ? esc(orders.last_sync) : "尚未抓取"}。抓单会打开浏览器并逐页读取订单，约 2–3 分钟。</p>
          <div class="btn-row">
            <button class="btn btn-primary" data-act="int-sync">${ICONS.download} 同步订单</button>
            <button class="btn" data-act="int-refresh">${ICONS.refresh} 刷新状态</button>
          </div>
        </section>

        <section class="card data-card">
          <div class="data-ico" style="background:var(--amber-soft);color:var(--amber)">${ICONS.database}</div>
          <h3>共享商品库</h3>
          <p>服务端商品库 <b>${fmtNum(d.products || 0)}</b> 件，打开看板会自动合并到商品库；换浏览器或清缓存后仍能恢复。</p>
          <div class="btn-row">
            <button class="btn" data-act="nav" data-route="products">${ICONS.arrow} 去商品库</button>
            <button class="btn" data-act="nav" data-route="orders">${ICONS.arrow} 订单售后</button>
          </div>
        </section>
      </div>

      <div class="section-head"><h2>最近任务</h2><p>扫码登录 / 抓单的输出会显示在这里</p></div>
      <section class="card" style="padding:14px 18px">
        ${jobs.length ? jobs.slice(0, 4).map((j) => `
          <div class="job-row">
            <div class="job-head">
              <span class="badge ${j.status === "running" ? "badge-blue" : j.status === "done" ? "badge-green" : "badge-red"}">${j.status === "running" ? "进行中" : j.status === "done" ? "完成" : "失败"}</span>
              <b>${esc(j.name)}</b>
              <span class="muted">${esc(j.started || "")}</span>
            </div>
            <pre class="job-log">${esc((j.output || []).slice(-8).join("\n") || "等待输出…")}</pre>
          </div>`).join("") : `<div class="empty" style="padding:26px">还没有任务。扫码登录或同步订单后，这里会显示进度。</div>`}
      </section>
      <p class="muted" style="font-size:11px;margin-top:12px">DSH 工作区：${esc(d.dsh_workspace || "")} · 关闭客户端只会停止看板服务，不会删除 data/ 和 DSH 插件数据。</p>
    `;

    scheduleIntegrationPoll();
  }

  async function runIntegration(action, payload) {
    try {
      const data = await api("/api/integrations/action", {
        method: "POST",
        body: JSON.stringify(Object.assign({ action }, payload || {}))
      });
      if (action === "wechat_send") toast(data.ok ? "已发送微信" : ("发送失败：" + (data.error || "")));
      else toast("任务已启动，进度在下方查看");
      integrationStore.data = null;
      loadIntegrations(true);
    } catch (e) {
      toast("操作失败：" + e.message);
    }
  }

  /* ---------------- license ---------------- */
  const licenseStore = { data: null, loading: false, error: "" };
  const versionStore = { data: null };
  const updateStore = { info: null, path: "" };

  function loadVersion() {
    fetch("/api/version", { headers: authHeaders() }).then((r) => r.json()).then((body) => {
      if (body && body.ok) versionStore.data = body.data;
    }).catch(() => {});
  }

  async function checkUpdate() {
    const box = $("#updateInfo");
    if (box) box.textContent = "正在检查…";
    try {
      const data = await api("/api/update/check");
      if (!data.ok) {
        if (box) box.textContent = data.error || "检查失败";
        return;
      }
      if (data.available) {
        updateStore.info = data;
        if (box) box.innerHTML = `<b>发现新版本 ${esc(data.latest)}</b>（当前 ${esc(data.current.version)}）<br>${esc(data.notes || "")}`
          + (data.url ? `<div style="margin-top:8px"><button class="btn btn-primary" data-act="update-download">${ICONS.download} 下载更新</button></div>` : "");
      } else {
        if (box) box.textContent = `已是最新版本 ${data.current.version}`;
      }
    } catch (e) {
      if (box) box.textContent = "检查失败：" + e.message;
    }
  }

  async function downloadUpdate() {
    const info = updateStore.info;
    if (!info || !info.url) return toast("没有下载地址");
    const box = $("#updateInfo");
    if (box) box.textContent = "正在下载…";
    try {
      await api("/api/update/download", {
        method: "POST",
        body: JSON.stringify({ url: info.url, sha256: info.sha256 || "", version: info.latest })
      });
      pollUpdate();
    } catch (e) {
      if (box) box.textContent = "下载失败：" + e.message;
    }
  }

  function pollUpdate() {
    setTimeout(async () => {
      try {
        const s = await api("/api/update/status");
        const box = $("#updateInfo");
        if (!box) return;
        if (s.status === "downloading") {
          box.textContent = `下载中 ${s.progress || 0}%…`;
          pollUpdate();
        } else if (s.status === "done") {
          updateStore.path = s.path;
          box.innerHTML = `下载完成，可以安装。<div style="margin-top:8px"><button class="btn btn-primary" data-act="update-apply" data-path="${esc(s.path)}">安装并重启</button></div>`;
        } else if (s.status === "error") {
          box.textContent = "下载失败：" + (s.error || "");
        }
      } catch (e) {
        /* ignore */
      }
    }, 1200);
  }

  async function applyUpdate(path) {
    if (!confirm("将启动安装程序并关闭当前窗口，确定继续？")) return;
    try {
      await api("/api/update/apply", { method: "POST", body: JSON.stringify({ path }) });
      toast("安装程序已启动，请按向导完成更新");
    } catch (e) {
      toast("启动失败：" + e.message);
    }
  }

  function loadLicense(force) {
    if (licenseStore.loading) return;
    if (licenseStore.data && !force) return;
    licenseStore.loading = true;
    api("/api/license").then((data) => {
      licenseStore.data = data;
      licenseStore.error = "";
    }).catch((e) => {
      licenseStore.error = e.message;
    }).finally(() => {
      licenseStore.loading = false;
      if (currentRoute() === "license") render();
    });
  }

  function renderLicense(view) {
    if (!licenseStore.data && !licenseStore.loading) loadLicense();
    const d = licenseStore.data;
    if (!d) {
      view.innerHTML = licenseStore.error
        ? `<div class="banner red">${ICONS.info}<div><b>授权服务不可用</b>${esc(licenseStore.error)}</div></div>`
        : `<div class="card empty" style="margin-top:20px"><strong>正在读取授权状态…</strong></div>`;
      return;
    }
    const plans = [
      ["trial", "试用版", "2 家店 / 1 用户 / 14 天", "免费"],
      ["basic", "基础版", "3 家店 / 1 用户 / 1 年", "¥399/年"],
      ["pro", "专业版", "10 家店 / 3 用户 / 1 年", "¥1,299/年"],
      ["enterprise", "旗舰版", "99 家店 / 20 用户 / 1 年", "¥3,999/年"],
    ];
    const active = !!d.active;
    if (!versionStore.data) loadVersion();
    const ver = versionStore.data || { version: "1.1.0", build: "" };
    const badge = d.mode === "licensed"
      ? `<span class="badge ${active ? "badge-green" : "badge-red"}"><i class="dot"></i>${active ? "已授权" : "已过期"}</span>`
      : `<span class="badge ${active ? "badge-amber" : "badge-red"}"><i class="dot"></i>${active ? "试用中" : "试用已到期"}</span>`;
    view.innerHTML = `
      <div class="banner" style="margin-top:14px">${ICONS.info}
        <div><b>本机授权</b>授权码离线校验、绑定机器码；到期后看板只读，续费后恢复。正式发布时安装包只带公钥，私钥由发行方保管。</div>
      </div>
      <div class="data-grid" style="margin-top:14px">
        <section class="card data-card">
          <div class="data-ico">${ICONS.bag}</div>
          <h3>当前版本 ${badge}</h3>
          <p>套餐：<b>${esc(d.plan_name || d.plan || "试用版")}</b><br>
             到期：${esc(d.expires || "未设置")}（剩余 ${fmtNum(d.days_left || 0)} 天）</p>
          <div class="btn-row"><button class="btn" data-act="lic-refresh">${ICONS.refresh} 刷新</button></div>
        </section>
        <section class="card data-card">
          <div class="data-ico">${ICONS.database}</div>
          <h3>本机机器码</h3>
          <p><code style="font-size:15px;letter-spacing:1px">${esc(d.machine || "")}</code><br>把机器码发给发行方，签发绑定本机的授权码。</p>
          <div class="btn-row"><button class="btn" data-act="lic-copy">${ICONS.copy} 复制机器码</button></div>
        </section>
        <section class="card data-card" style="grid-column:span 2">
          <div class="data-ico">${ICONS.upload}</div>
          <h3>激活授权码</h3>
          <p>粘贴 <code>SP-...</code> 开头的授权码，校验签名与机器码后立即生效。</p>
          <div class="field" style="margin-bottom:10px"><input id="licKey" placeholder="SP-..." /></div>
          <div class="btn-row"><button class="btn btn-primary" data-act="lic-activate">激活</button></div>
        </section>
      </div>
      <div class="section-head"><h2>商业化套餐</h2><p>按店铺数和用户数分层，年付</p></div>
      <section class="card" style="padding:6px 18px 14px">
        <table class="table">
          <thead><tr><th>套餐</th><th>额度</th><th>价格</th><th>状态</th></tr></thead>
          <tbody>${plans.map((p) => `<tr>
            <td><b>${p[1]}</b></td><td>${p[2]}</td><td>${p[3]}</td>
            <td>${d.plan === p[0] ? '<span class="badge badge-blue">当前</span>' : '<span class="muted">—</span>'}</td>
          </tr>`).join("")}</tbody>
        </table>
        <p class="muted" style="font-size:11px;margin-top:10px">试用到期后：已有数据保留，新增店铺/同步等写操作需激活；商业化版本将按套餐限制店铺数与用户数。</p>
      </section>
      <div class="section-head"><h2>版本与更新</h2><p>当前安装版本与更新检查</p></div>
      <section class="card" style="padding:16px 18px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
          <div><b>店脉 v${esc(ver.version)}</b> <span class="muted">${esc(ver.build || "")}</span>
            <div class="file-note" id="updateInfo" style="margin-top:6px">发行通道：${esc(ver.channel || "stable")}</div>
          </div>
          <button class="btn" data-act="check-update">${ICONS.refresh} 检查更新</button>
        </div>
      </section>
      <div class="section-head"><h2>运营概览</h2><p>本机数据与授权状态</p></div>
      <section class="card" style="padding:16px 18px" id="opsStats">
        <span class="muted">加载中…</span>
      </section>`;
    loadOpsStats();
  }

  async function loadOpsStats() {
    try {
      const d = await api("/api/ops/stats");
      const box = $("#opsStats");
      if (!box) return;
      box.innerHTML = `<div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px">
        <div><b>${d.orders}</b><div class="file-note">订单</div></div>
        <div><b>${d.aftersales}</b><div class="file-note">售后</div></div>
        <div><b>${d.shops}</b><div class="file-note">店铺</div></div>
        <div><b>${d.products}</b><div class="file-note">商品</div></div>
        <div><b>${d.users}</b><div class="file-note">团队成员</div></div>
        <div><b>${d.backups}</b><div class="file-note">备份份数</div></div>
        <div><b>${esc(d.license.plan_name || d.license.plan)}</b><div class="file-note">当前套餐</div></div>
        <div><b>v${esc(d.version.version)}</b><div class="file-note">版本</div></div>
      </div>`;
    } catch (e) {
      const box = $("#opsStats");
      if (box) box.innerHTML = `<span class="muted">${esc(e.message)}</span>`;
    }
  }

  async function activateLicense() {
    const input = $("#licKey");
    const key = input ? input.value.trim() : "";
    if (!key) return toast("请先粘贴授权码");
    try {
      const data = await api("/api/license/activate", {
        method: "POST",
        body: JSON.stringify({ key })
      });
      licenseStore.data = data;
      toast("授权已激活：" + (data.plan_name || data.plan));
      render();
    } catch (e) {
      toast("激活失败：" + e.message);
    }
  }

  /* ---------------- team ---------------- */
  const teamStore = { users: [], audit: [], loaded: false, loading: false };

  function loadTeam() {
    if (teamStore.loading) return;
    teamStore.loading = true;
    Promise.all([api("/api/users"), api("/api/audit")]).then(([users, audit]) => {
      teamStore.users = users || [];
      teamStore.audit = audit || [];
      teamStore.loaded = true;
    }).catch(() => {}).finally(() => {
      teamStore.loading = false;
      if (currentRoute() === "team") render();
    });
  }

  function renderTeam(view) {
    if (!authStore.user) {
      renderLoginGate(view);
      return;
    }
    const u = authStore.user;
    const isAdmin = ({ owner: 40, admin: 30, operator: 20, viewer: 10 }[u.role] || 0) >= 30;
    if (isAdmin && !teamStore.loaded && !teamStore.loading) loadTeam();
    const roleName = { owner: "老板", admin: "管理员", operator: "运营", viewer: "只读" };
    view.innerHTML = `
      <div class="data-grid" style="margin-top:14px">
        <section class="card data-card">
          <div class="data-ico">${ICONS.bag}</div>
          <h3>当前账号 <span class="badge badge-green"><i class="dot"></i>${esc(roleName[u.role] || u.role)}</span></h3>
          <p>${esc(u.name || u.username)}（${esc(u.username)}）<br>上次登录：${esc(u.last_login || "首次")}</p>
          <div class="btn-row">
            <button class="btn" data-act="team-logout">退出登录</button>
          </div>
          <div class="field" style="margin-top:14px"><input id="oldPass" type="password" placeholder="原密码" /></div>
          <div class="field" style="margin-bottom:8px"><input id="newPass" type="password" placeholder="新密码（≥6 位）" /></div>
          <button class="btn" data-act="team-pass">修改密码</button>
        </section>
        <section class="card data-card">
          <div class="data-ico">${ICONS.database}</div>
          <h3>登录保护</h3>
          <p>${authStore.required ? "已开启：打开看板需要登录。" : "未开启：本机可直接打开。"}</p>
          ${u.role === "owner"
            ? `<div class="btn-row"><button class="btn ${authStore.required ? "" : "btn-primary"}" data-act="team-toggle-auth">${authStore.required ? "关闭登录保护" : "开启登录保护"}</button></div>`
            : `<div class="file-note">只有老板可以修改登录策略</div>`}
        </section>
      </div>

      ${isAdmin ? `
      <div class="section-head"><h2>成员</h2><p>老板 / 管理员 / 运营 / 只读，四级权限</p></div>
      <section class="card" style="padding:16px 18px">
        <table class="table">
          <thead><tr><th>成员</th><th>账号</th><th>角色</th><th>状态</th><th>上次登录</th><th>操作</th></tr></thead>
          <tbody>${(teamStore.users || []).map((m) => `<tr>
            <td><b>${esc(m.name || m.username)}</b></td>
            <td>${esc(m.username)}</td>
            <td>${esc(roleName[m.role] || m.role)}</td>
            <td>${m.enabled ? '<span class="badge badge-green">启用</span>' : '<span class="badge badge-gray">停用</span>'}</td>
            <td class="muted">${esc(m.last_login || "—")}</td>
            <td>
              ${m.id === u.id ? '<span class="muted">当前</span>' :
                `<button class="mini-btn" data-act="team-del" data-id="${m.id}" title="删除">${ICONS.trash}</button>`}
            </td>
          </tr>`).join("")}</tbody>
        </table>
        <div class="btn-row" style="margin-top:14px;flex-wrap:wrap">
          <input id="teamName" placeholder="姓名" style="width:120px" />
          <input id="teamUser" placeholder="账号" style="width:120px" />
          <input id="teamPass" placeholder="初始密码（≥6位）" style="width:150px" />
          <select id="teamRole" style="width:110px">
            <option value="operator">运营</option>
            <option value="admin">管理员</option>
            <option value="viewer">只读</option>
          </select>
          <button class="btn btn-primary" data-act="team-add">${ICONS.plus} 添加成员</button>
        </div>
        <div class="file-note" style="margin-top:10px">初始账号 admin / admin123；建议登录后立即改密码。</div>
      </section>
      <div class="section-head"><h2>操作日志</h2><p>最近 200 条</p></div>
      <section class="card" style="padding:12px 18px">
        ${(teamStore.audit || []).length ? `<table class="table"><thead><tr><th>时间</th><th>成员</th><th>动作</th><th>详情</th></tr></thead>
          <tbody>${teamStore.audit.slice(0, 30).map((a) => `<tr><td>${esc(a.at)}</td><td>${esc(a.user)}</td><td>${esc(a.action)}</td><td class="muted">${esc(a.detail || "")}</td></tr>`).join("")}</tbody></table>` : '<div class="empty" style="padding:20px">暂无日志</div>'}
      </section>` : ""}`;
  }

  async function teamAdd() {
    try {
      await api("/api/users", {
        method: "POST",
        body: JSON.stringify({
          action: "create",
          username: ($("#teamUser") || {}).value || "",
          password: ($("#teamPass") || {}).value || "",
          name: ($("#teamName") || {}).value || "",
          role: ($("#teamRole") || {}).value || "operator"
        })
      });
      toast("成员已添加");
      teamStore.loaded = false;
      loadTeam();
    } catch (e) {
      toast("添加失败：" + e.message);
    }
  }

  async function teamDelete(id) {
    if (!confirm("确定删除该成员？")) return;
    try {
      await api("/api/users", { method: "POST", body: JSON.stringify({ action: "delete", id }) });
      toast("已删除");
      teamStore.loaded = false;
      loadTeam();
    } catch (e) {
      toast("删除失败：" + e.message);
    }
  }

  async function teamToggleAuth() {
    try {
      const data = await api("/api/auth/settings", {
        method: "POST", body: JSON.stringify({ auth_required: !authStore.required })
      });
      authStore.required = !!data.auth_required;
      toast(authStore.required ? "已开启登录保护" : "已关闭登录保护");
      render();
    } catch (e) {
      toast("操作失败：" + e.message);
    }
  }

  async function changeMyPassword() {
    try {
      await api("/api/auth/password", {
        method: "POST",
        body: JSON.stringify({
          old: ($("#oldPass") || {}).value || "",
          new: ($("#newPass") || {}).value || ""
        })
      });
      toast("密码已修改");
      if ($("#oldPass")) $("#oldPass").value = "";
      if ($("#newPass")) $("#newPass").value = "";
    } catch (e) {
      toast("修改失败：" + e.message);
    }
  }

  /* ---------------- shops ---------------- */
  function renderShops(view) {
    const q = state.ui.shopQuery.trim().toLowerCase();
    const pf = state.ui.shopPlatform;
    const list = state.shops.filter((s) => {
      if (pf !== "all" && s.platform !== pf) return false;
      if (q && !(s.name + " " + (s.note || "")).toLowerCase().includes(q)) return false;
      return true;
    });

    view.innerHTML = `
      <div class="toolbar">
        <div class="search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <input id="shopSearch" type="search" placeholder="搜索店铺名称…" value="${esc(state.ui.shopQuery)}" />
        </div>
        <select class="select" id="shopPlatform">
          <option value="all">全部平台</option>
          ${Object.keys(PLATFORMS).map((k) => `<option value="${k}" ${pf === k ? "selected" : ""}>${PLATFORMS[k].name}${PLATFORMS[k].todo ? "（待定）" : ""}</option>`).join("")}
        </select>
        <span class="muted" style="font-size:12px">共 ${list.length} 家店铺</span>
        <div class="spacer"></div>
        <button class="btn btn-primary" data-act="add-shop">${ICONS.plus} 新增店铺</button>
      </div>

      <div class="shop-grid">
        ${list.map(shopCard).join("") || `<div class="card empty" style="grid-column:1/-1"><strong>没有匹配的店铺</strong>换个关键词，或新增一家店铺</div>`}
      </div>

      <div class="section-head"><h2>平台接入说明</h2></div>
      <div class="grid-2">
        <div class="card" style="padding:18px 20px">
          <div class="chart-title" style="margin-bottom:10px">当前支持</div>
          <div class="platform-list">
            ${Object.keys(PLATFORMS).map((k) => `
              <div class="pf-row"><span class="badge badge-platform ${PLATFORMS[k].cls}">${PLATFORMS[k].name}</span>
              <span class="muted">${PLATFORMS[k].todo ? "开店资料准备中，字段已预留" : "店铺信息、商品与铺货状态已支持"}</span>
              <b>${state.shops.filter((s) => s.platform === k).length} 店</b></div>`).join("")}
          </div>
        </div>
        <div class="card" style="padding:18px 20px">
          <div class="chart-title" style="margin-bottom:10px">下一步</div>
          <p class="muted" style="font-size:12px;line-height:1.85;margin:0">
            看板目前是「信息维护」模式：店铺资料、商品资料、铺货进度统一在一处管理。
            后续可接入各平台开放接口自动同步订单与销量；虾皮确定后补充币种、物流与站点字段。
          </p>
        </div>
      </div>
    `;

    $("#shopSearch").addEventListener("input", (e) => {
      state.ui.shopQuery = e.target.value;
      const pos = e.target.selectionStart;
      renderShops($("#view"));
      const el = $("#shopSearch"); el.focus(); el.setSelectionRange(pos, pos);
    });
    $("#shopPlatform").addEventListener("change", (e) => { state.ui.shopPlatform = e.target.value; renderShops($("#view")); });
  }

  function shopCard(s) {
    const pct = Math.min(100, Math.round((num(s.sales30d) / (num(s.target30d) || 1)) * 100));
    const cnt = productsOfShop(s.id).length;
    const d = daysUntil(s.expireAt);
    const expireTxt = s.expireAt ? (d !== null && d <= 45 ? `<span style="color:${d <= 20 ? "var(--red)" : "var(--amber)"}">${d < 0 ? "已过期" : d + " 天后到期"}</span>` : s.expireAt) : "未设置";
    return `<article class="card shop-card">
      <div class="shop-card-top">
        ${shopAvatar(s)}
        <div class="shop-card-info">
          <div class="shop-card-name" title="${esc(s.name)}">${esc(s.name)}</div>
          <div class="shop-card-sub">${badgePlatform(s.platform)} ${shopStatusBadge(s.status)}</div>
        </div>
        <div class="shop-card-menu">
          <button class="mini-btn" title="编辑店铺" data-act="edit-shop" data-id="${s.id}">${ICONS.edit}</button>
          <button class="mini-btn" title="删除店铺" data-act="del-shop" data-id="${s.id}">${ICONS.trash}</button>
        </div>
      </div>
      <div class="shop-stats">
        <div class="shop-stat"><b>${fmtCompact(s.sales30d)}</b><span>30 天销售额</span></div>
        <div class="shop-stat"><b>${fmtNum(s.orders30d)}</b><span>30 天订单</span></div>
        <div class="shop-stat"><b>${cnt}</b><span>商品数</span></div>
      </div>
      <div class="shop-target">
        <div class="shop-target-head"><span>月目标 ${fmtCompact(s.target30d)}</span><b>${pct}%</b></div>
        <div class="progress ${pct >= 80 ? "green" : pct >= 55 ? "" : "amber"}"><i style="width:${pct}%"></i></div>
      </div>
      <div class="shop-card-foot">
        <span>保证金/资质到期：${expireTxt}</span>
        <button class="link-btn" data-act="nav" data-route="products" data-shop="${s.id}">查看商品 ${ICONS.arrow}</button>
      </div>
      ${s.note ? `<p class="shop-note">${esc(s.note)}</p>` : ""}
    </article>`;
  }

  /* ---------------- products ---------------- */
  function renderProducts(view) {
    const q = state.ui.productQuery.trim().toLowerCase();
    const pf = state.ui.productPlatform;
    const src = state.ui.productSource;
    const shopFilter = state.ui.productShop || "all";
    const list = state.products.filter((p) => {
      if (q && !(p.title + " " + (p.category || "") + " " + ((p.source && (p.source.offerId || p.source.supplier)) || "")).toLowerCase().includes(q)) return false;
      if (src !== "all" && (p.source || {}).type !== src) return false;
      if (shopFilter !== "all" && !(p.shopIds || []).includes(shopFilter)) return false;
      if (pf !== "all") {
        const shops = (p.shopIds || []).map(shopById).filter(Boolean);
        if (!shops.some((s) => s.platform === pf)) return false;
      }
      return true;
    }).sort((a, b) => String(b.updatedAt).localeCompare(String(a.updatedAt)));

    const filterShop = shopFilter !== "all" ? shopById(shopFilter) : null;

    view.innerHTML = `
      <div class="toolbar">
        <div class="search">
          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/></svg>
          <input id="prodSearch" type="search" placeholder="搜索商品 / 货号 / 供应商…" value="${esc(state.ui.productQuery)}" />
        </div>
        <select class="select" id="prodSource">
          <option value="all">全部货源</option>
          <option value="1688" ${src === "1688" ? "selected" : ""}>1688 货源</option>
          <option value="local" ${src === "local" ? "selected" : ""}>本地商品资料</option>
        </select>
        <select class="select" id="prodPlatform">
          <option value="all">全部平台</option>
          ${Object.keys(PLATFORMS).map((k) => `<option value="${k}" ${pf === k ? "selected" : ""}>已铺 ${PLATFORMS[k].name}</option>`).join("")}
        </select>
        ${filterShop ? `<button class="btn btn-sm" data-act="clear-shop">店铺：${esc(filterShop.name)} ✕</button>` : ""}
        <span class="muted" style="font-size:12px">${list.length} / ${state.products.length} 个商品</span>
        <div class="spacer"></div>
        <button class="btn" data-act="export-csv">${ICONS.download} 导出商品</button>
        <button class="btn btn-primary" data-act="add-product">${ICONS.plus} 新增商品</button>
      </div>

      <section class="card table-card">
        <div class="table-wrap">
          <table class="tbl">
            <thead><tr>
              <th>商品</th><th>货源</th><th>成本</th><th>售价</th><th>单件毛利</th><th>库存</th><th>已发布店铺</th><th>状态</th><th></th>
            </tr></thead>
            <tbody>
              ${list.map(rowProduct).join("") || `<tr><td colspan="9"><div class="empty"><strong>没有匹配的商品</strong>试试调整筛选，或新增一个商品</div></td></tr>`}
            </tbody>
          </table>
        </div>
      </section>
      <p class="muted" style="font-size:11.5px;margin-top:12px">提示：商品的价格与库存为统一资料，各店铺可在此基础上单独调价（后续版本支持）。</p>
    `;

    $("#prodSearch").addEventListener("input", (e) => {
      state.ui.productQuery = e.target.value;
      const pos = e.target.selectionStart;
      renderProducts($("#view"));
      const el = $("#prodSearch"); el.focus(); el.setSelectionRange(pos, pos);
    });
    $("#prodSource").addEventListener("change", (e) => { state.ui.productSource = e.target.value; renderProducts($("#view")); });
    $("#prodPlatform").addEventListener("change", (e) => { state.ui.productPlatform = e.target.value; renderProducts($("#view")); });
  }

  function rowProduct(p) {
    const shops = (p.shopIds || []).map(shopById).filter(Boolean);
    const profit = num(p.price) - num(p.cost);
    const rate = num(p.price) > 0 ? Math.round((profit / num(p.price)) * 100) : 0;
    return `<tr>
      <td>
        <div class="prod-cell">
          <div class="thumb">${esc(p.emoji || "📦")}</div>
          <div style="min-width:0">
            <div class="prod-name" title="${esc(p.title)}">${esc(p.title)}</div>
            <div class="prod-sub"><span>${esc(p.category || "未分类")}</span><span>更新于 ${timeAgo(p.updatedAt)}</span></div>
          </div>
        </div>
      </td>
      <td>
        ${(p.source || {}).type === "1688"
          ? `<div style="font-size:11.5px"><span class="src-tag">1688</span></div><div class="prod-sub" style="max-width:180px"><span class="mono">${esc((p.source || {}).offerId || "—")}</span></div><div class="prod-sub"><span>${esc((p.source || {}).supplier || "")}</span></div>`
          : (p.source || {}).type === "local"
            ? `<div><span class="src-tag local">本地</span></div><div class="prod-sub" style="max-width:190px;display:block"><span>${esc((p.source || {}).note || "本地商品资料")}</span></div>`
            : `<span class="src-tag tbd">待定</span>`}
      </td>
      <td class="mono">${fmtPrice(p.cost)}</td>
      <td class="price">${fmtPrice(p.price)}</td>
      <td><span class="${profit >= 0 ? "margin-pos" : "margin-neg"}">${profit >= 0 ? "+" : ""}${fmtPrice(profit)}</span><div class="prod-sub"><span>${rate}%</span></div></td>
      <td class="mono">${num(p.stock) <= 0 ? '<span class="badge badge-red">缺货</span>' : num(p.stock) <= 15 ? `<span class="badge badge-amber">${fmtNum(p.stock)}</span>` : fmtNum(p.stock)}</td>
      <td><div class="chips">${shops.slice(0, 2).map((s) => `<span class="chip">${esc(s.name)}</span>`).join("")}${shops.length > 2 ? `<span class="chip more">+${shops.length - 2}</span>` : ""}${shops.length === 0 ? '<span class="chip more">未铺货</span>' : ""}</div></td>
      <td>${badgeStatus(p.status)}</td>
      <td>
        <div class="row-actions">
          <button class="mini-btn" title="编辑" data-act="edit-product" data-id="${p.id}">${ICONS.edit}</button>
          <button class="mini-btn" title="删除" data-act="del-product" data-id="${p.id}">${ICONS.trash}</button>
        </div>
      </td>
    </tr>`;
  }

  /* ---------------- board ---------------- */
  function renderBoard(view) {
    const filter = state.ui.boardShop;
    const cols = ["pending", "review", "active", "offline"];
    view.innerHTML = `
      <div class="board-filter">
        <select class="select" id="boardShop">
          <option value="all">全部店铺</option>
          ${state.shops.map((s) => `<option value="${s.id}" ${filter === s.id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}
        </select>
        <span class="muted" style="font-size:12px">拖动卡片到其他列即可更新状态 · 共 ${state.products.length} 个商品</span>
        <div class="spacer"></div>
        <button class="btn btn-primary btn-sm" data-act="add-product">${ICONS.plus} 新增商品</button>
      </div>
      <div class="board">
        ${cols.map((c) => {
          const items = state.products.filter((p) => {
            if (p.status !== c) return false;
            if (filter !== "all" && !(p.shopIds || []).includes(filter)) return false;
            return true;
          });
          return `<section class="kcol" data-col="${c}">
            <div class="kcol-head">
              <span class="kcol-dot" style="background:${STATUS[c].dot}"></span>
              <span class="kcol-title">${STATUS[c].label}</span>
              <span class="kcol-count">${items.length}</span>
            </div>
            <div class="kcol-body">
              ${items.map(kcard).join("")}
            </div>
            <button class="kadd" data-act="add-product" data-status="${c}">+ 添加到${STATUS[c].label}</button>
          </section>`;
        }).join("")}
      </div>
    `;

    $("#boardShop").addEventListener("change", (e) => { state.ui.boardShop = e.target.value; renderBoard($("#view")); });

    const board = $(".board", view);
    let dragging = null;
    board.addEventListener("dragstart", (e) => {
      const card = e.target.closest(".kcard");
      if (!card) return;
      dragging = card;
      card.classList.add("dragging");
      e.dataTransfer.effectAllowed = "move";
      try { e.dataTransfer.setData("text/plain", card.dataset.id); } catch (_) {}
    });
    board.addEventListener("dragend", () => {
      if (dragging) dragging.classList.remove("dragging");
      dragging = null;
      $$(".kcol", board).forEach((c) => c.classList.remove("drag-over"));
    });
    board.addEventListener("dragover", (e) => {
      const col = e.target.closest(".kcol");
      if (!col || !dragging) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = "move";
      $$(".kcol", board).forEach((c) => c.classList.toggle("drag-over", c === col));
    });
    board.addEventListener("dragleave", (e) => {
      const col = e.target.closest(".kcol");
      if (col && !col.contains(e.relatedTarget)) col.classList.remove("drag-over");
    });
    board.addEventListener("drop", (e) => {
      const col = e.target.closest(".kcol");
      if (!col || !dragging) return;
      e.preventDefault();
      const id = dragging.dataset.id;
      const p = productById(id);
      const to = col.dataset.col;
      if (p && p.status !== to) {
        const from = STATUS[p.status].label;
        p.status = to;
        p.updatedAt = nowISO();
        logActivity("product", `「${p.title}」从「${from}」移动到「${STATUS[to].label}」`);
        save();
        renderBoard($("#view"));
        toast(`已移动到「${STATUS[to].label}」`);
      }
    });
  }

  function kcard(p) {
    const shops = (p.shopIds || []).map(shopById).filter(Boolean);
    const first = shops[0];
    return `<article class="kcard" draggable="true" data-id="${p.id}" data-act="edit-product">
      <div class="kcard-top">
        <div class="kcard-title">${esc(p.title)}</div>
        <div class="thumb" style="width:28px;height:28px;border-radius:7px;font-size:13px">${esc(p.emoji || "📦")}</div>
      </div>
      <div class="kcard-meta" style="border:0;padding:0;margin-top:8px">
        <span class="kcard-src">${(p.source || {}).type === "1688" ? "1688 货源" : (p.source || {}).type === "local" ? "本地资料" : "待定"}</span>
        <span class="kcard-price">${fmtPrice(p.price)}</span>
      </div>
      <div class="kcard-meta">
        <span>${first ? esc(first.name) + (shops.length > 1 ? ` +${shops.length - 1}` : "") : '<span style="color:var(--amber)">未铺货</span>'}</span>
        <span class="mono">库存 ${fmtNum(p.stock)}</span>
      </div>
    </article>`;
  }

  /* ---------------- data ---------------- */
  function renderData(view) {
    const bytes = new Blob([JSON.stringify(state)]).size;
    const kb = (bytes / 1024).toFixed(1);
    view.innerHTML = `
      <div class="data-grid">
        <section class="card data-card">
          <div class="data-ico">${ICONS.database}</div>
          <h3>完整备份（JSON）</h3>
          <p>导出全部店铺、商品与动态，换电脑或重装浏览器后可原样恢复。建议每周备份一次。</p>
          <div class="btn-row">
            <button class="btn btn-primary" data-act="export-json">${ICONS.download} 导出备份</button>
            <button class="btn" data-act="import-json">${ICONS.upload} 恢复备份</button>
          </div>
          <input type="file" id="jsonFile" accept=".json,application/json" hidden />
          <div class="file-note">当前数据量 ${kb} KB · 存于本机 localStorage</div>
        </section>

        <section class="card data-card">
          <div class="data-ico" style="background:var(--green-soft);color:var(--green)">${ICONS.file}</div>
          <h3>商品批量导入（CSV）</h3>
          <p>用 Excel 维护商品表，一次导入。支持 1688 货号与本地商品资料两种货源；店铺列填店铺名称，多个用「/」分隔。</p>
          <div class="btn-row">
            <button class="btn btn-primary" data-act="import-csv">${ICONS.upload} 导入商品 CSV</button>
            <button class="btn" data-act="download-template">${ICONS.download} 下载模板</button>
            <button class="btn" data-act="export-csv">${ICONS.download} 导出商品</button>
          </div>
          <input type="file" id="csvFile" accept=".csv,text/csv" hidden />
          <div class="file-note">CSV 请使用 UTF-8 编码保存；模板首行为表头。</div>
        </section>

        <section class="card data-card">
          <div class="data-ico" style="background:var(--violet-soft);color:var(--violet)">${ICONS.link}</div>
          <h3>1688 货源对接</h3>
          <p>商品编码即 1688 offerId，可直接在商品表单里填写货号与供应商。后续可通过采购助手批量采集，再导入本看板。</p>
          <div class="btn-row">
            <button class="btn" data-act="download-1688">${ICONS.download} 下载 1688 货源模板</button>
            <button class="btn" data-act="add-product">${ICONS.plus} 手动录入货源</button>
          </div>
          <div class="tips" style="margin-top:14px;padding:11px 13px">
            <ol style="padding-left:16px">
              <li>货源类型选「1688」并填写 offerId、供应商、成本价</li>
              <li>售价与库存可先填参考值，上架前再按店铺调整</li>
              <li>虾皮店铺待定，币种与物流字段后续补充</li>
            </ol>
          </div>
        </section>

        <section class="card data-card">
          <div class="data-ico" style="background:var(--amber-soft);color:var(--amber)">${ICONS.refresh}</div>
          <h3>本地数据与重置</h3>
          <p>看板不联网、不上传任何数据。可以清空演示数据从零开始，或恢复内置示例重新体验。</p>
          <div class="storage-bar"><i style="width:${Math.min(100, (bytes / (5 * 1024 * 1024)) * 100).toFixed(1)}%"></i></div>
          <div class="file-note">localStorage 配额约 5 MB，当前占用 ${kb} KB（${((bytes / (5 * 1024 * 1024)) * 100).toFixed(2)}%）</div>
          <div class="btn-row" style="margin-top:16px">
            <button class="btn" data-act="reset-demo">${ICONS.refresh} 恢复示例数据</button>
            <button class="btn btn-danger" data-act="clear-all">${ICONS.trash} 清空全部数据</button>
          </div>
        </section>
        <section class="card data-card">
          <div class="data-ico" style="background:var(--violet-soft);color:var(--violet)">${ICONS.database}</div>
          <h3>服务端自动备份</h3>
          <p>店铺、商品、账号、订单写入 SQLite，并每日自动打包到 <code>data/backups/</code>，保留最近 7 份。</p>
          <div class="file-note" id="backupInfo">读取中…</div>
          <div class="btn-row" style="margin-top:12px">
            <button class="btn btn-primary" data-act="backup-now">${ICONS.download} 立即备份</button>
          </div>
        </section>
        <section class="card data-card">
          <div class="data-ico" style="background:var(--violet-soft);color:var(--violet)">${ICONS.database}</div>
          <h3>MySQL 同步</h3>
          <p>把店铺、商品、订单、售后与客服映射推到 MySQL，虚拟机/独立桌面的客服插件从库里读取，替代共享目录。</p>
          <div class="file-note" id="mysqlInfo">读取中…</div>
          <div class="btn-row" style="margin-top:12px">
            <button class="btn" data-act="mysql-check">${ICONS.refresh} 检查连接</button>
            <button class="btn btn-primary" data-act="mysql-sync">${ICONS.upload} 立即同步</button>
          </div>
        </section>
        <section class="card data-card">
          <div class="data-ico" style="background:var(--violet-soft);color:var(--violet)">${ICONS.file}</div>
          <h3>诊断包</h3>
          <p>导出脱敏诊断包：版本、授权状态、数据量、最近操作日志、服务端错误日志。不含密码、cookie、订单明细。</p>
          <div class="btn-row" style="margin-top:12px">
            <button class="btn" data-act="diagnostics">${ICONS.download} 导出诊断包</button>
          </div>
        </section>
      </div>
    `;

    const jsonFile = $("#jsonFile");
    jsonFile.addEventListener("change", (e) => {
      const f = e.target.files[0];
      if (f) importJSON(f);
      e.target.value = "";
    });
    const csvFile = $("#csvFile");
    csvFile.addEventListener("change", (e) => {
      const f = e.target.files[0];
      if (f) importCSV(f);
      e.target.value = "";
    });
    loadBackupInfo();
    loadMysqlStatus();
  }

  /* ---------------- server backup ---------------- */
  function loadBackupInfo() {
    const el = $("#backupInfo");
    if (!el) return;
    fetch("/api/backup", { headers: authHeaders() }).then((r) => r.json()).then((body) => {
      const el2 = $("#backupInfo");
      if (!el2) return;
      const d = body && body.ok ? body.data : null;
      if (!d) { el2.textContent = "暂无备份"; return; }
      const items = d.items || [];
      const latest = items[0];
      el2.innerHTML = `上次备份：${esc(d.last_date || "无")} · 共 ${items.length} 份`
        + (latest ? `<br>最新：${esc(latest.name)}（${(latest.bytes / 1024).toFixed(0)} KB，${esc(latest.mtime)}）` : "")
        + (items.length ? `<div style="margin-top:8px;display:grid;gap:6px">` + items.map((it) =>
            `<div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
              <span style="font-size:11px">${esc(it.name)} · ${(it.bytes / 1024).toFixed(0)} KB</span>
              <button class="btn" style="padding:4px 10px;font-size:11px" data-act="backup-restore" data-name="${esc(it.name)}">恢复</button>
            </div>`).join("") + `</div>` : "");
    }).catch(() => {});
  }

  async function loadMysqlStatus() {
    const el = $("#mysqlInfo");
    if (!el) return;
    try {
      const d = await api("/api/mysql/status");
      if (d && d.connected) {
        const c = d.counts || {};
        el.innerHTML = `已连接 · 商品 ${c.sp_products || 0} · 订单 ${c.sp_orders || 0} · 售后 ${c.sp_aftersales || 0}`
          + `<br>客服映射 ${c.sp_cs_mapping || 0} · 上次同步 ${esc(d.last_sync_at || "无")}`;
      } else {
        el.innerHTML = `未连接：${esc((d && d.error) || "请先配置 data/mysql.json")}`;
      }
    } catch (e) {
      el.textContent = "读取失败：" + e.message;
    }
  }

  async function syncMysql() {
    toast("正在同步到 MySQL…");
    try {
      const d = await api("/api/mysql/sync", { method: "POST", body: "{}" });
      toast("同步完成");
      const c = d.counts || {};
      const el = $("#mysqlInfo");
      if (el) el.innerHTML = `同步成功 ${esc(d.at || "")} · 商品 ${c.products || 0} · 订单 ${c.orders || 0} · 映射 ${c.mapping || 0}`;
    } catch (e) {
      toast("同步失败：" + e.message);
      loadMysqlStatus();
    }
  }

  async function backupNow() {
    try {
      await api("/api/backup", { method: "POST", body: "{}" });
      toast("备份完成");
      loadBackupInfo();
    } catch (e) {
      toast("备份失败：" + e.message);
    }
  }

  async function restoreBackup(name) {
    if (!confirm("恢复备份会覆盖服务端的店铺/商品/账号/订单数据，确定恢复 " + name + "？")) return;
    try {
      await api("/api/backup/restore", { method: "POST", body: JSON.stringify({ name }) });
      toast("已恢复，刷新页面生效");
      setTimeout(() => location.reload(), 800);
    } catch (e) {
      toast("恢复失败：" + e.message);
    }
  }

  async function exportDiagnostics() {
    try {
      const d = await api("/api/diagnostics", { method: "POST", body: "{}" });
      const res = await fetch("/api/diagnostics/download?name=" + encodeURIComponent(d.name), {
        headers: authHeaders()
      });
      if (!res.ok) throw new Error("下载失败 HTTP " + res.status);
      const blob = await res.blob();
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = d.name;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 3000);
      toast("诊断包已导出");
    } catch (e) {
      toast("导出失败：" + e.message);
    }
  }

  /* ---------------- shop form ---------------- */
  function openShopForm(shop) {
    const editing = !!shop;
    const s = shop || {
      name: "", platform: "pdd", status: "正常", sales30d: 0, orders30d: 0,
      pendingShip: 0, afterSale: 0, rating: "", target30d: 50000, expireAt: "", note: ""
    };
    openModal({
      title: editing ? "编辑店铺" : "新增店铺",
      sub: editing ? "更新店铺资料与经营目标" : "把新店铺接入统一看板",
      body: `<form id="shopForm" class="form-grid">
        <div class="field full">
          <label>店铺名称 <em>*</em></label>
          <input name="name" required maxlength="40" value="${esc(s.name)}" placeholder="例如：神思喵袜铺" />
        </div>
        <div class="field full">
          <label>所属平台</label>
          <div class="platform-pick" id="pfPick">
            ${Object.keys(PLATFORMS).map((k) => `<button type="button" class="platform-opt ${s.platform === k ? "sel" : ""}" data-pf="${k}"><b>${PLATFORMS[k].short}</b>${PLATFORMS[k].name}</button>`).join("")}
          </div>
          <input type="hidden" name="platform" value="${esc(s.platform)}" />
        </div>
        <div class="field">
          <label>店铺状态</label>
          <select name="status">${SHOP_STATUS.map((x) => `<option ${s.status === x ? "selected" : ""}>${x}</option>`).join("")}</select>
        </div>
        <div class="field">
          <label>体验分 / 评分</label>
          <input name="rating" type="number" step="0.01" min="0" max="5" value="${s.rating == null ? "" : esc(s.rating)}" placeholder="4.80" />
        </div>
        <div class="field">
          <label>30 天销售额（元）</label>
          <input name="sales30d" type="number" min="0" step="1" value="${num(s.sales30d)}" />
        </div>
        <div class="field">
          <label>30 天订单量</label>
          <input name="orders30d" type="number" min="0" step="1" value="${num(s.orders30d)}" />
        </div>
        <div class="field">
          <label>待发货</label>
          <input name="pendingShip" type="number" min="0" step="1" value="${num(s.pendingShip)}" />
        </div>
        <div class="field">
          <label>售后待处理</label>
          <input name="afterSale" type="number" min="0" step="1" value="${num(s.afterSale)}" />
        </div>
        <div class="field">
          <label>月销售目标（元）</label>
          <input name="target30d" type="number" min="0" step="1" value="${num(s.target30d)}" />
        </div>
        <div class="field">
          <label>保证金 / 资质到期日</label>
          <input name="expireAt" type="date" value="${esc(s.expireAt || "")}" />
        </div>
        <div class="field full">
          <label>备注</label>
          <textarea name="note" maxlength="160" placeholder="经营重点、注意事项…">${esc(s.note || "")}</textarea>
        </div>
      </form>`,
      foot: `<button class="btn" data-act="modal-close">取消</button><button class="btn btn-primary" id="shopSave">${editing ? "保存修改" : "创建店铺"}</button>`,
      onMount(root) {
        $("#pfPick", root).addEventListener("click", (e) => {
          const btn = e.target.closest("[data-pf]");
          if (!btn) return;
          $$(".platform-opt", root).forEach((b) => b.classList.toggle("sel", b === btn));
          $('input[name="platform"]', root).value = btn.dataset.pf;
        });
        $("#shopSave", root).addEventListener("click", () => {
          const form = $("#shopForm", root);
          if (!form.reportValidity()) return;
          const fd = new FormData(form);
          const data = {
            name: String(fd.get("name") || "").trim(),
            platform: String(fd.get("platform") || "pdd"),
            status: String(fd.get("status") || "正常"),
            sales30d: num(fd.get("sales30d")),
            orders30d: int(fd.get("orders30d")),
            pendingShip: int(fd.get("pendingShip")),
            afterSale: int(fd.get("afterSale")),
            rating: fd.get("rating") === "" ? null : num(fd.get("rating")),
            target30d: num(fd.get("target30d")),
            expireAt: String(fd.get("expireAt") || ""),
            note: String(fd.get("note") || "").trim()
          };
          if (!data.name) { toast("请填写店铺名称"); return; }
          if (editing) {
            Object.assign(shop, data);
            logActivity("shop", `更新店铺「${data.name}」的资料`);
            toast("店铺已更新");
          } else {
            state.shops.push(Object.assign({ id: uid("shop"), createdAt: nowISO() }, data));
            logActivity("shop", `新增店铺「${data.name}」（${PLATFORMS[data.platform].name}）`);
            toast("店铺已创建");
          }
          save(); closeModal(); render();
        });
      }
    });
  }

  /* ---------------- product form ---------------- */
  function openProductForm(product, presetStatus) {
    const editing = !!product;
    const p = product || {
      title: "", emoji: "📦", category: "", source: { type: "1688" },
      cost: 0, price: 0, stock: 0, status: presetStatus || "pending", shopIds: []
    };
    const src = p.source || { type: "1688" };
    openModal({
      wide: true,
      title: editing ? "编辑商品" : "新增商品",
      sub: "商品资料统一维护，发布到多个店铺时共用价格与库存",
      body: `<form id="prodForm" class="form-grid">
        <div class="field full">
          <label>商品标题 <em>*</em></label>
          <input name="title" required maxlength="80" value="${esc(p.title)}" placeholder="例如：日系薄款连裤袜 20D 防勾丝 10 双装" />
        </div>
        <div class="field">
          <label>分类</label>
          <input name="category" maxlength="20" value="${esc(p.category || "")}" placeholder="丝袜 / 情趣内衣 / 打底裤…" />
        </div>
        <div class="field">
          <label>图标（emoji）</label>
          <input name="emoji" maxlength="4" value="${esc(p.emoji || "📦")}" placeholder="🧦" />
        </div>
        <div class="field full">
          <label>货源类型</label>
          <select name="sourceType" id="srcType">
            <option value="1688" ${src.type === "1688" ? "selected" : ""}>1688 货源</option>
            <option value="local" ${src.type === "local" ? "selected" : ""}>本地商品资料</option>
          </select>
        </div>
        <div class="field" id="offerField">
          <label>1688 货号（offerId）</label>
          <input name="offerId" value="${esc(src.offerId || "")}" placeholder="728419305612" />
        </div>
        <div class="field" id="supplierField">
          <label>供应商</label>
          <input name="supplier" value="${esc(src.supplier || "")}" placeholder="诸暨市柔丝袜业" />
        </div>
        <div class="field full" id="localField" style="display:none">
          <label>本地资料说明</label>
          <input name="localNote" value="${esc(src.note || "")}" placeholder="例如：本地档口实拍图 / 商品资料.xlsx 第 12 行" />
        </div>
        <div class="field">
          <label>成本价（元）</label>
          <input name="cost" type="number" min="0" step="0.01" value="${num(p.cost)}" />
        </div>
        <div class="field">
          <label>售价（元）</label>
          <input name="price" type="number" min="0" step="0.01" value="${num(p.price)}" />
        </div>
        <div class="field">
          <label>库存</label>
          <input name="stock" type="number" min="0" step="1" value="${num(p.stock)}" />
        </div>
        <div class="field">
          <label>状态</label>
          <select name="status">
            ${Object.keys(STATUS).map((k) => `<option value="${k}" ${p.status === k ? "selected" : ""}>${STATUS[k].label}</option>`).join("")}
          </select>
        </div>
        <div class="field full">
          <label>发布到店铺</label>
          <div class="shop-pick">
            ${state.shops.map((s) => `<label><input type="checkbox" name="shops" value="${s.id}" ${(p.shopIds || []).includes(s.id) ? "checked" : ""}/>${esc(s.name)}</label>`).join("") || '<span class="muted" style="font-size:12px">还没有店铺，可先去「店铺」页新增</span>'}
          </div>
          <span class="hint">勾选后该商品会出现在对应店铺的商品列表中</span>
        </div>
      </form>`,
      foot: `<button class="btn" data-act="modal-close">取消</button><button class="btn btn-primary" id="prodSave">${editing ? "保存修改" : "创建商品"}</button>`,
      onMount(root) {
        const syncSrc = () => {
          const t = $("#srcType", root).value;
          $("#offerField", root).style.display = t === "1688" ? "" : "none";
          $("#supplierField", root).style.display = t === "1688" ? "" : "none";
          $("#localField", root).style.display = t === "local" ? "" : "none";
        };
        $("#srcType", root).addEventListener("change", syncSrc);
        syncSrc();
        $("#prodSave", root).addEventListener("click", () => {
          const form = $("#prodForm", root);
          if (!form.reportValidity()) return;
          const fd = new FormData(form);
          const type = String(fd.get("sourceType"));
          const source = type === "1688"
            ? { type, offerId: String(fd.get("offerId") || "").trim(), supplier: String(fd.get("supplier") || "").trim() }
            : { type, note: String(fd.get("localNote") || "").trim() };
          const shopIds = fd.getAll("shops").map(String);
          const data = {
            title: String(fd.get("title") || "").trim(),
            category: String(fd.get("category") || "").trim(),
            emoji: String(fd.get("emoji") || "📦").trim() || "📦",
            source, cost: num(fd.get("cost")), price: num(fd.get("price")),
            stock: int(fd.get("stock")), status: String(fd.get("status") || "pending"),
            shopIds, updatedAt: nowISO()
          };
          if (!data.title) { toast("请填写商品标题"); return; }
          if (editing) {
            Object.assign(product, data);
            logActivity("product", `更新商品「${data.title}」`);
            toast("商品已更新");
          } else {
            state.products.push(Object.assign({ id: uid("p") }, data));
            logActivity("product", `新增商品「${data.title}」（${type === "1688" ? "1688 货源" : "本地资料"}）`);
            toast("商品已创建");
          }
          save(); closeModal(); render();
        });
      }
    });
  }

  /* ---------------- modal ---------------- */
  function openModal(opts) {
    const root = $("#modalRoot");
    root.innerHTML = `
      <div class="overlay" data-overlay>
        <div class="modal" style="${opts.wide ? "width:600px" : ""}" role="dialog">
          <div class="modal-head">
            <div><h3>${esc(opts.title)}</h3>${opts.sub ? `<p>${esc(opts.sub)}</p>` : ""}</div>
            <button class="x-btn" data-act="modal-close" aria-label="关闭">${ICONS.close}</button>
          </div>
          <div class="modal-body">${opts.body || ""}</div>
          ${opts.foot ? `<div class="modal-foot">${opts.foot}</div>` : ""}
        </div>
      </div>`;
    document.body.style.overflow = "hidden";
    const overlay = $(".overlay", root);
    overlay.addEventListener("click", (e) => {
      if (e.target === overlay) closeModal();
    });
    if (opts.onMount) opts.onMount(root);
  }

  function closeModal() {
    $("#modalRoot").innerHTML = "";
    document.body.style.overflow = "";
  }

  function confirmDialog(title, desc, okText, danger) {
    return new Promise((resolve) => {
      openModal({
        title,
        sub: "",
        body: `<p style="font-size:12.5px;color:var(--muted);line-height:1.75;margin:2px 0 12px">${esc(desc)}</p>`,
        foot: `<button class="btn" data-act="modal-close">取消</button><button class="btn ${danger ? "btn-danger" : "btn-primary"}" id="confirmOk">${esc(okText || "确定")}</button>`,
        onMount(root) {
          $("#confirmOk", root).addEventListener("click", () => { closeModal(); resolve(true); });
          root.querySelector(".overlay").addEventListener("click", (e) => {
            if (e.target.classList.contains("overlay")) { closeModal(); resolve(false); }
          });
        }
      });
    });
  }

  /* ---------------- toast ---------------- */
  function toast(msg) {
    const root = $("#toastRoot");
    const el = document.createElement("div");
    el.className = "toast";
    el.innerHTML = `<span class="tick">${ICONS.check}</span><span></span>`;
    el.lastElementChild.textContent = msg;
    root.appendChild(el);
    setTimeout(() => {
      el.classList.add("out");
      setTimeout(() => el.remove(), 220);
    }, 2400);
  }

  /* ---------------- import / export ---------------- */
  function download(filename, text, mime) {
    const blob = new Blob([text], { type: mime || "application/json;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 400);
  }

  function stamp() {
    const d = new Date();
    return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`;
  }

  function exportJSON() {
    const data = { version: 1, exportedAt: nowISO(), shops: state.shops, products: state.products, trend: state.trend, activities: state.activities };
    download(`店脉备份-${stamp()}.json`, JSON.stringify(data, null, 2));
    toast("备份已导出");
  }

  function importJSON(file) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const data = JSON.parse(String(reader.result));
        if (!data || !Array.isArray(data.shops) || !Array.isArray(data.products)) throw new Error("文件结构不正确");
        confirmDialog("恢复这份备份？", `将覆盖当前 ${state.shops.length} 家店铺、${state.products.length} 个商品（备份含 ${data.shops.length} 家店 / ${data.products.length} 个商品）。建议先导出一份当前数据。`, "覆盖并恢复", true).then((ok) => {
          if (!ok) return;
          state.shops = data.shops;
          state.products = data.products;
          state.trend = Array.isArray(data.trend) && data.trend.length ? data.trend : state.trend;
          state.activities = Array.isArray(data.activities) ? data.activities : [];
          logActivity("data", `从备份恢复数据（${data.shops.length} 店 / ${data.products.length} 商品）`);
          save(); render(); toast("备份已恢复");
        });
      } catch (err) {
        toast("导入失败：" + err.message);
      }
    };
    reader.readAsText(file, "utf-8");
  }

  const CSV_HEAD = ["商品标题", "分类", "图标", "货源类型", "1688货号", "供应商", "本地资料说明", "成本价", "售价", "库存", "状态", "店铺", "备注"];

  function exportCSV() {
    const rows = [CSV_HEAD];
    state.products.forEach((p) => {
      const src = p.source || {};
      const shops = (p.shopIds || []).map((id) => (shopById(id) || {}).name).filter(Boolean).join("/");
      rows.push([
        p.title, p.category || "", p.emoji || "", src.type === "1688" ? "1688" : "local",
        src.offerId || "", src.supplier || "", src.note || "",
        num(p.cost), num(p.price), num(p.stock), (STATUS[p.status] || STATUS.pending).label, shops, ""
      ]);
    });
    const csv = rows.map((r) => r.map(csvCell).join(",")).join("\r\n");
    download(`商品清单-${stamp()}.csv`, "\uFEFF" + csv, "text/csv;charset=utf-8");
    toast("商品 CSV 已导出");
  }

  function csvCell(v) {
    const s = String(v == null ? "" : v);
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }

  function downloadTemplate() {
    const rows = [CSV_HEAD, ["日系薄款连裤袜 20D", "丝袜", "🧦", "1688", "728419305612", "诸暨市柔丝袜业", "", 6.8, 19.9, 500, "在售", "神思喵袜铺/神思喵袜铺·抖店", ""], ["复古格纹百褶裙", "裙装", "👗", "local", "", "", "本地档口实拍图", 28, 89, 60, "待上架", "", "示例行，导入前可删除"]];
    const csv = rows.map((r) => r.map(csvCell).join(",")).join("\r\n");
    download("商品导入模板.csv", "\uFEFF" + csv, "text/csv;charset=utf-8");
    toast("模板已下载");
  }

  function download1688() {
    const rows = [
      ["商品标题", "1688货号", "供应商", "成本价", "建议售价", "库存", "分类"],
      ["日系薄款连裤袜 20D", "728419305612", "诸暨市柔丝袜业", 6.8, 19.9, 500, "丝袜"],
      ["法式蕾丝情趣内衣套装", "701238445590", "汕头魅影内衣", 22, 69, 200, "情趣内衣"]
    ];
    const csv = rows.map((r) => r.map(csvCell).join(",")).join("\r\n");
    download("1688货源导入模板.csv", "\uFEFF" + csv, "text/csv;charset=utf-8");
    toast("1688 货源模板已下载");
  }

  function parseCSV(text) {
    const rows = [];
    let row = [], cell = "", inQ = false;
    const src = String(text).replace(/^\uFEFF/, "");
    for (let i = 0; i < src.length; i++) {
      const c = src[i];
      if (inQ) {
        if (c === '"') {
          if (src[i + 1] === '"') { cell += '"'; i++; } else inQ = false;
        } else cell += c;
      } else if (c === '"') inQ = true;
      else if (c === ",") { row.push(cell); cell = ""; }
      else if (c === "\n") { row.push(cell); rows.push(row); row = []; cell = ""; }
      else if (c !== "\r") cell += c;
    }
    if (cell !== "" || row.length) { row.push(cell); rows.push(row); }
    return rows.filter((r) => r.some((x) => String(x).trim() !== ""));
  }

  function importCSV(file) {
    const reader = new FileReader();
    reader.onload = () => {
      try {
        const rows = parseCSV(String(reader.result));
        if (rows.length < 2) throw new Error("文件没有数据行");
        const head = rows[0].map((h) => String(h).trim());
        const idx = (name) => head.indexOf(name);
        const col = (row, name, fallback) => {
          const i = idx(name);
          return i >= 0 ? String(row[i] == null ? "" : row[i]).trim() : (fallback || "");
        };
        if (idx("商品标题") < 0) throw new Error("缺少「商品标题」列，请使用模板表头");

        const statusMap = { "待上架": "pending", "审核中": "review", "在售": "active", "已下架": "offline" };
        const shopByName = {};
        state.shops.forEach((s) => { shopByName[s.name.trim()] = s.id; });

        let added = 0, skipped = 0;
        rows.slice(1).forEach((r) => {
          const title = col(r, "商品标题");
          if (!title) { skipped++; return; }
          const typeRaw = col(r, "货源类型").toLowerCase();
          const type = typeRaw.includes("local") || typeRaw.includes("本地") ? "local" : "1688";
          const source = type === "1688"
            ? { type, offerId: col(r, "1688货号"), supplier: col(r, "供应商") }
            : { type, note: col(r, "本地资料说明") || "本地商品资料" };
          const shopNames = col(r, "店铺").split(/[\/、,，;；]/).map((x) => x.trim()).filter(Boolean);
          const shopIds = shopNames.map((n) => shopByName[n]).filter(Boolean);
          state.products.push({
            id: uid("p"), title, category: col(r, "分类"), emoji: col(r, "图标") || "📦",
            source, cost: num(col(r, "成本价")), price: num(col(r, "售价")), stock: int(col(r, "库存")),
            status: statusMap[col(r, "状态")] || "pending", shopIds, updatedAt: nowISO()
          });
          added++;
        });
        if (!added) throw new Error("没有可导入的有效行");
        logActivity("data", `从 CSV 导入 ${added} 个商品`);
        save(); render();
        toast(`已导入 ${added} 个商品${skipped ? `，跳过 ${skipped} 行` : ""}`);
      } catch (err) {
        toast("导入失败：" + err.message);
      }
    };
    reader.readAsText(file, "utf-8");
  }

  function clearAll() {
    confirmDialog("清空全部数据？", "所有店铺、商品与动态都会被删除，且无法撤销。建议先「导出备份」。", "清空数据", true).then((ok) => {
      if (!ok) return;
      state.shops = [];
      state.products = [];
      state.activities = [];
      state.trend = state.trend.map((d) => ({ label: d.label, value: 0 }));
      save(); render(); toast("已清空，可从零开始录入");
    });
  }

  function resetDemo() {
    confirmDialog("恢复示例数据？", "当前数据会被演示数据覆盖，建议先导出备份。", "恢复示例", true).then((ok) => {
      if (!ok) return;
      const ui = state.ui;
      state = seedState();
      state.ui = ui;
      save(); render(); toast("已恢复示例数据");
    });
  }

  function showAllAlerts() {
    const alerts = buildAlerts();
    openModal({
      wide: true,
      title: "待处理提醒",
      sub: `${alerts.length} 项 · 按紧急程度排序`,
      body: `<div class="list-card" style="padding:0">${alerts.map(alertRow).join("") || '<div class="empty"><strong>暂无待处理事项</strong>一切正常</div>'}</div>`,
      foot: `<button class="btn" data-act="modal-close">关闭</button>`
    });
  }

  /* ---------------- events ---------------- */
  document.addEventListener("click", (e) => {
    const nav = e.target.closest(".nav-item");
    if (nav) { navigate(nav.dataset.route); return; }

    const el = e.target.closest("[data-act]");
    if (!el) return;
    const act = el.dataset.act;
    const id = el.dataset.id;

    switch (act) {
      case "nav": {
        if (el.dataset.shop) {
          state.ui.productShop = el.dataset.shop;
          state.ui.productQuery = "";
          state.ui.productSource = "all";
          state.ui.productPlatform = "all";
        }
        navigate(el.dataset.route);
        break;
      }
      case "add-shop": openShopForm(null); break;
      case "sync-all": runSync(null); break;
      case "sync-account": runSync(el.dataset.id); break;
      case "add-account": openAccountForm(null); break;
      case "open-import": openImportModal(el.dataset.id || null); break;
      case "edit-account": {
        const acc = ((syncStore.status && syncStore.status.accounts) || []).find((a) => a.id === id);
        if (acc) openAccountForm(acc);
        break;
      }
      case "del-account": deleteAccount(id); break;
      case "sync-tab":
        syncStore.ui.tab = el.dataset.tab;
        syncStore.ui.status = "all";
        renderOrders($("#view"));
        break;
      case "sync-refresh":
        syncStore.loaded = false;
        refreshSync(true);
        break;
      case "sync-reload":
        syncStore.offline = false;
        syncStore.loaded = false;
        refreshSync(true);
        break;
      case "sync-clear": clearSyncData(); break;
      case "int-refresh":
        integrationStore.data = null;
        loadIntegrations(true);
        break;
      case "int-qr": runIntegration("qr_login", { timeout: 180 }); break;
      case "int-sync": runIntegration("sync_orders"); break;
      case "int-send": {
        const input = $("#wxTestText");
        runIntegration("wechat_send", { text: input ? input.value : "店脉客户端已启动" });
        break;
      }
      case "lic-refresh":
        licenseStore.data = null;
        loadLicense(true);
        break;
      case "lic-copy": {
        const mid = licenseStore.data && licenseStore.data.machine;
        if (mid) {
          navigator.clipboard.writeText(mid).then(() => toast("机器码已复制")).catch(() => toast(mid));
        }
        break;
      }
      case "lic-activate": activateLicense(); break;
      case "check-update": checkUpdate(); break;
      case "report-days": loadReport(Number(el.dataset.days || 30), true); break;
      case "report-refresh": loadReport(reportStore.days, true); break;
      case "report-export": exportReportCsv(); break;
      case "mkt-days": loadMarketing(Number(el.dataset.days || 30), true); break;
      case "mkt-refresh": loadMarketing(marketingStore.days, true); break;
      case "mkt-add": addAdSpend(); break;
      case "mkt-del":
        if (confirm("删除这笔推广花费？")) {
          api("/api/marketing", { method: "POST", body: JSON.stringify({ action: "delete", id: el.dataset.id }) })
            .then(() => { marketingStore.data = null; loadMarketing(marketingStore.days, true); toast("已删除"); })
            .catch((e) => toast("删除失败：" + e.message));
        }
        break;
      case "inv-search":
        inventoryStore.q = ($("#invSearch") || {}).value || "";
        inventoryStore.data = null;
        loadInventory(true);
        break;
      case "inv-low":
        inventoryStore.low = !inventoryStore.low;
        inventoryStore.data = null;
        loadInventory(true);
        break;
      case "inv-refresh":
        inventoryStore.data = null;
        loadInventory(true);
        break;
      case "inv-adjust": {
        const id = el.dataset.id;
        let delta = Number(el.dataset.delta || 0);
        let reason = "手动调整";
        if (!delta) {
          const input = prompt("调整数量（正数入库，负数出库）", "10");
          if (input === null) break;
          delta = Number(input);
          if (!delta) { toast("数量不能为 0"); break; }
          reason = prompt("调整原因", "盘点调整") || "盘点调整";
        }
        adjustStock(id, delta, reason);
        break;
      }
      case "purchase-tab":
        purchaseStore.tab = el.dataset.tab || "orders";
        render();
        break;
      case "purchase-refresh":
        purchaseStore.suppliers = null;
        purchaseStore.purchases = null;
        loadPurchases(true);
        break;
      case "sup-add": saveSupplier(); break;
      case "sup-del":
        if (confirm("删除该供应商？")) {
          api("/api/suppliers", { method: "POST", body: JSON.stringify({ action: "delete", id: el.dataset.id }) })
            .then(() => { purchaseStore.suppliers = null; loadPurchases(true); toast("已删除"); })
            .catch((e) => toast("删除失败：" + e.message));
        }
        break;
      case "po-add-item": addPoItem(); break;
      case "po-del-item":
        purchaseStore.draft.splice(Number(el.dataset.index), 1);
        render();
        break;
      case "po-create": createPurchase(); break;
      case "po-status": setPurchaseStatus(el.dataset.id, el.dataset.status); break;
      case "po-del":
        if (confirm("删除该采购单？已入库的库存不会回滚。")) {
          api("/api/purchases", { method: "POST", body: JSON.stringify({ action: "delete", id: el.dataset.id }) })
            .then(() => { purchaseStore.purchases = null; loadPurchases(true); toast("已删除"); })
            .catch((e) => toast("删除失败：" + e.message));
        }
        break;
      case "ticket-filter":
        ticketStore.status = el.dataset.status || "";
        ticketStore.data = null;
        loadTickets(true);
        break;
      case "ticket-search":
        ticketStore.q = ($("#ticketSearch") || {}).value || "";
        ticketStore.data = null;
        loadTickets(true);
        break;
      case "ticket-refresh":
        ticketStore.data = null;
        loadTickets(true);
        break;
      case "ticket-update": {
        const key = el.dataset.key;
        const status = prompt("工单状态：待处理 / 处理中 / 已解决 / 已关闭", el.dataset.status || "处理中");
        if (!status) break;
        if (!["待处理", "处理中", "已解决", "已关闭"].includes(status)) { toast("状态不合法"); break; }
        const assignee = prompt("负责人", el.dataset.assignee || "");
        const note = prompt("备注", el.dataset.note || "");
        updateTicket(key, status, assignee || "", note || "");
        break;
      }
      case "update-download": downloadUpdate(); break;
      case "update-apply": applyUpdate(el.dataset.path || ""); break;
      case "do-login": {
        const u = ($("#loginUser") || {}).value || "";
        const p = ($("#loginPass") || {}).value || "";
        loginUser(u, p).catch((e) => toast("登录失败：" + e.message));
        break;
      }
      case "team-logout": logoutUser(); break;
      case "team-add": teamAdd(); break;
      case "team-del": teamDelete(el.dataset.id || ""); break;
      case "team-toggle-auth": teamToggleAuth(); break;
      case "team-pass": changeMyPassword(); break;
      case "edit-shop": { const s = shopById(id); if (s) openShopForm(s); break; }
      case "del-shop": {
        const s = shopById(id);
        if (!s) break;
        confirmDialog(`删除「${s.name}」？`, "店铺会被移除，已关联该店铺的商品会解除关联，但商品本身仍保留在商品库。", "删除店铺", true).then((ok) => {
          if (!ok) return;
          state.shops = state.shops.filter((x) => x.id !== id);
          state.products.forEach((p) => { p.shopIds = (p.shopIds || []).filter((sid) => sid !== id); });
          if (state.ui.productShop === id) state.ui.productShop = "all";
          if (state.ui.boardShop === id) state.ui.boardShop = "all";
          logActivity("shop", `删除店铺「${s.name}」`);
          save(); render(); toast("店铺已删除");
        });
        break;
      }
      case "add-product": openProductForm(null, el.dataset.status); break;
      case "edit-product": {
        if (el.classList.contains("kcard") && el.dataset.dragged === "1") { el.dataset.dragged = "0"; break; }
        const p = productById(id); if (p) openProductForm(p);
        break;
      }
      case "del-product": {
        const p = productById(id);
        if (!p) break;
        confirmDialog(`删除「${p.title}」？`, "商品会从商品库和所有店铺中移除，此操作无法撤销。", "删除商品", true).then((ok) => {
          if (!ok) return;
          state.products = state.products.filter((x) => x.id !== id);
          logActivity("product", `删除商品「${p.title}」`);
          save(); render(); toast("商品已删除");
        });
        break;
      }
      case "clear-shop":
        state.ui.productShop = "all"; render(); break;
      case "modal-close": closeModal(); break;
      case "all-alerts": showAllAlerts(); break;
      case "export-json": exportJSON(); break;
      case "mysql-check": loadMysqlStatus(); break;
      case "mysql-sync": syncMysql(); break;
      case "backup-now": backupNow(); break;
      case "diagnostics": exportDiagnostics(); break;
      case "backup-restore": restoreBackup(el.dataset.name || ""); break;
      case "import-json": $("#jsonFile") && $("#jsonFile").click(); break;
      case "export-csv": exportCSV(); break;
      case "import-csv": $("#csvFile") && $("#csvFile").click(); break;
      case "download-template": downloadTemplate(); break;
      case "download-1688": download1688(); break;
      case "reset-demo": resetDemo(); break;
      case "clear-all": clearAll(); break;
      default: break;
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && $("#modalRoot").innerHTML) closeModal();
  });

  $("#globalSearch").addEventListener("input", (e) => {
    const q = e.target.value;
    state.ui.productQuery = q;
    if (q.trim()) {
      state.ui.productShop = "all";
      if (currentRoute() !== "products") location.hash = "#/products";
      else renderProducts($("#view"));
    }
  });

  $("#globalSearch").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      if (currentRoute() !== "products") location.hash = "#/products";
      else renderProducts($("#view"));
    }
  });

  $("#alertBtn").addEventListener("click", showAllAlerts);

  window.addEventListener("hashchange", render);

  function mergeServerProducts() {
    fetch("/api/products", { headers: authHeaders() }).then((r) => r.json()).then((body) => {
      const items = body && body.ok ? body.data : [];
      if (!Array.isArray(items) || !items.length) return;
      const seen = new Set(state.products.map((p) => p.source && p.source.offerId).filter(Boolean));
      let added = 0;
      items.forEach((p) => {
        if (!p || !p.id || !p.source || !p.source.offerId) return;
        if (seen.has(p.source.offerId)) return;
        seen.add(p.source.offerId);
        state.products.push(p);
        added++;
      });
      if (added) {
        logActivity("product", `从共享商品库同步 ${added} 个商品`);
        save();
        render();
      }
    }).catch(() => {});
  }

  function mergeServerShops() {
    fetch("/api/shops", { headers: authHeaders() }).then((r) => r.json()).then((body) => {
      const items = body && body.ok ? body.data : [];
      if (!Array.isArray(items) || !items.length) return;
      const seen = new Set(state.shops.map((s) => s.id));
      let added = 0;
      items.forEach((s) => {
        if (!s || !s.id || !s.name) return;
        if (seen.has(s.id)) return;
        seen.add(s.id);
        state.shops.push(s);
        added++;
      });
      if (added) {
        logActivity("shop", `从共享店铺库同步 ${added} 家店铺`);
        save();
        render();
      }
    }).catch(() => {});
  }

  /* ---------------- boot ---------------- */
  state = load();
  if (!location.hash) history.replaceState(null, "", "#/overview");
  render();
  loadAuth();
  mergeServerProducts();
  mergeServerShops();
})();

