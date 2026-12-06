(() => {
  'use strict';

  const $ = id => document.getElementById(id);
  const state = {
    me: null, csrf: '', route: '/dashboard', routeToken: 0,
    connection: null, tenantOptions: [], customers: [], production: null
  };
  const TENANT_SORT_LABELS = { '': '名前順', name: '名前順', name_desc: '名前（逆順）', licenses: 'ライセンスが多い順', licenses_asc: 'ライセンスが少ない順', expiring: '期限間近が多い順', expiring_asc: '期限間近が少ない順', unpaid: '未払い額が高い順', unpaid_asc: '未払い額が低い順' };
  const LICENSE_SORT_LABELS = { '': 'ID順', id_asc: 'ID（古い順）', expires_asc: '期限が近い順', expires_desc: '期限が遠い順', sessions: '接続中が多い順', sessions_asc: '接続中が少ない順', recent: '新しい順', recent_asc: '古い順', tenant: '契約先順' };
  const INVOICE_SORT_LABELS = { '': '対象月順', period_asc: '対象月（古い順）', due_asc: '支払期限が近い順', due_desc: '支払期限が遠い順', amount_desc: '金額が高い順', amount_asc: '金額が低い順', customer: '契約先順' };
  const STATE_LABELS = { active: '有効', paused: '停止', expired: '期限切れ', expiring: '期限間近', revoked: '失効' };
  const STATE_CLASS = { active: 'rank-S', paused: 'rank-C', expired: 'rank-C', expiring: 'rank-B', revoked: 'rank-C' };
  const INVOICE_LABELS = { draft: '下書き', issued: '発行済み', paid: '入金済み', void: '無効' };
  const INVOICE_CLASS = { draft: 'rank-C', issued: 'rank-B', paid: 'rank-S', void: 'rank-C' };
  const CANCEL_LABELS = { scheduled: '解約予定', done: '解約済み', withdrawn: '撤回' };
  const CANCEL_CLASS = { scheduled: 'rank-B', done: 'rank-C', withdrawn: 'rank-C' };
  const STRIPE_LABELS = { creating: '作成中', open: '未払い', completed: '決済済み', failed: '失敗', expired: '期限切れ', skipped: '対象外' };
  const STRIPE_CLASS = { completed: 'rank-S', open: 'rank-B', creating: 'rank-B', failed: 'rank-C', expired: 'rank-C', skipped: 'rank-C' };
  const MISMATCH_LABELS = { paid_elsewhere: 'Stripeは決済済み / 請求書は未入金', unpaid_elsewhere: 'Stripeは未決済 / 請求書は入金済み' };

  const ICONS = {
    dashboard: 'M4 13h6V4H4v9Zm0 7h6v-5H4v5Zm10 0h6v-9h-6v9Zm0-16v5h6V4h-6Z',
    building: 'M4 21V4a1 1 0 0 1 1-1h9a1 1 0 0 1 1 1v4h4a1 1 0 0 1 1 1v12h-6v-4H9v4H4Zm3-4h2v-2H7v2Zm0-4h2v-2H7v2Zm0-4h2V7H7v2Zm5 4h2v-2h-2v2Zm0-4h2V7h-2v2Zm6 8h-1v-2h1v2Zm0-4h-1v-2h1v2Z',
    key: 'M14 2a6 6 0 0 0-5.66 8H3v4h2v2h2v2h4v-4h1.34A6 6 0 1 0 14 2Zm2.5 4.5a1.5 1.5 0 1 1 0 3 1.5 1.5 0 0 1 0-3Z',
    chart: 'M4 19h16v2H4v-2Zm2-2h3V9H6v8Zm5 0h3V5h-3v12Zm5 0h3v-5h-3v5Z',
    invoice: 'M6 2h12a1 1 0 0 1 1 1v19l-3-2-2 2-2-2-2 2-2-2-3 2V3a1 1 0 0 1 1-1Zm1 4v2h10V6H7Zm0 4v2h10v-2H7Zm0 4v2h6v-2H7Z',
    clock: 'M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm0 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16Zm1-13h-2v6l5 3 1-1.7-4-2.3V7Z',
    search: 'M10 18a8 8 0 1 1 0-16 8 8 0 0 1 0 16Zm0-14a6 6 0 1 0 0 12 6 6 0 0 0 0-12Zm6.32 12.9 1.42-1.42 4.24 4.24-1.42 1.42-4.24-4.24Z',
    sync: 'M12 4V1L8 5l4 4V6a6 6 0 0 1 5.2 9l1.5 1.5A8 8 0 0 0 12 4Zm0 14a6 6 0 0 1-5.2-9L5.3 7.5A8 8 0 0 0 12 20v3l4-4-4-4v3Z',
    lock: 'M12 2a5 5 0 0 0-5 5v3H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-1V7a5 5 0 0 0-5-5Zm0 2a3 3 0 0 1 3 3v3H9V7a3 3 0 0 1 3-3Zm0 9a2 2 0 0 1 1 3.73V19h-2v-2.27A2 2 0 0 1 12 13Z',
    arrowLeft: 'M11.67 3.87 3.54 12l8.13 8.13 1.42-1.42L7.36 13H21v-2H7.36l5.73-5.71-1.42-1.42Z',
    x: 'M6.4 5 5 6.4 10.6 12 5 17.6 6.4 19 12 13.4 17.6 19 19 17.6 13.4 12 19 6.4 17.6 5 12 10.6 6.4 5Z',
    external: 'M14 3h7v7h-2V6.4l-8.3 8.3-1.4-1.4L17.6 5H14V3ZM5 5h5v2H7v10h10v-3h2v5H5V5Z',
    alert: 'M12 2 1 21h22L12 2Zm0 5 7.5 12h-15L12 7Zm-1 5v4h2v-4h-2Zm0 5v2h2v-2h-2Z',
    card: 'M3 5h18a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2Zm0 2v2h18V7H3Zm0 4v6h18v-6H3Zm2 4h5v2H5v-2Z',
    copy: 'M8 2h9a2 2 0 0 1 2 2v12h-2V4H8V2Zm-3 4h9a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2Zm0 2v12h9V8H5Z',
    link: 'M10.6 13.4a1 1 0 0 1 0-1.4l3.5-3.5a3 3 0 1 1 4.2 4.2l-1.4 1.4-1.4-1.4 1.4-1.4a1 1 0 0 0-1.4-1.4L12 12a1 1 0 0 1-1.4 0Zm2.8-2.8a1 1 0 0 1 0 1.4l-3.5 3.5a3 3 0 1 1-4.2-4.2l1.4-1.4 1.4 1.4-1.4 1.4a1 1 0 0 0 1.4 1.4L12 12a1 1 0 0 1 1.4 1.4Z'
  };

  function icon(name) {
    return `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICONS[name] || ICONS.dashboard}"/></svg>`;
  }
  function esc(value) {
    return String(value ?? '').replace(/[&<>"']/g, ch => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[ch]));
  }
  const numberFormat = new Intl.NumberFormat('ja-JP');
  function yen(value) { return `¥${numberFormat.format(Math.round(Number(value || 0)))}`; }
  function formatDate(value) {
    const text = String(value ?? '').trim();
    if (!text) return '—';
    if (/^\d{4}-\d{2}$/.test(text)) return text;              // billing period
    const stamp = parseStamp(text);
    if (!stamp) return text.slice(0, 10);
    return jstDate.format(stamp);                               // JST calendar day
  }
  // ------------------------------------------------------------- time stamps
  // The CRM stores UTC (TUTI and Stripe do too); operators work in JST. Every
  // stamp renders in JST and keeps the raw UTC value in a tooltip, so a sync at
  // 00:07 UTC never looks like it happened before it did.
  const JST = 'Asia/Tokyo';
  const jstDate = new Intl.DateTimeFormat('ja-JP', { timeZone: JST, year: 'numeric', month: '2-digit', day: '2-digit' });
  const jstDateTime = new Intl.DateTimeFormat('ja-JP', {
    timeZone: JST, year: 'numeric', month: '2-digit', day: '2-digit',
    hour: '2-digit', minute: '2-digit', hour12: false
  });
  function parseStamp(value) {
    const text = String(value ?? '').trim();
    if (!text) return null;
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return new Date(`${text}T00:00:00Z`);
    const normalized = text.includes('T') ? text : text.replace(' ', 'T');
    const zoned = /(?:Z|[+-]\d{2}:?\d{2})$/.test(normalized) ? normalized : `${normalized}Z`;
    const stamp = new Date(zoned);
    return Number.isNaN(stamp.getTime()) ? null : stamp;
  }
  function formatDateTime(value) {
    const text = String(value ?? '').trim();
    if (!text) return '—';
    if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text.replaceAll('-', '/');
    const stamp = parseStamp(text);
    return stamp ? jstDateTime.format(stamp).replaceAll('/', '-') : text.replace('T', ' ').slice(0, 16);
  }
  function stampTitle(value) {
    const stamp = parseStamp(value);
    return stamp ? `UTC ${stamp.toISOString().slice(0, 16).replace('T', ' ')}` : '';
  }
  function stampCell(value, fallback = '—') {
    const stamp = parseStamp(value);
    if (!stamp) return value ? esc(String(value).replace('T', ' ').slice(0, 16)) : fallback;
    return `<span title="${esc(stampTitle(value))}">${esc(formatDateTime(value))}</span>`;
  }
  function ago(value) {
    if (!value) return '未同期';
    const then = parseStamp(value);
    if (!then) return String(value);
    const minutes = Math.round((Date.now() - then.getTime()) / 60000);
    if (minutes < 1) return 'たった今';
    if (minutes < 60) return `${minutes}分前`;
    if (minutes < 1440) return `${Math.round(minutes / 60)}時間前`;
    return `${Math.round(minutes / 1440)}日前`;
  }
  function jstDayNumber(date) {
    const parts = new Intl.DateTimeFormat('en-CA', {
      timeZone: JST, year: 'numeric', month: '2-digit', day: '2-digit'
    }).formatToParts(date);
    const pick = type => Number(parts.find(part => part.type === type).value);
    return Date.UTC(pick('year'), pick('month') - 1, pick('day'));
  }
  // Calendar days until a stamp on the operator's (JST) calendar; negative when
  // it has already passed. "Today" counts as 0, matching the server.
  function daysUntil(value) {
    const stamp = parseStamp(value);
    if (!stamp) return null;
    return Math.round((jstDayNumber(stamp) - jstDayNumber(new Date())) / 86400000);
  }
  function expiryNote(value) {
    const days = daysUntil(value);
    if (days === null) return '';
    if (days < 0) return `${-days}日超過`;
    if (days === 0) return '本日期限';
    // A licence two decades out needs no countdown; keep the column quiet.
    if (days > 365) return '';
    return `あと${days}日`;
  }
  function overdueDays(row) {
    if (!row || row.status !== 'issued') return 0;
    const days = daysUntil(row.due_date);
    return days !== null && days < 0 ? -days : 0;
  }
  function overdueNote(row) {
    const days = overdueDays(row);
    return days ? `支払期限を${days}日超過` : '';
  }

  async function api(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (options.body) headers.set('Content-Type', 'application/json');
    if (options.method && options.method !== 'GET') headers.set('X-CSRF-Token', state.csrf);
    const response = await fetch(path, { ...options, headers, credentials: 'same-origin' });
    if (response.status === 401) {
      location.replace('/login');
      throw new Error('ログインが必要です');
    }
    const contentType = response.headers.get('content-type') || '';
    const data = contentType.includes('application/json') ? await response.json().catch(() => null) : null;
    if (!response.ok) {
      const detail = data?.detail;
      const message = Array.isArray(detail) ? detail.map(item => item.msg || String(item)).join(' / ')
        : detail || '処理に失敗しました';
      throw new Error(message);
    }
    return data;
  }

  function toast(message, error = false) {
    const node = $('toast');
    node.textContent = message;
    node.classList.toggle('error', error);
    node.classList.add('show');
    clearTimeout(toast.timer);
    toast.timer = setTimeout(() => node.classList.remove('show'), 4000);
  }

  function setView(html) { $('view').innerHTML = html; }
  function loadingView() {
    return `<div class="loading-state"><div class="skeleton wide"></div><div class="skeleton"></div><div class="skeleton short"></div></div>`;
  }
  function errorView(message) {
    return `<div class="card empty-state"><div class="empty-icon">${icon('x')}</div><h3>読み込めませんでした</h3><p>${esc(message)}</p><button class="button" data-action="reload">再読み込み</button></div>`;
  }
  function emptyState(title, text, action = '') {
    return `<div class="card empty-state"><div class="empty-icon">${icon('search')}</div><h3>${esc(title)}</h3><p>${esc(text)}</p>${action}</div>`;
  }
  function pageHead(eyebrow, title, subtitle, actions) {
    return `<div class="page-head"><div><p class="eyebrow">${esc(eyebrow)}</p><h1>${esc(title)}</h1><p class="muted">${esc(subtitle)}</p></div><div class="page-head-actions">${actions || ''}</div></div>`;
  }
  function stateBadge(value) {
    return `<span class="badge ${STATE_CLASS[value] || 'rank-C'}">${esc(STATE_LABELS[value] || value || '—')}</span>`;
  }
  function stripeBadge(value, failure = '') {
    if (!value) return '<span class="badge rank-C">—</span>';
    const title = failure ? ` title="${esc(failure)}"` : '';
    return `<span class="badge ${STRIPE_CLASS[value] || 'rank-C'}"${title}>${esc(STRIPE_LABELS[value] || value)}</span>`;
  }
  function invoiceBadge(value) {
    return `<span class="badge ${INVOICE_CLASS[value] || 'rank-C'}">${esc(INVOICE_LABELS[value] || value || '—')}</span>`;
  }
  function cancelBadge(row) {
    const klass = CANCEL_CLASS[row.status] || 'rank-C';
    const due = row.due || (row.status === 'scheduled' && daysUntil(row.effective_date) < 0);
    return `<span class="badge ${klass}${due ? ' late' : ''}">${esc(CANCEL_LABELS[row.status] || row.status || '—')}</span>`;
  }
  function cancelNote(row) {
    if (!row || row.status !== 'scheduled') return '';
    const days = daysUntil(row.effective_date);
    if (days === null) return '';
    if (days < 0) return `${-days}日経過`;
    if (days === 0) return '本日';
    return `あと${days}日`;
  }
  function dateInputValue(offsetDays = 0) {
    const stamp = new Date(Date.now() + offsetDays * 86400000);
    return new Intl.DateTimeFormat('en-CA', {
      timeZone: JST, year: 'numeric', month: '2-digit', day: '2-digit'
    }).format(stamp);
  }
  function tenantStatusBadge(value) {
    const klass = value === 'active' ? 'rank-S' : 'rank-C';
    const label = value === 'active' ? '有効' : value === 'suspended' ? '停止' : value || '—';
    return `<span class="badge ${klass}">${esc(label)}</span>`;
  }

  function updateNav(path) {
    const base = '/' + path.split('/').filter(Boolean)[0];
    document.querySelectorAll('.nav-item').forEach(item => {
      item.classList.toggle('active', item.dataset.route === base);
    });
  }
  function parseRoute() {
    const raw = (location.hash || '#/dashboard').replace(/^#/, '');
    const [pathPart, queryPart = ''] = raw.split('?');
    return { path: pathPart || '/dashboard', params: new URLSearchParams(queryPart) };
  }
  function navigate(path) {
    if (location.hash === `#${path}`) route(); else location.hash = `#${path}`;
  }
  function closeSidebar() { $('sidebar').classList.remove('open'); $('sidebar-overlay').hidden = true; }
  function openSidebar() { $('sidebar').classList.add('open'); $('sidebar-overlay').hidden = false; }

  function bindShell() {
    document.querySelectorAll('.nav-item').forEach(item => {
      item.addEventListener('click', () => { navigate(item.dataset.route); closeSidebar(); });
    });
    $('menu-button').addEventListener('click', openSidebar);
    $('sidebar-overlay').addEventListener('click', closeSidebar);
    $('global-search').addEventListener('submit', event => {
      event.preventDefault();
      const query = $('global-query').value.trim();
      closeSearch();
      navigate(`/licenses${query ? `?q=${encodeURIComponent(query)}` : ''}`);
    });
    bindSearch();
    $('quick-create').addEventListener('click', syncAll);
    $('logout-button').addEventListener('click', async () => {
      try { await api('/api/logout', { method: 'POST' }); } finally { location.replace('/login'); }
    });
    window.addEventListener('hashchange', route);
    document.addEventListener('keydown', onShortcut);
    $('modal-root').addEventListener('click', event => {
      if (event.target.closest('[data-action="close-help"]')) { closeHelp(); return; }
      if (event.target.closest('[data-action="close-payments"]')) { closeHelp(); return; }
      const refresh = event.target.closest('[data-refresh-payments]');
      if (refresh) { refresh.disabled = true; showPayments(refresh.dataset.refreshPayments, true); }
    });
    $('view').addEventListener('click', onViewClick);
    $('view').addEventListener('submit', onViewSubmit);
  }

  const SHORTCUT_ROUTES = { d: '/dashboard', t: '/tenants', l: '/licenses', b: '/billing', x: '/cancellations', c: '/connection' };
  const HELP_ROWS = [
    ['Ctrl / ⌘ + K', '検索ボックスへ移動'],
    ['g → d / t / l / b / x / c', 'ダッシュボード / 契約先 / ライセンス / 請求 / 解約 / 接続'],
    ['/', '検索ボックスへ移動'],
    ['s', '今すぐ同期'],
    ['r', 'この画面を再読み込み'],
    ['p', '本番ノードを再チェック'],
    ['?', 'このヘルプを表示'],
    ['Esc', '閉じる']
  ];
  let pendingG = 0;

  function typingInField(target) {
    if (!target) return false;
    const tag = String(target.tagName || '').toLowerCase();
    return tag === 'input' || tag === 'textarea' || tag === 'select' || target.isContentEditable;
  }

  function helpOverlay() {
    const root = $('modal-root');
    if (root.querySelector('.help-sheet')) { root.innerHTML = ''; return; }
    root.innerHTML = `<div class="help-backdrop" data-action="close-help">
      <div class="help-sheet" role="dialog" aria-modal="true" aria-label="キーボードショートカット">
        <div class="help-head"><strong>キーボードショートカット</strong>
          <button class="icon-button" data-action="close-help" aria-label="閉じる">${icon('x')}</button></div>
        <dl class="help-list">${HELP_ROWS.map(([key, text]) =>
          `<div><dt><kbd>${esc(key)}</kbd></dt><dd>${esc(text)}</dd></div>`).join('')}</dl>
      </div></div>`;
  }

  function closeHelp() { const root = $('modal-root'); if (root) root.innerHTML = ''; }

  function paymentRows(payments) {
    if (!payments.length) return '<p class="panel-note">Stripeの決済記録はまだありません。</p>';
    return `<div class="table-wrap"><table class="data compact"><thead>
        <tr><th>状態</th><th>金額</th><th>モード</th><th>更新</th><th>失敗理由</th></tr></thead><tbody>
        ${payments.map(row => `<tr>
          <td><span class="badge ${STRIPE_CLASS[row.status] || 'rank-C'}">${esc(row.label || STRIPE_LABELS[row.status] || row.status)}</span></td>
          <td>${esc(yen(row.amount_yen))}</td>
          <td>${esc(row.mode || '—')}</td>
          <td>${esc(formatDateTime(row.updated_at || row.created_at))}</td>
          <td>${esc(row.failure_label || row.failure_code || '—')}</td>
        </tr>`).join('')}</tbody></table></div>`;
  }

  function paymentsSheet(data) {
    const invoice = data.invoice || {};
    const root = $('modal-root');
    root.innerHTML = `<div class="help-backdrop" data-action="close-payments">
      <div class="help-sheet wide" role="dialog" aria-modal="true" aria-label="決済履歴">
        <div class="help-head"><strong>${esc(invoice.invoice_number || '')} の決済履歴</strong>
          <button class="icon-button" data-action="close-payments" aria-label="閉じる">${icon('x')}</button></div>
        <div class="tuti-meta">
          <div><span class="muted">契約先</span><strong>${esc(invoice.customer_name || '')}</strong></div>
          <div><span class="muted">金額</span><strong>${esc(yen(invoice.total_yen))}</strong></div>
          <div><span class="muted">請求状態</span><strong>${invoiceBadge(invoice.status)}</strong></div>
          <div><span class="muted">Stripe</span><strong>${stripeBadge(invoice.stripe_status, invoice.stripe_failure)}</strong></div>
        </div>
        ${data.mismatch ? `<p class="panel-note alert-note">${icon('alert')}${esc(MISMATCH_LABELS[data.mismatch] || data.mismatch)}</p>` : ''}
        ${paymentRows(data.payments || [])}
        <div class="node-foot">
          <span class="muted">${data.checked_at ? `確認 ${esc(formatDateTime(data.checked_at))}` : 'CRMのキャッシュを表示しています'}${data.stripe_configured ? '' : ' · Stripe未設定'}</span>
          <span class="button-row">
            <a class="button quiet small" href="${esc(data.dashboard_url || '#')}" target="_blank" rel="noopener noreferrer">Stripeで開く</a>
            <button class="button small" data-refresh-payments="${esc(invoice.invoice_id)}">再取得</button>
          </span>
        </div>
      </div></div>`;
  }

  async function showPayments(invoiceId, refresh) {
    const root = $('modal-root');
    if (!refresh && root.innerHTML) closeHelp();
    root.innerHTML = '<div class="help-backdrop"><div class="help-sheet"><p class="muted">決済履歴を取得しています…</p></div></div>';
    try {
      const data = await api(`/api/invoices/${encodeURIComponent(invoiceId)}/payments${refresh ? '?refresh=1' : ''}`);
      paymentsSheet(data);
    } catch (error) {
      closeHelp();
      toast(error.message, true);
    }
  }

  function onShortcut(event) {
    const key = String(event.key || '').toLowerCase();
    if (event.key === 'Escape') { closeHelp(); closeSidebar(); return; }
    if ((event.ctrlKey || event.metaKey) && key === 'k') {
      event.preventDefault();
      $('global-query').focus();
      return;
    }
    if (event.ctrlKey || event.metaKey || event.altKey) return;
    if (typingInField(event.target)) return;
    if (event.key === '?') { event.preventDefault(); helpOverlay(); return; }
    if (event.key === '/') { event.preventDefault(); $('global-query').focus(); return; }
    if (key === 'g') { pendingG = Date.now(); return; }
    if (pendingG && Date.now() - pendingG < 1200 && SHORTCUT_ROUTES[key]) {
      pendingG = 0;
      event.preventDefault();
      navigate(SHORTCUT_ROUTES[key]);
      return;
    }
    pendingG = 0;
    if (key === 's') { event.preventDefault(); syncAll(); return; }
    if (key === 'r') { event.preventDefault(); route(); return; }
    if (key === 'p') { event.preventDefault(); const button = document.querySelector('[data-action="probe"]'); if (button) button.click(); else route(); }
  }

  async function init() {
    bindShell();
    $('topbar-date').textContent = new Date().toLocaleDateString('ja-JP', { year: 'numeric', month: '2-digit', day: '2-digit' });
    if (!location.hash) history.replaceState(null, '', '#/dashboard');
    try {
      state.me = await api('/api/me');
      state.csrf = state.me.csrf;
      const name = state.me.name || '管理者';
      $('sidebar-name').textContent = name;
      $('sidebar-avatar').textContent = String(name).slice(0, 1);
      state.connection = await api('/api/connection');
      route();
    } catch (error) {
      if (!String(error.message).includes('ログイン')) setView(errorView(error.message));
    }
  }

  async function route() {
    const { path, params } = parseRoute();
    state.route = path;
    updateNav(path);
    closeSidebar();
    state.routeToken += 1;
    const token = state.routeToken;
    setView(loadingView());
    try {
      if (path === '/dashboard' || path === '/') await renderDashboard(token);
      else if (path === '/tenants') await renderTenants(params, token);
      else if (/^\/tenants\/\d+$/.test(path)) await renderTenantDetail(Number(path.split('/')[2]), token);
      else if (path === '/licenses') await renderLicenses(params, token);
      else if (path === '/billing') await renderBilling(params, token);
      else if (path === '/cancellations') await renderCancellations(params, token);
      else if (path === '/connection') await renderConnection(token);
      else setView(emptyState('ページが見つかりません', 'サイドバーから画面を選び直してください。'));
    } catch (error) {
      if (token === state.routeToken && !String(error.message).includes('ログイン')) {
        setView(errorView(error.message));
        toast(error.message, true);
      }
    }
  }

  function connectedBanner() {
    if (state.connection?.connected) return '';
    return `<section class="card notice-card">
      <div class="notice-icon">${icon('lock')}</div>
      <div><h3>TUTIに接続していません</h3>
      <p class="muted">管理者SSOでログインすると、全テナントの契約・ライセンス・請求を管理APIから読み取ります。テナントAPIキーの登録は不要です。</p></div>
      <a class="button primary" href="#/connection">接続する</a>
    </section>`;
  }

  // ------------------------------------------------------------- dashboard
  async function loadProduction() {
    try { state.production = await api('/api/production/health'); }
    catch (error) { state.production = { nodes: [], all_ok: false, checked_at: '', error: error.message }; }
    return state.production;
  }

  function productionCard(production) {
    const nodes = (production && production.nodes) || [];
    const rows = nodes.map(node => `
      <li class="node-row">
        <span class="node-dot ${node.ok ? 'ok' : 'down'}" aria-hidden="true"></span>
        <span class="node-name">${esc(node.name)}</span>
        <span class="node-meta">${node.ok ? '正常' : (node.detail || '応答なし')} · ${numberFormat.format(node.latency_ms)}ms</span>
      </li>`).join('');
    return `<section class="card list-card">
      <div class="section-head"><div><p class="eyebrow">PRODUCTION</p><h2>本番ノード</h2></div>
        <span class="badge ${production && production.all_ok ? 'rank-S' : 'rank-C'}">${production && production.all_ok ? '全ノード正常' : '要確認'}</span></div>
      ${rows ? `<ul class="node-list">${rows}</ul>` : '<p class="panel-note">ノードが設定されていません（CRM_PRODUCTION_NODES）。</p>'}
      <div class="node-foot">
        <span class="muted">${production && production.checked_at ? `確認 ${esc(production.checked_at)}` : ''}${production && production.cached ? ' · キャッシュ' : ''}</span>
        <button class="button quiet small" data-action="probe">再チェック</button>
      </div>
    </section>`;
  }

  function stripeCard(stripe) {
    if (!stripe) return '';
    const counts = stripe.counts || {};
    const chips = ['completed', 'open', 'creating', 'failed', 'expired']
      .filter(key => counts[key])
      .map(key => `<span class="chip">${esc(STRIPE_LABELS[key] || key)} <strong>${numberFormat.format(counts[key])}</strong></span>`)
      .join('');
    const stuckRows = (stripe.stuck || []).map(row => `
      <tr>
        <td><a class="inline-link" href="#/billing?q=${encodeURIComponent(row.invoice_number || '')}">${esc(row.invoice_number)}</a>
            <div class="table-sub">${esc(row.customer_name || '')}</div></td>
        <td>${esc(yen(row.total_yen))}</td>
        <td><span class="badge rank-C" title="${esc(row.kind)}">${esc(MISMATCH_LABELS[row.kind] || row.kind)}</span></td>
      </tr>`).join('');
    const failureRows = (stripe.failures || []).map(row => `
      <tr>
        <td><a class="inline-link" href="#/billing?q=${encodeURIComponent(row.invoice_number || '')}">${esc(row.invoice_number)}</a>
            <div class="table-sub">${esc(row.customer_name || '')}</div></td>
        <td>${stripeBadge(row.stripe_status)}</td>
        <td>${esc(row.failure_label || row.stripe_failure || '—')}</td>
      </tr>`).join('');
    const pendingRows = (stripe.pending || []).map(row => `
      <tr>
        <td><a class="inline-link" href="#/billing?q=${encodeURIComponent(row.invoice_number || '')}">${esc(row.invoice_number)}</a>
            <div class="table-sub">${esc(row.customer_name || '')}</div></td>
        <td>${esc(yen(row.total_yen))}</td>
        <td>${row.due_date ? esc(formatDate(row.due_date)) : '—'}</td>
      </tr>`).join('');
    return `<section class="card list-card">
      <div class="section-head"><div><p class="eyebrow">STRIPE</p><h2>決済状況</h2></div>
        <span class="badge ${stripe.configured ? 'rank-S' : 'rank-C'}">${stripe.configured ? 'Stripe連携中' : '未確認'}</span></div>
      <div class="chip-row">${chips || '<span class="muted">決済データがありません</span>'}</div>
      ${stuckRows ? `<p class="panel-note alert-note">${icon('alert')}Stripeと請求書の状態が食い違っています</p>
        <div class="table-wrap"><table class="data compact"><thead><tr><th>請求書</th><th>金額</th><th>差異</th></tr></thead><tbody>${stuckRows}</tbody></table></div>` : ''}
      ${failureRows ? `<p class="panel-note">失敗した決済</p>
        <div class="table-wrap"><table class="data compact"><thead><tr><th>請求書</th><th>状態</th><th>理由</th></tr></thead><tbody>${failureRows}</tbody></table></div>` : ''}
      ${pendingRows ? `<p class="panel-note">支払い待ち</p>
        <div class="table-wrap"><table class="data compact"><thead><tr><th>請求書</th><th>金額</th><th>期限</th></tr></thead><tbody>${pendingRows}</tbody></table></div>` : ''}
      <div class="node-foot">
        <span class="muted">${stripe.checked_at ? `更新 ${esc(formatDateTime(stripe.checked_at))}` : ''}${stripe.failed_events ? ` · Webhook失敗 ${stripe.failed_events}件` : ''}</span>
        <button class="button quiet small" data-action="stripe-refresh">決済状態を再確認</button>
      </div>
    </section>`;
  }

  async function renderDashboard(token) {
    state.connection = await api('/api/connection');
    // The cached view stays useful after the admin session expires, so the
    // dashboard is always loaded and marked as stale when it is not live.
    const [data, production] = await Promise.all([
      api('/api/dashboard').catch(() => null), loadProduction()]);
    if (token !== state.routeToken) return;
    const stale = data && !state.connection.connected && Boolean(data.last_sync);
    if (!data || (!state.connection.connected && !stale)) {
      setView(`${pageHead('ADMIN', 'ダッシュボード', '管理者としてTUTIの全テナントを横断して確認します。', '')}
        ${connectedBanner()}
        <div class="dash-stack">${productionCard(production)}</div>`);
      return;
    }
    const k = data.kpis;
    const stripe = data.stripe || { counts: {}, failures: [], pending: [], stuck: [], success_rate: 0,
      tracked: 0, pending_links: 0, failed_events: 0, checked_at: '', configured: false };
    const cancel = data.cancellations || { scheduled: 0, done: 0, next: '' };
    const tenantRows = data.tenants.length ? data.tenants.map(row => `
      <tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.name)}</a><div class="table-sub">${esc(row.slug)}${row.cancel_date ? ` · 解約予定 ${esc(formatDate(row.cancel_date))}` : ''}</div></td>
        <td>${numberFormat.format(row.active_licenses)} / ${numberFormat.format(row.licenses)}</td>
        <td>${row.expiring_licenses ? `<span class="badge rank-B">${row.expiring_licenses}件</span>` : '—'}</td>
        <td>${row.unpaid_count ? `${row.unpaid_count}件 / ${yen(row.unpaid_amount)}` : '—'}</td>
      </tr>`).join('') : '';
    const invoiceRows = data.recent_invoices.length ? data.recent_invoices.map(row => `
      <tr>
        <td>${esc(row.invoice_number)}</td>
        <td>${esc(row.customer_name || '')}</td>
        <td>${esc(row.billing_period)}</td>
        <td>${esc(yen(row.total_yen))}</td>
        <td>${invoiceBadge(row.status)}</td>
      </tr>`).join('') : '';
    const attentionRows = (data.attention || []).map(row => {
      const remaining = row.expires_at ? expiryNote(row.expires_at) : '';
      return `
      <tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.tenant_name || '（不明）')}</a></td>
        <td>#${esc(row.license_id)}</td>
        <td>${esc(row.label || '（ラベルなし）')}</td>
        <td>${stateBadge(row.state)}</td>
        <td>${row.expires_at ? esc(formatDate(row.expires_at)) : '無期限'}
          ${remaining ? `<div class="table-sub ${row.state === 'expired' ? 'late' : ''}">${esc(remaining)}</div>` : ''}</td>
      </tr>`;
    }).join('');
    setView(`
      ${pageHead('ADMIN CONSOLE', 'ダッシュボード', '管理者としてTUTIの全テナントを横断して確認します。',
        `<button class="button" data-action="sync">今すぐ同期</button><a class="button quiet" href="#/connection">接続</a>`)}
      ${stale ? `<p class="panel-note stale-note">${icon('clock')}キャッシュ表示中 — 最終同期 ${esc(formatDateTime(data.last_sync))}。SSOで再接続すると最新になります。</p>` : ''}
      <section class="metrics">
        <article class="metric"><span class="metric-label">${icon('building')}契約先</span><strong>${numberFormat.format(k.active_tenants)}<small>件</small></strong><p class="metric-note">全 ${numberFormat.format(k.tenants)} 件</p></article>
        <article class="metric"><span class="metric-label">${icon('key')}ライセンス</span><strong>${numberFormat.format(k.active_licenses)}<small>件</small></strong><p class="metric-note">全 ${numberFormat.format(k.licenses)} 件 / ${data.warn_days}日以内に期限 ${numberFormat.format(k.expiring_licenses)} 件</p></article>
        <article class="metric ${k.expired_licenses ? 'alert' : ''}"><span class="metric-label">${icon('clock')}期限切れ</span><strong>${numberFormat.format(k.expired_licenses)}<small>件</small></strong><p class="metric-note">要フォロー</p></article>
        <article class="metric ${k.unpaid_count ? 'alert' : ''}"><span class="metric-label">${icon('invoice')}未払い請求</span><strong>${numberFormat.format(k.unpaid_count)}<small>件</small></strong><p class="metric-note">${yen(k.unpaid_amount)}</p></article>
        <article class="metric ${k.overdue_count ? 'alert' : ''}"><span class="metric-label">${icon('clock')}支払期限超過</span><strong>${numberFormat.format(k.overdue_count)}<small>件</small></strong><p class="metric-note">${yen(k.overdue_amount)} / 未払いのうち</p></article>
        <article class="metric ${stripe.failed_events || stripe.counts.failed ? 'alert' : ''}"><span class="metric-label">${icon('card')}Stripe決済</span><strong>${numberFormat.format(stripe.success_rate)}<small>%</small></strong><p class="metric-note">決済済み ${numberFormat.format(stripe.counts.completed)} / 追跡 ${numberFormat.format(stripe.tracked)} 件</p></article>
        <article class="metric ${cancel.scheduled ? 'alert' : ''}"><span class="metric-label">${icon('clock')}解約予定</span><strong>${numberFormat.format(cancel.scheduled)}<small>件</small></strong><p class="metric-note">${cancel.next ? `次回 ${esc(formatDate(cancel.next))}` : '予定なし'}</p></article>
      </section>
      <div class="dash-grid">
        <div class="dash-stack">
          <section class="card list-card">
            <div class="section-head"><div><p class="eyebrow">TENANTS</p><h2>契約先</h2></div><a class="inline-link" href="#/tenants">一覧へ →</a></div>
            ${tenantRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>契約先</th><th>ライセンス</th><th>期限間近</th><th>未払い</th></tr></thead><tbody>${tenantRows}</tbody></table></div>`
              : '<p class="panel-note">契約先がありません。同期を実行してください。</p>'}
          </section>
          <section class="card list-card">
            <div class="section-head"><div><p class="eyebrow">EXPIRING</p><h2>期限間近・期限切れ</h2></div><a class="inline-link" href="#/licenses?state=expiring">一覧へ →</a></div>
            ${attentionRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>契約先</th><th>ID</th><th>ラベル</th><th>状態</th><th>有効期限</th></tr></thead><tbody>${attentionRows}</tbody></table></div>`
              : '<p class="panel-note">期限間近・期限切れのライセンスはありません。</p>'}
          </section>
          <section class="card list-card">
            <div class="section-head"><div><p class="eyebrow">INVOICES</p><h2>最近の請求書</h2></div><a class="inline-link" href="#/billing">請求へ →</a></div>
            ${invoiceRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>請求番号</th><th>契約先</th><th>対象月</th><th>金額</th><th>状態</th></tr></thead><tbody>${invoiceRows}</tbody></table></div>`
              : '<p class="panel-note">請求書がありません。</p>'}
          </section>
        </div>
        <div class="dash-stack">
          <section class="card list-card">
            <div class="section-head"><div><p class="eyebrow">DATA SOURCE</p><h2>接続状態</h2></div></div>
            <div class="tuti-meta">
              <div><span class="muted">ベースURL</span><strong>${esc(state.connection.base_url)}</strong></div>
              <div><span class="muted">接続方法</span><strong>${state.connection.source === 'environment' ? '環境変数' : 'SSO'}</strong></div>
              <div><span class="muted">最終同期</span><strong>${data.last_sync ? stampCell(data.last_sync) : '未同期'}</strong><span class="table-sub">JST</span></div>
              <div><span class="muted">契約先</span><strong>${numberFormat.format(k.tenants)} 件</strong></div>
            </div>
            ${Object.entries(data.sync || {}).filter(([, value]) => value.error).map(([scope, value]) =>
              `<p class="panel-note">${esc(scope)}: ${esc(value.error)}</p>`).join('')}
          </section>
          ${digestCard(data.digest)}
          ${stripeCard(data.stripe)}
          ${productionCard(production)}
        </div>
      </div>`);
  }

  // --------------------------------------------------------------- tenants
  async function renderTenants(params, token) {
    const query = new URLSearchParams();
    ['q', 'sort'].forEach(key => { if (params.get(key)) query.set(key, params.get(key)); });
    const data = await api(`/api/tenants?${query.toString()}`);
    if (token !== state.routeToken) return;
    // Only the unfiltered list is a complete option set for other screens.
    if (!params.get('q')) state.tenantOptions = data.items;
    const rows = data.items.map(row => `
      <tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.name)}</a><div class="table-sub">${esc(row.slug)} · #${row.tenant_id}${copyButton(row.slug, 'slug')}${row.cancel_date ? ` · <span class="table-sub late">解約予定 ${esc(formatDate(row.cancel_date))}</span>` : ''}</div></td>
        <td>${tenantStatusBadge(row.status)}</td>
        <td>${esc(row.environment || '—')}</td>
        <td>${numberFormat.format(row.active_licenses)} / ${numberFormat.format(row.licenses)}</td>
        <td>${row.expiring_licenses ? `<span class="badge rank-B">${row.expiring_licenses}件</span>` : '—'}</td>
        <td>${row.unpaid_count ? `${row.unpaid_count}件 / ${yen(row.unpaid_amount)}` : '—'}</td>
      </tr>`).join('');
    const connected = state.connection?.connected;
    setView(`
      ${pageHead('TENANTS', '契約先', 'TUTIに登録されているテナントを、管理APIからそのまま表示します。',
        (connected ? '<button class="button" data-action="sync">同期</button>' : '<a class="button primary" href="#/connection">接続する</a>')
        + copyLinkButton('この一覧のリンク'))}
      ${connectedBanner()}
      ${data.items.length ? `
      <section class="card detail-section">
        <form class="toolbar" data-filter="tenants"><div class="toolbar-left">
          <label class="search-field">${icon('search')}<input type="search" name="q" value="${esc(params.get('q') || '')}" placeholder="契約先名・slugで検索" aria-label="契約先を検索"></label>
          <select class="select" name="sort" aria-label="並び順">
            ${Object.entries(TENANT_SORT_LABELS).map(([value, label]) =>
              `<option value="${value}" ${(params.get('sort') || '') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <button class="button" type="submit">絞り込む</button><a class="button quiet" href="#/tenants">解除</a>
        </div></form>
        <div class="table-wrap"><table class="data"><thead><tr>
          ${sortTh('/tenants', params, '契約先', 'name', 'name_desc')}<th>状態</th><th>環境</th>
          ${sortTh('/tenants', params, 'ライセンス', 'licenses', 'licenses_asc')}
          ${sortTh('/tenants', params, '期限間近', 'expiring', 'expiring_asc')}
          ${sortTh('/tenants', params, '未払い', 'unpaid', 'unpaid_asc')}
        </tr></thead><tbody>${rows}</tbody></table></div>
      </section>` : (connected
        ? emptyState('契約先がありません', '同期を実行すると、管理APIからテナント一覧を取得します。', '<button class="button primary" data-action="sync">同期する</button>')
        : emptyState('TUTIに接続していません', '管理者SSOでログインすると、契約先一覧を取得します。', '<a class="button primary" href="#/connection">接続する</a>'))}`);
  }

  function cancellationCard(tenantId, cancellations) {
    const open = cancellations.find(row => row.status === 'scheduled') || null;
    const history = cancellations.filter(row => row.status !== 'scheduled');
    const current = open ? `
      <div class="cancel-current">
        <div class="cancel-current-main">
          ${cancelBadge(open)}
          <strong>${esc(formatDate(open.effective_date))}</strong>
          ${cancelNote(open) ? `<span class="table-sub ${daysUntil(open.effective_date) < 0 ? 'late' : ''}">${esc(cancelNote(open))}</span>` : ''}
        </div>
        ${open.reason ? `<p class="panel-note">理由: ${esc(open.reason)}</p>` : ''}
        ${open.note ? `<p class="panel-note">${esc(open.note)}</p>` : ''}
        <div class="form-actions">
          <button class="button small" type="button" data-cancel-status="${open.id}" data-status="done">解約済みにする</button>
          <button class="button quiet small" type="button" data-cancel-status="${open.id}" data-status="withdrawn">撤回</button>
          <button class="button quiet small" type="button" data-cancel-delete="${open.id}">削除</button>
        </div>
      </div>` : `
      <form class="form-grid" data-cancel-form data-tenant="${tenantId}">
        <label class="field"><span>解約日</span><input type="date" name="effective_date" value="${dateInputValue(30)}" required></label>
        <label class="field"><span>理由</span><input name="reason" maxlength="200" placeholder="例: 契約期間満了"></label>
        <label class="field full"><span>メモ</span><textarea name="note" maxlength="2000" placeholder="解約の経緯・連絡先など"></textarea></label>
        <div class="form-actions full"><button class="button" type="submit">解約予定を登録</button>
          <span class="muted">TUTI側のライセンス停止・削除は管理画面で行ってください。</span></div>
      </form>`;
    const historyRows = history.map(row => `
      <div class="cancel-history-row">
        ${cancelBadge(row)}
        <span>${esc(formatDate(row.effective_date))}</span>
        <span class="muted">${esc(row.reason || '—')}</span>
        ${!open && row.status === 'withdrawn' ? `<button class="icon-button" type="button" data-cancel-status="${row.id}" data-status="scheduled" title="解約予定に戻す" aria-label="解約予定に戻す">${icon('clock')}</button>` : ''}
        <button class="icon-button" type="button" data-cancel-delete="${row.id}" title="削除" aria-label="削除">${icon('x')}</button>
      </div>`).join('');
    return `<section class="card detail-section">
      <div class="section-head"><div><p class="eyebrow">CONTRACT</p><h2>解約</h2></div><a class="inline-link" href="#/cancellations">解約管理 →</a></div>
      ${current}
      ${historyRows ? `<div class="cancel-history"><p class="eyebrow">履歴</p>${historyRows}</div>` : ''}
    </section>`;
  }

  function notesCard(tenantId, notes) {
    const rows = notes.map(note => `
      <li class="note-item">
        <div class="note-meta"><strong>${esc(note.created_by || '管理者')}</strong><span>${stampCell(note.created_at)}</span></div>
        <p>${esc(note.body)}</p>
        <button class="icon-button note-delete" type="button" data-note-delete="${note.id}" data-tenant="${tenantId}" title="メモを削除" aria-label="メモを削除">${icon('x')}</button>
      </li>`).join('');
    return `<section class="card detail-section note-card">
      <div class="section-head"><div><p class="eyebrow">NOTES</p><h2>対応メモ <span class="result-count">${notes.length}件</span></h2></div></div>
      <form class="note-form" data-note-form data-tenant="${tenantId}">
        <label class="field"><span>メモ</span><textarea name="body" maxlength="2000" required placeholder="連絡内容・商談の経過・次回の対応など"></textarea></label>
        <div class="form-actions"><button class="button" type="submit">メモを追加</button></div>
      </form>
      ${rows ? `<ul class="note-list">${rows}</ul>` : '<p class="panel-note">まだメモはありません。</p>'}
    </section>`;
  }
  async function renderTenantDetail(tenantId, token) {
    const data = await api(`/api/tenants/${tenantId}`);
    if (token !== state.routeToken) return;
    const tenant = data.tenant;
    const summary = data.summary;
    const licenseRows = data.licenses.map(row => `
      <tr>
        <td>#${row.license_id}${copyButton(row.license_id, 'ライセンスID')}</td>
        <td>${esc(row.label || '（ラベルなし）')}</td>
        <td>${stateBadge(row.state)}</td>
        <td>${esc(row.max_devices)}</td>
        <td>${esc(row.active_sessions)}</td>
        <td>${row.expires_at ? esc(formatDate(row.expires_at)) : '無期限'}
          ${row.expires_at && expiryNote(row.expires_at) ? `<div class="table-sub ${row.state === 'expired' ? 'late' : ''}">${esc(expiryNote(row.expires_at))}</div>` : ''}</td>
        <td>${row.created_at ? esc(formatDate(row.created_at)) : ''}</td>
      </tr>`).join('');
    const monthlyChart = monthlyChartSvg(data.monthly || []);
    const monthlyRows = (data.monthly || []).map(row => `
      <tr>
        <td>${esc(row.billing_period)}</td>
        <td>${numberFormat.format(row.count)}</td>
        <td>${esc(yen(row.total))}</td>
        <td>${row.unpaid ? esc(yen(row.unpaid)) : '—'}</td>
        <td>${row.paid ? esc(yen(row.paid)) : '—'}</td>
      </tr>`).join('');
    const invoiceRows = data.invoices.map(row => `
      <tr>
        <td>${esc(row.invoice_number)}${copyButton(row.invoice_number, '請求番号')}</td>
        <td>${esc(row.billing_period)}</td>
        <td>${esc(yen(row.total_yen))}</td>
        <td>${invoiceBadge(row.status)}${overdueDays(row) ? ' <span class="badge late">期限超過</span>' : ''}</td>
        <td>${row.due_date ? esc(formatDate(row.due_date)) : ''}
          ${overdueNote(row) ? `<div class="table-sub late">${esc(overdueNote(row))}</div>` : ''}</td>
      </tr>`).join('');
    setView(`
      <div class="detail-hero">
        <div>
          <p class="eyebrow">TENANT #${esc(tenant.tenant_id)}</p>
          <h1>${esc(tenant.name)}</h1>
          <div class="detail-meta">
            ${tenantStatusBadge(tenant.status)}
            <span>${esc(tenant.slug)}${copyButton(tenant.slug, 'slug')}</span>
            <span>${icon('external')}${esc(tenant.environment || '—')}</span>
            <span>${icon('clock')}取得 ${esc(ago(tenant.fetched_at))}</span>
          </div>
        </div>
        <div class="detail-actions">
          <a class="button quiet" href="#/tenants">${icon('arrowLeft')}一覧</a>
          <a class="button quiet" href="#/licenses?tenant_id=${tenant.tenant_id}">ライセンス</a>
          <a class="button quiet" href="#/billing?tenant_id=${tenant.tenant_id}">請求</a>
          <a class="button quiet" href="/api/export/licenses.csv?tenant_id=${tenant.tenant_id}">CSV</a>
          <a class="button quiet" href="/api/export/invoices.csv?tenant_id=${tenant.tenant_id}">請求CSV</a>
        </div>
      </div>
      <section class="metrics">
        <article class="metric"><span class="metric-label">${icon('key')}ライセンス</span><strong>${numberFormat.format(summary.licenses)}<small>件</small></strong><p class="metric-note">有効 ${numberFormat.format(summary.active_licenses)} 件</p></article>
        <article class="metric ${summary.expiring_licenses ? 'alert' : ''}"><span class="metric-label">${icon('clock')}期限間近</span><strong>${numberFormat.format(summary.expiring_licenses)}<small>件</small></strong><p class="metric-note">${data.warn_days}日以内</p></article>
        <article class="metric ${summary.unpaid_count ? 'alert' : ''}"><span class="metric-label">${icon('invoice')}未払い</span><strong>${numberFormat.format(summary.unpaid_count)}<small>件</small></strong><p class="metric-note">${yen(summary.unpaid_amount)}${summary.overdue_count ? ` · 期限超過 ${numberFormat.format(summary.overdue_count)}件` : ''}</p></article>
        <article class="metric"><span class="metric-label">${icon('chart')}入金済み</span><strong>${yen(summary.paid_amount)}</strong><p class="metric-note">累計</p></article>
      </section>
      ${cancellationCard(tenant.tenant_id, data.cancellations || [])}
      ${notesCard(tenant.tenant_id, data.notes || [])}
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">LICENSES</p><h2>ライセンス <span class="result-count">${data.licenses.length}件</span></h2></div></div>
        ${licenseRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>ID</th><th>ラベル</th><th>状態</th><th>端末上限</th><th>接続中</th><th>有効期限</th><th>発行日</th></tr></thead><tbody>${licenseRows}</tbody></table></div>`
          : '<p class="panel-note">ライセンスがありません。</p>'}
      </section>
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">TREND</p><h2>利用料の推移</h2></div><span class="muted">月別の請求合計</span></div>
        ${monthlyChart}
      </section>
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">MONTHLY</p><h2>月別の請求</h2></div></div>
        ${monthlyRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>対象月</th><th>件数</th><th>合計</th><th>未払い</th><th>入金済み</th></tr></thead><tbody>${monthlyRows}</tbody></table></div>`
          : '<p class="panel-note">請求履歴がありません。</p>'}
      </section>
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">INVOICES</p><h2>請求書 <span class="result-count">${data.invoices.length}件</span></h2></div></div>
        ${invoiceRows ? `<div class="table-wrap"><table class="data"><thead><tr><th>請求番号</th><th>対象月</th><th>金額</th><th>状態</th><th>支払期限</th></tr></thead><tbody>${invoiceRows}</tbody></table></div>`
          : '<p class="panel-note">請求書がありません。</p>'}
      </section>`);
  }

  // ---------------------------------------------------------- cancellations
  async function renderCancellations(params, token) {
    const query = new URLSearchParams();
    ['status', 'tenant_id'].forEach(key => { if (params.get(key)) query.set(key, params.get(key)); });
    if (!state.tenantOptions.length) {
      const tenants = await api('/api/tenants');
      if (token !== state.routeToken) return;
      state.tenantOptions = tenants.items;
    }
    const data = await api(`/api/cancellations?${query.toString()}`);
    if (token !== state.routeToken) return;
    const summary = data.summary;
    const rows = data.items.map(row => {
      const note = cancelNote(row);
      const actions = row.status === 'scheduled'
        ? `<button class="button small" type="button" data-cancel-status="${row.id}" data-status="done">解約済み</button>
           <button class="button quiet small" type="button" data-cancel-status="${row.id}" data-status="withdrawn">撤回</button>`
        : `${row.status === 'withdrawn' && !summary.scheduled ? `<button class="button quiet small" type="button" data-cancel-status="${row.id}" data-status="scheduled">予定に戻す</button>` : ''}`;
      return `<tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.tenant_name || `#${row.tenant_id}`)}</a>
          <div class="table-sub">#${row.tenant_id}${row.tenant_slug ? ` · ${esc(row.tenant_slug)}` : ''}</div></td>
        <td>${esc(formatDate(row.effective_date))}
          ${note ? `<div class="table-sub ${row.due ? 'late' : ''}">${esc(note)}</div>` : ''}</td>
        <td>${cancelBadge(row)}</td>
        <td>${esc(row.reason || '—')}</td>
        <td class="memo-cell">${esc(row.note || '—')}</td>
        <td>${stampCell(row.created_at)}<div class="table-sub">${esc(row.created_by || '—')}</div></td>
        <td><div class="row-actions">${actions}
          <button class="icon-button" type="button" data-cancel-delete="${row.id}" title="削除" aria-label="削除">${icon('x')}</button>
        </div></td>
      </tr>`;
    }).join('');
    setView(`
      ${pageHead('CANCELLATIONS', '解約管理', '解約予定と履歴をCRMに記録します。TUTI側の契約操作は管理画面で行ってください。',
        copyLinkButton('この条件のリンク'))}
      ${connectedBanner()}
      <section class="metrics">
        <article class="metric ${summary.scheduled ? 'alert' : ''}"><span class="metric-label">${icon('clock')}解約予定</span><strong>${numberFormat.format(summary.scheduled)}<small>件</small></strong><p class="metric-note">これから解約する契約</p></article>
        <article class="metric"><span class="metric-label">${icon('x')}今月の解約</span><strong>${numberFormat.format(summary.done_this_month)}<small>件</small></strong><p class="metric-note">解約日が今月</p></article>
        <article class="metric"><span class="metric-label">${icon('building')}累計解約</span><strong>${numberFormat.format(summary.done)}<small>件</small></strong><p class="metric-note">解約済みの記録</p></article>
        <article class="metric"><span class="metric-label">${icon('arrowLeft')}撤回</span><strong>${numberFormat.format(summary.withdrawn)}<small>件</small></strong><p class="metric-note">解約をやめた記録</p></article>
      </section>
      <section class="card detail-section">
        <form class="toolbar" data-filter="cancellations"><div class="toolbar-left">
          <select class="select" name="status" aria-label="状態">
            <option value="">すべての状態</option>
            ${Object.entries(CANCEL_LABELS).map(([value, label]) =>
              `<option value="${value}" ${(params.get('status') || '') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <select class="select" name="tenant_id" aria-label="契約先">
            <option value="">すべての契約先</option>
            ${state.tenantOptions.map(row => `<option value="${row.tenant_id}" ${String(params.get('tenant_id')) === String(row.tenant_id) ? 'selected' : ''}>${esc(row.name)}</option>`).join('')}
          </select>
          <button class="button" type="submit">絞り込む</button>
          <a class="button quiet" href="#/cancellations">解除</a>
        </div></form>
        ${rows ? `<div class="table-wrap"><table class="data"><thead><tr>
            <th>契約先</th><th>解約日</th><th>状態</th><th>理由</th><th>メモ</th><th>登録</th><th></th>
          </tr></thead><tbody>${rows}</tbody></table></div>`
          : `<div class="empty-state compact"><div class="empty-icon">${icon('clock')}</div>
             <h3>解約の記録はありません</h3><p>契約先の詳細画面から解約予定を登録できます。</p>
             <a class="button" href="#/tenants">契約先を見る</a></div>`}
      </section>`);
  }
  // -------------------------------------------------------------- licenses
  async function renderLicenses(params, token) {
    const query = new URLSearchParams();
    ['q', 'state', 'tenant_id', 'page', 'sort'].forEach(key => { if (params.get(key)) query.set(key, params.get(key)); });
    const data = await api(`/api/licenses?${query.toString()}`);
    if (token !== state.routeToken) return;
    const tenants = state.tenantOptions.length ? state.tenantOptions : (await api('/api/tenants')).items;
    if (token !== state.routeToken) return;
    state.tenantOptions = tenants;
    const pages = Math.max(1, Math.ceil(data.total / data.limit));
    const rows = data.items.map(row => `
      <tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.tenant_name || '（不明）')}</a></td>
        <td>#${esc(row.license_id)}${copyButton(row.license_id, 'ライセンスID')}</td>
        <td>${esc(row.label || '（ラベルなし）')}</td>
        <td>${stateBadge(row.state)}</td>
        <td>${esc(row.max_devices)}</td>
        <td>${esc(row.active_sessions)}</td>
        <td>${row.expires_at ? esc(formatDate(row.expires_at)) : '無期限'}
          ${row.expires_at && expiryNote(row.expires_at) ? `<div class="table-sub ${row.state === 'expired' ? 'late' : ''}">${esc(expiryNote(row.expires_at))}</div>` : ''}</td>
      </tr>`).join('');
    setView(`
      ${pageHead('LICENSES', 'ライセンス', '全テナントのライセンスを管理APIから横断検索します。',
        `<a class="button quiet" href="#/licenses?state=expiring&sort=expires_asc">${data.warn_days}日以内</a>`
        + '<a class="button quiet" href="#/licenses?state=expired&sort=expires_asc">期限切れ</a>'
        + `<a class="button quiet" href="/api/export/licenses.csv${csvQuery(params, ['q', 'state', 'tenant_id'])}">この条件でCSV</a>`
        + copyLinkButton('この検索条件のリンク')) }
      ${connectedBanner()}
      <section class="card detail-section">
        <form class="toolbar" data-filter="licenses"><div class="toolbar-left">
          <label class="search-field">${icon('search')}<input type="search" name="q" value="${esc(params.get('q') || '')}" placeholder="ID・ラベル・契約先" aria-label="ライセンスを検索"></label>
          <select class="select" name="state" aria-label="状態">
            <option value="">すべての状態</option>
            ${Object.entries(STATE_LABELS).map(([value, label]) =>
              `<option value="${value}" ${params.get('state') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <select class="select" name="tenant_id" aria-label="契約先">
            <option value="">すべての契約先</option>
            ${tenants.map(row => `<option value="${row.tenant_id}" ${String(params.get('tenant_id')) === String(row.tenant_id) ? 'selected' : ''}>${esc(row.name)}</option>`).join('')}
          </select>
          <select class="select" name="sort" aria-label="並び順">
            ${Object.entries(LICENSE_SORT_LABELS).map(([value, label]) =>
              `<option value="${value}" ${(params.get('sort') || '') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <button class="button" type="submit">絞り込む</button><a class="button quiet" href="#/licenses">解除</a>
        </div></form>
        ${rows ? `<div class="table-wrap"><table class="data"><thead><tr>
            ${sortTh('/licenses', params, '契約先', 'tenant', 'tenant')}
            ${sortTh('/licenses', params, 'ID', 'id_asc', '')}
            <th>ラベル</th><th>状態</th><th>端末上限</th>
            ${sortTh('/licenses', params, '接続中', 'sessions', 'sessions_asc')}
            ${sortTh('/licenses', params, '有効期限', 'expires_asc', 'expires_desc')}
          </tr></thead><tbody>${rows}</tbody></table></div>
          ${pagination(data.page, pages, data.total)}`
          : emptyState('ライセンスがありません', state.connection?.connected ? '同期を実行するか、検索条件を変えてください。' : 'TUTIに接続してください。')}
      </section>`);
  }

  // --------------------------------------------------------------- billing
  async function renderBilling(params, token) {
    const query = new URLSearchParams();
    ['q', 'status', 'tenant_id', 'page', 'sort', 'stripe', 'overdue'].forEach(key => { if (params.get(key)) query.set(key, params.get(key)); });
    const data = await api(`/api/invoices?${query.toString()}`);
    if (token !== state.routeToken) return;
    const tenants = state.tenantOptions.length ? state.tenantOptions : (await api('/api/tenants')).items;
    if (token !== state.routeToken) return;
    state.tenantOptions = tenants;
    const pages = Math.max(1, Math.ceil(data.total / data.limit));
    const rows = data.items.map(row => `
      <tr>
        <td><a class="inline-link" href="#/tenants/${row.tenant_id}">${esc(row.customer_name || row.tenant_slug || '')}</a></td>
        <td>${esc(row.invoice_number)}${copyButton(row.invoice_number, '請求番号')}</td>
        <td>${esc(row.billing_period)}</td>
        <td>${esc(yen(row.total_yen))}</td>
        <td>${invoiceBadge(row.status)}${overdueDays(row) ? ' <span class="badge late">期限超過</span>' : ''}</td>
        <td>${stripeBadge(row.stripe_status, row.stripe_failure)}</td>
        <td>${row.due_date ? esc(formatDate(row.due_date)) : ''}
          ${overdueNote(row) ? `<div class="table-sub late">${esc(overdueNote(row))}</div>` : ''}</td>
        <td><button class="button quiet small" data-payments="${row.invoice_id}">決済履歴</button></td>
      </tr>`).join('');
    const summary = data.summary || {};
    const stripeCounts = (summary.stripe && summary.stripe.counts) || {};
    setView(`
      ${pageHead('BILLING', '請求', '全テナントのAPI利用料請求を管理APIから表示します。',
        `<a class="button quiet" href="#/billing?overdue=1&sort=due_asc">期限超過</a>`
        + `<a class="button quiet" href="/api/export/invoices.csv${csvQuery(params, ['q', 'status', 'tenant_id', 'stripe', 'overdue'])}">この条件でCSV</a>`
        + copyLinkButton('この検索条件のリンク')) }
      <section class="metrics">
        <article class="metric"><span class="metric-label">${icon('invoice')}発行済み</span><strong>${numberFormat.format(summary.issued || 0)}<small>件</small></strong><p class="metric-note">未入金</p></article>
        <article class="metric ${summary.overdue ? 'alert' : ''}"><span class="metric-label">${icon('clock')}期限超過</span><strong>${numberFormat.format(summary.overdue || 0)}<small>件</small></strong><p class="metric-note">${yen(summary.overdue_total || 0)} / 未回収</p></article>
        <article class="metric"><span class="metric-label">${icon('chart')}入金済み</span><strong>${yen(summary.paid_total || 0)}</strong><p class="metric-note">${numberFormat.format(summary.paid || 0)} 件</p></article>
        <article class="metric"><span class="metric-label">${icon('clock')}下書き</span><strong>${numberFormat.format(summary.draft || 0)}<small>件</small></strong><p class="metric-note">未発行</p></article>
        <article class="metric"><span class="metric-label">${icon('x')}無効</span><strong>${numberFormat.format(summary.void || 0)}<small>件</small></strong><p class="metric-note">取消済み</p></article>
        <article class="metric ${stripeCounts.failed ? 'alert' : ''}"><span class="metric-label">${icon('card')}決済失敗</span><strong>${numberFormat.format(stripeCounts.failed || 0)}<small>件</small></strong><p class="metric-note">未払いリンク ${numberFormat.format(stripeCounts.open || 0)} 件</p></article>
      </section>
      <section class="card detail-section">
        <form class="toolbar" data-filter="billing"><div class="toolbar-left">
          <label class="search-field">${icon('search')}<input type="search" name="q" value="${esc(params.get('q') || '')}" placeholder="請求番号・契約先" aria-label="請求書を検索"></label>
          <select class="select" name="status" aria-label="状態">
            <option value="">すべての状態</option>
            ${Object.entries(INVOICE_LABELS).map(([value, label]) =>
              `<option value="${value}" ${params.get('status') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <select class="select" name="tenant_id" aria-label="契約先">
            <option value="">すべての契約先</option>
            ${tenants.map(row => `<option value="${row.tenant_id}" ${String(params.get('tenant_id')) === String(row.tenant_id) ? 'selected' : ''}>${esc(row.name)}</option>`).join('')}
          </select>
          <select class="select" name="stripe" aria-label="Stripe決済">
            <option value="">決済すべて</option>
            ${Object.entries({ open: '未払い・作成中', completed: '決済済み', failed: '失敗', expired: '期限切れ', none: '決済記録なし' })
              .map(([value, label]) =>
                `<option value="${value}" ${(params.get('stripe') || '') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <select class="select" name="sort" aria-label="並び順">
            ${Object.entries(INVOICE_SORT_LABELS).map(([value, label]) =>
              `<option value="${value}" ${(params.get('sort') || '') === value ? 'selected' : ''}>${esc(label)}</option>`).join('')}
          </select>
          <label class="check"><input type="checkbox" name="overdue" value="1" ${params.get('overdue') ? 'checked' : ''}>期限超過のみ</label>
          <button class="button" type="submit">絞り込む</button><a class="button quiet" href="#/billing">解除</a>
        </div></form>
        ${rows ? `<div class="table-wrap"><table class="data"><thead><tr>
            ${sortTh('/billing', params, '契約先', 'customer', 'customer')}
            <th>請求番号</th>
            ${sortTh('/billing', params, '対象月', 'period', 'period_asc')}
            ${sortTh('/billing', params, '金額', 'amount_desc', 'amount_asc')}
            <th>状態</th><th>決済</th>
            ${sortTh('/billing', params, '支払期限', 'due_asc', 'due_desc')}
            <th></th></tr></thead><tbody>${rows}</tbody></table></div>
          ${pagination(data.page, pages, data.total)}`
          : emptyState('請求書がありません', state.connection?.connected ? '同期を実行するか、検索条件を変えてください。' : 'TUTIに接続してください。')}
      </section>`);
  }

  function monthlyChartSvg(rows) {
    const points = [...rows].reverse();
    if (points.length < 2) {
      return '<p class="panel-note">2か月以上の請求履歴があるとグラフを表示します。</p>';
    }
    const width = 720, height = 210, pad = 30;
    const max = Math.max(1, ...points.map(row => Number(row.total) || 0));
    const step = (width - pad * 2) / (points.length - 1);
    const x = index => pad + index * step;
    const y = value => height - pad - ((Number(value) || 0) / max) * (height - pad * 2);
    const line = points.map((row, index) => `${x(index).toFixed(1)},${y(row.total).toFixed(1)}`).join(' ');
    const area = `${pad},${height - pad} ${line} ${x(points.length - 1).toFixed(1)},${height - pad}`;
    const dots = points.map((row, index) => `<circle cx="${x(index).toFixed(1)}" cy="${y(row.total).toFixed(1)}" r="3" fill="#2f6df6"><title>${esc(row.billing_period)}: ${esc(yen(row.total))}</title></circle>`).join('');
    const labelEvery = Math.max(1, Math.ceil(points.length / 6));
    const labels = points.map((row, index) => (index === 0 || index === points.length - 1 || index % labelEvery === 0)
      ? `<text x="${x(index).toFixed(1)}" y="${height - 8}" text-anchor="middle" font-size="9" fill="#8a94a8">${esc(String(row.billing_period).slice(2))}</text>`
      : '').join('');
    return `<div class="chart-wrap"><svg viewBox="0 0 ${width} ${height}" role="img" aria-label="月別請求額の推移" class="line-chart">
      <line x1="${pad}" y1="${height - pad}" x2="${width - pad}" y2="${height - pad}" stroke="#e2e7f1" />
      <polygon points="${area}" fill="#2f6df6" fill-opacity="0.10" />
      <polyline points="${line}" fill="none" stroke="#2f6df6" stroke-width="2" stroke-linejoin="round" />
      ${dots}${labels}
      <text x="${pad}" y="16" font-size="10" fill="#8a94a8">最大 ${esc(yen(max))}</text>
    </svg></div>`;
  }

  function csvQuery(params, keys) {
    const query = new URLSearchParams();
    keys.forEach(key => { if (params.get(key)) query.set(key, params.get(key)); });
    const text = query.toString();
    return text ? `?${text}` : '';
  }

  function pagination(page, pages, total) {
    return `<div class="pagination"><span class="pagination-info">${total}件 · ${page} / ${pages}ページ</span><div class="pagination-buttons"><button class="button" data-page="${page - 1}" ${page <= 1 ? 'disabled' : ''}>前へ</button><button class="button" data-page="${page + 1}" ${page >= pages ? 'disabled' : ''}>次へ</button></div></div>`;
  }

  // ------------------------------------------------- copy + sortable headers
  async function copyText(text, label) {
    const value = String(text ?? '');
    if (!value) return;
    const legacyCopy = () => {
      const area = document.createElement('textarea');
      area.value = value;
      area.setAttribute('readonly', '');
      area.style.position = 'fixed';
      area.style.top = '-1000px';
      area.style.opacity = '0';
      document.body.appendChild(area);
      area.select();
      let copied = false;
      try { copied = document.execCommand('copy'); } catch (error) { copied = false; }
      area.remove();
      return copied;
    };
    try {
      if (navigator.clipboard && window.isSecureContext) await navigator.clipboard.writeText(value);
      else if (!legacyCopy()) throw new Error('copy unavailable');
      toast(`${label || '値'}をコピーしました`);
    } catch (error) {
      if (legacyCopy()) { toast(`${label || '値'}をコピーしました`); return; }
      toast('このブラウザではコピーできません。値を長押しして選択してください', true);
    }
  }

  function copyButton(value, label, text) {
    return `<button type="button" class="copy-button" data-copy="${esc(value)}" data-copy-label="${esc(label)}" title="${esc(label)}をコピー" aria-label="${esc(label)}をコピー">${text ?? icon('copy')}</button>`;
  }

  function sortTh(path, params, label, ascKey, descKey) {
    const current = params.get('sort') || '';
    const active = current === ascKey || current === descKey;
    const direction = current === ascKey ? 'asc' : current === descKey ? 'desc' : '';
    const next = ascKey === descKey ? (active ? '' : ascKey) : (current === ascKey ? descKey : ascKey);
    const query = new URLSearchParams(params);
    query.delete('page');
    if (next) query.set('sort', next); else query.delete('sort');
    const text = query.toString();
    return `<th class="sortable${active ? ' active' : ''}" aria-sort="${direction === 'asc' ? 'ascending' : direction === 'desc' ? 'descending' : 'none'}">`
      + `<button type="button" data-href="${esc(`#${path}${text ? `?${text}` : ''}`)}">${esc(label)}`
      + `<span class="sort-mark" aria-hidden="true">${direction === 'asc' ? '▲' : direction === 'desc' ? '▼' : '↕'}</span></button></th>`;
  }

  function copyLinkButton(label) {
    return `<button class="button quiet small" data-copy="${esc(location.href)}" data-copy-label="${esc(label || 'この条件のリンク')}">${icon('link')}リンクをコピー</button>`;
  }

  // ------------------------------------------------------ sync change digest
  const SCOPE_LABELS = { tenants: '契約先', licenses: 'ライセンス', invoices: '請求書' };
  // Digest rows link to the record they describe: a "変化" line that cannot be
  // opened is a dead end when someone is reconciling a sync.
  function digestDetail(scope, row) {
    if (scope === 'tenants') {
      return `<a class="inline-link" href="#/tenants/${encodeURIComponent(row.id)}">${esc(row.name || `#${row.id}`)}</a>`
        + (row.slug ? ` <span class="table-sub">${esc(row.slug)}</span>` : '');
    }
    if (scope === 'licenses') {
      return `<a class="inline-link" href="#/licenses?q=${encodeURIComponent(row.id)}">#${esc(row.id)}</a>`
        + ` ${esc(row.label || '（ラベルなし）')}${row.tenant ? ` · ${esc(row.tenant)}` : ''}`;
    }
    const number = row.number || '';
    const label = number ? `#/billing?q=${encodeURIComponent(number)}` : `#/billing?q=${encodeURIComponent(row.id)}`;
    return `<a class="inline-link" href="${label}">${esc(number || `#${row.id}`)}</a> ${esc(row.customer || '')}`;
  }
  function digestCard(digest) {
    if (!digest || !digest.at) {
      return `<section class="card list-card"><div class="section-head"><div><p class="eyebrow">CHANGES</p><h2>前回同期からの変化</h2></div></div>
        <p class="panel-note">まだ同期していません。同期すると、新規・状態変化・消えたレコードをここに表示します。</p></section>`;
    }
    const scopes = digest.scopes || {};
    const rows = Object.entries(scopes).map(([scope, value]) => {
      const counts = value.counts || {};
      const added = value.added || [];
      const changed = value.changed || [];
      const removed = value.removed || [];
      const details = [
        ...added.slice(0, 3).map(row => `<li><span class="digest-tag new">新規</span>${digestDetail(scope, row)}</li>`),
        ...changed.slice(0, 3).map(row => `<li><span class="digest-tag moved">変化</span>${digestDetail(scope, row)}`
          + ` <span class="digest-move">${esc(row.before)} → ${esc(row.after)}</span></li>`),
        ...removed.slice(0, 2).map(row => `<li><span class="digest-tag gone">消滅</span>${digestDetail(scope, row)}</li>`)
      ].join('');
      const extra = (counts.added + counts.changed + counts.removed) - (added.slice(0, 3).length + changed.slice(0, 3).length + removed.slice(0, 2).length);
      return `<tr><td>${esc(SCOPE_LABELS[scope] || scope)}</td>
        <td>${counts.added ? `<span class="badge rank-S">+${numberFormat.format(counts.added)}</span>` : '<span class="muted">—</span>'}</td>
        <td>${counts.changed ? `<span class="badge rank-B">${numberFormat.format(counts.changed)}</span>` : '<span class="muted">—</span>'}</td>
        <td>${counts.removed ? `<span class="badge rank-C">-${numberFormat.format(counts.removed)}</span>` : '<span class="muted">—</span>'}</td></tr>`
        + (details ? `<tr class="digest-detail-row"><td colspan="4"><ul class="digest-detail">${details}${extra > 0 ? `<li class="muted">ほか ${numberFormat.format(extra)} 件</li>` : ''}</ul></td></tr>` : '');
    }).join('');
    return `<section class="card list-card">
      <div class="section-head"><div><p class="eyebrow">CHANGES</p><h2>前回同期からの変化</h2></div>
        <span class="badge ${digest.changed ? 'rank-B' : 'rank-S'}">${digest.changed ? `${numberFormat.format(digest.changed)}件` : '変化なし'}</span></div>
      ${rows ? `<div class="table-wrap"><table class="data compact digest-table"><thead><tr><th>対象</th><th>新規</th><th>変化</th><th>消滅</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : '<p class="panel-note">対象データがありません。</p>'}
      <div class="node-foot"><span class="muted">${digest.previous_at ? `前回 ${esc(formatDateTime(digest.previous_at))} → ` : ''}今回 ${stampCell(digest.at)}${digest.truncated ? ' · 抜粋表示' : ''} · 時刻は JST</span></div>
    </section>`;
  }
  function digestSummary(digest) {
    const totals = (digest && digest.totals) || {};
    const parts = Object.entries(totals).filter(([, value]) => value).map(([scope, value]) => `${SCOPE_LABELS[scope] || scope} ${value}件`);
    return parts.join(' / ');
  }

  // -------------------------------------------------------- search palette
  let searchSeq = 0, searchTimer = 0, searchItems = [], searchIndex = -1;

  function searchPanel() {
    let panel = $('search-results');
    if (!panel) {
      panel = document.createElement('div');
      panel.id = 'search-results';
      panel.className = 'search-results';
      panel.hidden = true;
      panel.setAttribute('role', 'listbox');
      panel.setAttribute('aria-label', '検索結果');
      $('global-search').appendChild(panel);
    }
    return panel;
  }

  function closeSearch() {
    const panel = $('search-results');
    if (panel) { panel.hidden = true; panel.innerHTML = ''; }
    searchItems = [];
    searchIndex = -1;
  }

  function searchRow(href, title, meta, badge) {
    return `<button type="button" class="search-item" role="option" aria-selected="false" data-href="${esc(href)}">`
      + `<span class="search-item-main"><strong>${title}</strong><small>${meta}</small></span>${badge || ''}</button>`;
  }

  function renderSearch(query, data) {
    const panel = searchPanel();
    const groups = [];
    const tenants = data.tenants || [];
    const licenses = data.licenses || [];
    const invoices = data.invoices || [];
    if (tenants.length) {
      groups.push(`<div class="search-group"><p>契約先</p>${tenants.map(row => searchRow(
        `#/tenants/${row.tenant_id}`, esc(row.name || '（名称なし）'),
        `${esc(row.slug || '')} · #${esc(row.tenant_id)}`, tenantStatusBadge(row.status))).join('')}</div>`);
    }
    if (licenses.length) {
      groups.push(`<div class="search-group"><p>ライセンス</p>${licenses.map(row => searchRow(
        `#/licenses?q=${encodeURIComponent(String(row.license_id))}`,
        `#${esc(row.license_id)} ${esc(row.label || '（ラベルなし）')}`,
        `${esc(row.tenant_name || '（不明）')}${row.expires_at ? ` · ${esc(formatDate(row.expires_at))}まで` : ' · 無期限'}`,
        stateBadge(row.state))).join('')}</div>`);
    }
    if (invoices.length) {
      groups.push(`<div class="search-group"><p>請求書</p>${invoices.map(row => searchRow(
        `#/billing?q=${encodeURIComponent(row.invoice_number || '')}`,
        `${esc(row.invoice_number || '（番号なし）')} ${esc(yen(row.total_yen))}`,
        `${esc(row.customer_name || '')} · ${esc(row.billing_period || '')}`, invoiceBadge(row.status))).join('')}</div>`);
    }
    if (!groups.length) {
      panel.innerHTML = `<p class="search-empty">「${esc(query)}」に一致するデータがありません。</p>`;
      panel.hidden = false;
      searchItems = [];
      searchIndex = -1;
      return;
    }
    panel.innerHTML = groups.join('')
      + `<button type="button" class="search-more" role="option" aria-selected="false" data-href="#/licenses?q=${encodeURIComponent(query)}">`
      + `${icon('search')}ライセンス一覧で「${esc(query)}」をすべて見る</button>`;
    panel.hidden = false;
    searchItems = [...panel.querySelectorAll('.search-item, .search-more')];
    searchIndex = -1;
  }

  async function runSearch(query) {
    const seq = ++searchSeq;
    try {
      const data = await api(`/api/search?q=${encodeURIComponent(query)}`);
      if (seq !== searchSeq) return;
      renderSearch(query, data);
    } catch (error) {
      if (seq === searchSeq) closeSearch();
    }
  }

  function highlightSearch(index) {
    searchItems.forEach((item, position) => {
      const active = position === index;
      item.classList.toggle('active', active);
      item.setAttribute('aria-selected', active ? 'true' : 'false');
    });
    if (searchItems[index]) searchItems[index].scrollIntoView({ block: 'nearest' });
  }

  function openSearchItem(item) {
    if (!item) return;
    const href = item.dataset.href || '';
    closeSearch();
    $('global-query').value = '';
    $('global-query').blur();
    navigate(href.replace(/^#/, ''));
  }

  function onSearchKey(event) {
    if (event.key === 'Escape') { closeSearch(); return; }
    if (!searchItems.length) return;
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const step = event.key === 'ArrowDown' ? 1 : -1;
      searchIndex = (searchIndex + step + searchItems.length) % searchItems.length;
      highlightSearch(searchIndex);
      return;
    }
    if (event.key === 'Enter' && searchIndex >= 0) {
      event.preventDefault();
      openSearchItem(searchItems[searchIndex]);
    }
  }

  function bindSearch() {
    const input = $('global-query');
    input.setAttribute('autocomplete', 'off');
    input.setAttribute('role', 'combobox');
    input.setAttribute('aria-expanded', 'false');
    input.setAttribute('aria-controls', 'search-results');
    input.addEventListener('keydown', onSearchKey);
    input.addEventListener('input', () => {
      const query = input.value.trim();
      clearTimeout(searchTimer);
      if (query.length < 2) { closeSearch(); return; }
      searchTimer = setTimeout(() => runSearch(query), 220);
    });
    input.addEventListener('focus', () => {
      const query = input.value.trim();
      if (query.length >= 2) runSearch(query);
    });
    input.addEventListener('blur', () => setTimeout(closeSearch, 160));
    searchPanel().addEventListener('mousedown', event => {
      const item = event.target.closest('[data-href]');
      if (item) { event.preventDefault(); openSearchItem(item); }
    });
  }

  // ------------------------------------------------------------ connection
  async function renderConnection(token) {
    state.connection = await api('/api/connection');
    const alerts = await api('/api/notifications').catch(() => null);
    if (token !== state.routeToken) return;
    const c = state.connection;
    const syncRows = Object.entries(c.sync || {}).map(([scope, value]) => `
      <tr><td>${esc(scope)}</td><td>${value.total}</td><td>${stampCell(value.fetched_at)}</td>
      <td>${value.error ? `<span class="badge rank-C" title="${esc(value.error)}">エラー</span>` : '<span class="badge rank-S">OK</span>'}</td></tr>`).join('');
    setView(`
      ${pageHead('CONNECTION', '接続', '管理者SSOでログインし、管理APIから全テナントのデータを読み取ります。', '')}
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">ADMIN SESSION</p><h2>${c.connected ? 'TUTIに接続済み' : 'TUTIに未接続'}</h2></div>
          ${c.connected ? '<span class="badge rank-S">接続中</span>' : '<span class="badge rank-C">未接続</span>'}</div>
        <div class="tuti-meta">
          <div><span class="muted">ベースURL</span><strong>${esc(c.base_url)}</strong></div>
          <div><span class="muted">接続方法</span><strong>${c.source === 'environment' ? '環境変数 TUTI_ADMIN_SESSION' : '管理者SSO'}</strong></div>
          <div><span class="muted">接続日時</span><strong>${esc(c.connected_at ? formatDateTime(c.connected_at) : '—')}</strong></div>
          <div><span class="muted">最終同期</span><strong>${c.last_sync ? stampCell(c.last_sync) : '未同期'}</strong></div>
        </div>
        <div class="connection-actions">
          ${c.connected ? '<button class="button primary" data-action="sync">今すぐ同期</button>' : ''}
          ${c.connected && c.source !== 'environment' ? '<button class="button" data-action="disconnect">接続を解除</button>' : ''}
          <button class="button ${c.connected ? 'quiet' : 'primary'}" data-action="connect" ${c.env_configured ? 'disabled' : ''}>SSOでログイン</button>
        </div>
        ${c.env_configured ? '<p class="panel-note">TUTI_ADMIN_SESSION が設定されているため、SSOログインは無効です。</p>' : ''}
        <div id="sso-state" role="status"></div>
        <p class="muted">SSOはブラウザで開きます。Passkey再認証が必要な場合があります。認証後、このタブに戻ってください（自動で接続されます）。</p>
        <p class="muted">読み取り専用です。ライセンスの発行・停止、請求の発行・入金は管理センターで操作してください。</p>
      </section>
      <section class="card detail-section">
        <div class="section-head"><div><p class="eyebrow">ALERTS</p><h2>期限間近の通知</h2></div>
          ${alerts && alerts.configured.slack ? '<span class="badge rank-S">Slack</span>' : ''}
          ${alerts && alerts.configured.email ? '<span class="badge rank-S">メール</span>' : ''}
          ${alerts && !alerts.configured.slack && !alerts.configured.email ? '<span class="badge rank-C">未設定</span>' : ''}
        </div>
        ${alerts ? `<div class="tuti-meta">
          <div><span class="muted">しきい値</span><strong>${numberFormat.format(alerts.warn_days)}日以内</strong></div>
          <div><span class="muted">対象</span><strong>期限間近 ${numberFormat.format(alerts.counts.expiring)}件 / 期限切れ ${numberFormat.format(alerts.counts.expired)}件</strong></div>
          <div><span class="muted">再送間隔</span><strong>${numberFormat.format(alerts.min_interval_hours)}時間</strong></div>
          <div><span class="muted">最終通知</span><strong>${esc(alerts.last_sent_at ? formatDateTime(alerts.last_sent_at) : '未送信')}</strong></div>
        </div>
        <div class="connection-actions"><button class="button" data-action="notify-test" ${alerts.configured.slack || alerts.configured.email ? '' : 'disabled'}>テスト通知を送る</button></div>
        <p class="muted">CRM_EXPIRY_WARN_DAYS（既定30日）と CRM_ALERT_SLACK_WEBHOOK / SMTP 設定で有効になります。同期のたびに内容が変わった時だけ通知します。</p>`
          : '<p class="panel-note">通知設定を読み取れませんでした。</p>'}
      </section>
      ${syncRows ? `<section class="card detail-section"><div class="section-head"><div><p class="eyebrow">SYNC</p><h2>同期したデータ</h2></div></div>
        <div class="table-wrap"><table class="data"><thead><tr><th>対象</th><th>件数</th><th>取得日時</th><th>状態</th></tr></thead><tbody>${syncRows}</tbody></table></div>
        ${Object.entries(c.sync || {}).filter(([, value]) => value.error).map(([scope, value]) => `<p class="panel-note">${esc(scope)}: ${esc(value.error)}</p>`).join('')}
      </section>` : ''}`);
  }

  async function startSso() {
    const target = $('sso-state');
    target.textContent = 'ブラウザでSSOを開始しています…';
    const ssoWindow = window.open('about:blank', 'tuti-sso', 'width=520,height=720');
    if (ssoWindow) ssoWindow.document.write('<p style="font:15px system-ui;padding:24px">TUTIのSSOを準備しています…</p>');
    try {
      const flow = await api('/api/connection/start', { method: 'POST', body: JSON.stringify({ base_url: state.connection?.base_url || '' }) });
      if (ssoWindow) ssoWindow.location.replace(flow.url); else window.open(flow.url, 'tuti-sso');
      target.textContent = 'ブラウザで認証を完了してください。';
      const deadline = Date.now() + (flow.expires_in || 300) * 1000;
      while (Date.now() < deadline) {
        await new Promise(resolve => setTimeout(resolve, 1500));
        const status = await api(`/api/connection/poll?state=${encodeURIComponent(flow.state)}`);
        if (status.status === 'connected') {
          toast('TUTIに接続しました');
          state.connection = await api('/api/connection');
          await api('/api/sync', { method: 'POST' });
          navigate('/dashboard');
          route();
          return;
        }
        if (status.status === 'error' || status.status === 'expired' || status.status === 'unknown') {
          target.textContent = 'SSOを完了できませんでした。もう一度お試しください。';
          return;
        }
      }
      target.textContent = 'SSOがタイムアウトしました。もう一度お試しください。';
    } catch (error) {
      target.textContent = error.message;
    }
  }

  async function syncAll() {
    if (!state.connection?.connected) { navigate('/connection'); return; }
    try {
      toast('同期しています…');
      const result = await api('/api/sync', { method: 'POST' });
      const changes = digestSummary(result.changes);
      toast(result.ok
        ? `同期しました（契約先 ${result.counts.tenants} / ライセンス ${result.counts.licenses} / 請求 ${result.counts.invoices}）`
          + (changes ? ` · 変化 ${changes}` : ' · 変化なし')
        : '一部のデータを取得できませんでした', !result.ok);
      state.tenantOptions = [];
      state.connection = await api('/api/connection');
      await route();
    } catch (error) {
      toast(error.message, true);
      if (String(error.message).includes('接続していません')) navigate('/connection');
    }
  }

  function onViewClick(event) {
    const sortButton = event.target.closest('[data-href]');
    if (sortButton && sortButton.tagName === 'BUTTON' && sortButton.dataset.href) {
      navigate(sortButton.dataset.href.replace(/^#/, ''));
      return;
    }
    const copyNode = event.target.closest('[data-copy]');
    if (copyNode) {
      copyText(copyNode.dataset.copy, copyNode.dataset.copyLabel);
      return;
    }
    const pageButton = event.target.closest('[data-page]');
    if (pageButton) {
      const { path, params } = parseRoute();
      params.set('page', pageButton.dataset.page);
      navigate(`${path}?${params.toString()}`);
      return;
    }
    const paymentsButton = event.target.closest('[data-payments]');
    if (paymentsButton) {
      paymentsButton.disabled = true;
      showPayments(paymentsButton.dataset.payments, false).finally(() => { paymentsButton.disabled = false; });
      return;
    }
    const cancelStatus = event.target.closest('[data-cancel-status]');
    if (cancelStatus) {
      const status = cancelStatus.dataset.status;
      cancelStatus.disabled = true;
      api(`/api/cancellations/${cancelStatus.dataset.cancelStatus}/status`, {
        method: 'POST', body: JSON.stringify({ status })
      }).then(() => {
        toast(status === 'done' ? '解約済みにしました' : status === 'withdrawn' ? '解約を撤回しました' : '解約予定に戻しました');
        route();
      }).catch(error => { toast(error.message, true); cancelStatus.disabled = false; });
      return;
    }
    const cancelDelete = event.target.closest('[data-cancel-delete]');
    if (cancelDelete) {
      if (!confirm('この解約記録を削除しますか？')) return;
      cancelDelete.disabled = true;
      api(`/api/cancellations/${cancelDelete.dataset.cancelDelete}`, { method: 'DELETE' })
        .then(() => { toast('解約記録を削除しました'); route(); })
        .catch(error => { toast(error.message, true); cancelDelete.disabled = false; });
      return;
    }
    const noteDelete = event.target.closest('[data-note-delete]');
    if (noteDelete) {
      if (!confirm('このメモを削除しますか？')) return;
      noteDelete.disabled = true;
      api(`/api/tenants/${noteDelete.dataset.tenant}/notes/${noteDelete.dataset.noteDelete}`, { method: 'DELETE' })
        .then(() => { toast('メモを削除しました'); route(); })
        .catch(error => { toast(error.message, true); noteDelete.disabled = false; });
      return;
    }
    const button = event.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'stripe-refresh') {
      button.disabled = true;
      toast('決済状態を再確認しています…');
      api('/api/stripe/refresh', { method: 'POST', body: JSON.stringify({ limit: 20 }) })
        .then(result => {
          const stuck = (result.mismatches || []).length;
          toast(stuck ? `${result.checked}件を確認し、差異が${stuck}件あります` : `${result.checked}件を確認しました（差異なし）`, stuck > 0);
          route();
        })
        .catch(error => { toast(error.message, true); button.disabled = false; });
      return;
    }
    if (action === 'reload') { route(); return; }
    if (action === 'probe') {
      button.disabled = true;
      toast('本番ノードを確認しています…');
      api('/api/production/health?refresh=1')
        .then(result => {
          state.production = result;
          const down = result.nodes.filter(node => !node.ok).map(node => node.name);
          toast(down.length ? `要確認: ${down.join(', ')}` : '全ノード正常です', down.length > 0);
          route();
        })
        .catch(error => { toast(error.message, true); button.disabled = false; });
      return;
    }
    if (action === 'sync') { button.disabled = true; syncAll(); return; }    if (action === 'connect') { button.disabled = true; startSso(); return; }
    if (action === 'notify-test') {
      button.disabled = true;
      api('/api/notifications/test', { method: 'POST' })
        .then(result => {
          toast(`通知を送信しました（期限間近 ${result.counts.expiring}件 / 期限切れ ${result.counts.expired}件）`);
          route();
        })
        .catch(error => { toast(error.message, true); button.disabled = false; });
      return;
    }
    if (action === 'disconnect') {
      api('/api/connection/disconnect', { method: 'POST' }).then(() => {
        toast('接続を解除しました');
        state.connection = { connected: false };
        route();
      }).catch(error => toast(error.message, true));
    }
  }

  function onViewSubmit(event) {
    const cancelForm = event.target.closest('form[data-cancel-form]');
    if (cancelForm) {
      event.preventDefault();
      const data = new FormData(cancelForm);
      const submit = cancelForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      api('/api/cancellations', { method: 'POST', body: JSON.stringify({
        tenant_id: Number(cancelForm.dataset.tenant),
        effective_date: String(data.get('effective_date') || '').trim(),
        reason: String(data.get('reason') || '').trim(),
        note: String(data.get('note') || '').trim()
      }) }).then(() => { toast('解約予定を登録しました'); route(); })
        .catch(error => { toast(error.message, true); submit.disabled = false; });
      return;
    }
    const noteForm = event.target.closest('form[data-note-form]');
    if (noteForm) {
      event.preventDefault();
      const body = String(new FormData(noteForm).get('body') || '').trim();
      if (!body) { toast('メモを入力してください', true); return; }
      const submit = noteForm.querySelector('button[type="submit"]');
      submit.disabled = true;
      api(`/api/tenants/${noteForm.dataset.tenant}/notes`, {
        method: 'POST', body: JSON.stringify({ body })
      }).then(() => { toast('メモを追加しました'); route(); })
        .catch(error => { toast(error.message, true); submit.disabled = false; });
      return;
    }
    const form = event.target.closest('form[data-filter]');
    if (!form) return;
    event.preventDefault();
    const data = new FormData(form);
    const params = new URLSearchParams();
    for (const [key, value] of data.entries()) {
      if (String(value).trim()) params.set(key, String(value).trim());
    }
    navigate(`/${form.dataset.filter}?${params.toString()}`);
  }

  init();
})();
