/* QuicPanel 前端：原生 JS，无构建步骤 */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const state = {
  me: null,
  view: 'dashboard',
  files: { path: '' },
  php: { version: null },
  metrics: [],
};

/* ------------------------------------------------------------------ 基础 */
async function api(path, { method = 'GET', body, form } = {}) {
  const opts = { method, headers: {}, credentials: 'same-origin' };
  if (method !== 'GET') opts.headers['X-Requested-With'] = 'QuicPanel';
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json';
    opts.body = JSON.stringify(body);
  }
  if (form) opts.body = form;
  const ctl = new AbortController();
  const timer = setTimeout(() => ctl.abort(), 25000);   /* 防止单个请求把界面卡死 */
  opts.signal = ctl.signal;
  (state.inflight || (state.inflight = [])).push(ctl);
  let res;
  try { res = await fetch('/api' + path, opts); }
  catch (e) { throw new Error(e.name === 'AbortError' ? '请求超时，请重试' : '网络错误：' + e.message); }
  finally {
    clearTimeout(timer);
    const i = (state.inflight || []).indexOf(ctl);
    if (i >= 0) state.inflight.splice(i, 1);
  }
  if (res.status === 401) {
    showLogin();
    throw new Error('未登录');
  }
  const text = await res.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { detail: text }; }
  if (!res.ok) throw new Error((data && (data.detail || data.error)) || `请求失败 ${res.status}`);
  return data;
}

function toast(msg, type = 'ok', ms = 3200) {
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = msg;
  $('#toasts').appendChild(el);
  setTimeout(() => el.remove(), ms);
}

function fmtBytes(n) {
  if (n === null || n === undefined) return '—';
  const u = ['B', 'KB', 'MB', 'GB', 'TB'];
  let i = 0;
  while (n >= 1024 && i < u.length - 1) { n /= 1024; i++; }
  return n.toFixed(i ? 1 : 0) + u[i];
}
function fmtUptime(sec) {
  const d = Math.floor(sec / 86400), h = Math.floor(sec % 86400 / 3600), m = Math.floor(sec % 3600 / 60);
  return d ? `${d} 天 ${h} 小时` : h ? `${h} 小时 ${m} 分` : `${m} 分钟`;
}
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
const badge = (text, cls = '') => `<span class="badge ${cls}">${esc(text)}</span>`;

/* ------------------------------------------------------------------ 图标 */
const ICONS = {
  grid: 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z',
  globe: 'M12 3a9 9 0 100 18 9 9 0 000-18zM3 12h18M12 3c2.5 3 2.5 15 0 18M12 3c-2.5 3-2.5 15 0 18',
  shield: 'M12 3l7 3v5.6c0 4.2-2.9 7.4-7 9.4-4.1-2-7-5.2-7-9.4V6zM9 12l2.2 2.2L15.5 10',
  db: 'M4 6c0-1.7 3.6-3 8-3s8 1.3 8 3-3.6 3-8 3-8-1.3-8-3zM4 6v12c0 1.7 3.6 3 8 3s8-1.3 8-3V6M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3',
  code: 'M8 6l-5 6 5 6M16 6l5 6-5 6',
  lock: 'M6 10V7a6 6 0 1112 0v3M5 10h14v10H5z',
  folder: 'M3 7a2 2 0 012-2h4l2 2h8a2 2 0 012 2v8a2 2 0 01-2 2H5a2 2 0 01-2-2z',
  clock: 'M12 7v5l3 2M12 3a9 9 0 100 18 9 9 0 000-18z',
  cpu: 'M9 3v2M15 3v2M9 19v2M15 19v2M3 9h2M3 15h2M19 9h2M19 15h2M5 5h14v14H5zM9 9h6v6H9z',
  refresh: 'M20 11a8 8 0 10-2.3 5.7M20 5v6h-6',
  sliders: 'M4 7h10M18 7h2M4 12h4M12 12h8M4 17h13M21 17h-1M14 5v4M8 10v4M17 15v4',
  zap: 'M13 2L5 14h6l-1 8 8-12h-6l1-8z',
  phone: 'M7 2h10a1 1 0 011 1v18a1 1 0 01-1 1H7a1 1 0 01-1-1V3a1 1 0 011-1zM10 19h4',
  gear: 'M12 15a3 3 0 100-6 3 3 0 000 6zM19 12c0-.6-.1-1.1-.2-1.6l1.7-1.3-2-3.4-2 .8c-.8-.6-1.7-1-2.6-1.3L13.5 3h-4l-.4 2.2c-1 .3-1.8.7-2.6 1.3l-2-.8-2 3.4 1.7 1.3c-.1.5-.2 1-.2 1.6s.1 1.1.2 1.6L2.5 14.6l2 3.4 2-.8c.8.6 1.7 1 2.6 1.3l.4 2.2h4l.4-2.2c1-.3 1.8-.7 2.6-1.3l2 .8 2-3.4-1.7-1.3c.1-.5.2-1 .2-1.6z',
};
const icon = name => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7"
  stroke-linecap="round" stroke-linejoin="round"><path d="${ICONS[name] || ICONS.grid}"/></svg>`;

const NAV = [
  { id: 'dashboard', label: '概览', icon: 'grid' },
  { id: 'sites', label: '网站', icon: 'globe' },
  { id: 'waf', label: 'WAF 防火墙', icon: 'shield' },
  { id: 'app', label: '打包 App', icon: 'phone' },
  { id: 'mysql', label: '数据库', icon: 'db' },
  { id: 'php', label: 'PHP', icon: 'code' },
  { id: 'redis', label: 'Redis', icon: 'zap' },
  { id: 'certs', label: '证书', icon: 'lock' },
  { id: 'files', label: '文件', icon: 'folder' },
  { id: 'cron', label: '计划任务', icon: 'clock' },
  { id: 'system', label: '系统', icon: 'cpu' },
  { id: 'optimize', label: '优化', icon: 'sliders' },
  { id: 'updates', label: '更新', icon: 'refresh' },
  { id: 'settings', label: '设置', icon: 'gear' },
];

/* ------------------------------------------------------------------ 弹层 */
function openModal({ title, body, okText = '确定', cancelText = '取消', wide = false, onOk, onShow, hideFoot = false }) {
  const root = $('#modal-root');
  root.innerHTML = `
    <div class="overlay">
      <div class="sheet ${wide ? 'wide' : ''}">
        <div class="sheet-head"><h3>${esc(title)}</h3><div class="x">×</div></div>
        <div class="sheet-body">${body}</div>
        ${hideFoot ? '' : `<div class="sheet-foot">
          <button class="btn ghost" data-cancel>${esc(cancelText)}</button>
          <button class="btn primary" data-ok>${esc(okText)}</button>
        </div>`}
      </div>
    </div>`;
  const close = () => { root.innerHTML = ''; };
  const sheet = $('.sheet', root);
  if (onShow) { try { onShow(sheet); } catch (e) { console.error(e); } }
  $('.x', sheet).onclick = close;
  $$('[data-cancel]', sheet).forEach(b => b.onclick = close);
  $$('[data-ok]', sheet).forEach(b => b.onclick = async () => {
    if (!onOk) return close();
    b.disabled = true;
    const old = b.textContent;
    b.innerHTML = '<span class="spin"></span>';
    try {
      const keep = await onOk(sheet);
      if (keep !== false) close();
    } catch (e) {
      toast(e.message, 'err', 5000);
    } finally {
      b.disabled = false;
      b.textContent = old;
    }
  });
  return { sheet, close };
}

function confirmBox(text, onOk, okText = '确定') {
  openModal({ title: '确认操作', body: `<div style="line-height:1.8">${text}</div>`, okText, onOk });
}

async function watchTask(taskId, title, onDone) {
  const { sheet } = openModal({
    title, hideFoot: true, wide: true,
    body: `<div class="card-actions" style="margin-bottom:10px">
             <span class="badge mono" id="t-state">运行中</span>
             <span class="mono muted" id="t-pct">0%</span></div>
           <div class="bar"><i id="t-bar" style="width:0%"></i></div>
           <pre class="code" id="t-log" style="margin-top:12px;min-height:220px">正在启动…</pre>
           <div class="card-actions" style="margin-top:10px">
             <button class="btn sm ghost" id="t-cancel">取消任务</button>
             <button class="btn sm" id="t-close">关闭窗口</button></div>`,
  });
  $('#t-close', sheet).onclick = () => sheet.closest('.overlay').remove();
  $('#t-cancel', sheet).onclick = async () => {
    try { await api(`/tasks/${taskId}/cancel`, { method: 'POST' }); toast('已请求取消'); }
    catch (e) { toast(e.message, 'err'); }
  };
  const timer = setInterval(async () => {
    if (!document.body.contains(sheet)) { clearInterval(timer); return; }
    try {
      const t = await api(`/tasks/${taskId}`);
      $('#t-bar', sheet).style.width = (t.progress || 0) + '%';
      $('#t-pct', sheet).textContent = (t.progress || 0) + '%';
      const st = $('#t-state', sheet);
      st.textContent = t.status === 'running' ? '运行中' : t.status === 'done' ? '完成' : '失败';
      st.className = 'badge mono ' + (t.status === 'done' ? 'ok' : t.status === 'failed' ? 'danger' : 'blue');
      st.textContent += t.message ? ` · ${t.message}` : '';
      const log = $('#t-log', sheet);
      const atBottom = log.scrollTop + log.clientHeight >= log.scrollHeight - 40;
      log.textContent = t.log || '…';
      if (atBottom) log.scrollTop = log.scrollHeight;
      if (t.status !== 'running') {
        clearInterval(timer);
        toast(t.status === 'done' ? `${title} 完成` : `${title} 失败：${t.message}`,
              t.status === 'done' ? 'ok' : 'err', 6000);
        if (t.status === 'done' && onDone) onDone();
      }
    } catch { clearInterval(timer); }
  }, 1200);
}

/* ------------------------------------------------------------------ 登录 */
function showLogin() {
  $('#login').hidden = false;
  $('#shell').hidden = true;
}
function showApp() {
  $('#login').hidden = true;
  $('#shell').hidden = false;
}

$('#login-form').addEventListener('submit', async ev => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  $('#login-err').textContent = '';
  try {
    await api('/login', { method: 'POST', body: { username: f.get('username'), password: f.get('password') } });
    await boot();
  } catch (e) {
    $('#login-err').textContent = e.message;
  }
});

$('#btn-logout').onclick = async () => {
  try { await api('/logout', { method: 'POST' }); } catch {}
  showLogin();
};

/* ------------------------------------------------------------- 扫码登录 */
let qrTimer = null, qrCtx = null;
function stopQr() {
  if (qrTimer) { clearInterval(qrTimer); qrTimer = null; }
  if (qrCtx) { clearInterval(qrCtx); qrCtx = null; }
}
async function startQr() {
  stopQr();
  $('#qr-tip').textContent = '正在生成二维码…';
  try {
    const d = await api('/qr/new');
    if (!d.svg) { $('#qr-tip').textContent = '服务端没装 segno，装一下依赖再试'; return; }
    $('#qr-img').src = d.svg;
    let left = d.ttl;
    $('#qr-tip').textContent = `手机扫码确认 · ${left} 秒内有效`;
    qrTimer = setInterval(() => {
      left -= 1;
      if (left <= 0) { $('#qr-tip').textContent = '二维码已过期，点「刷新二维码」'; stopQr(); return; }
      $('#qr-tip').textContent = `手机扫码确认 · ${left} 秒内有效`;
    }, 1000);
    qrCtx = setInterval(async () => {
      try {
        const r = await api(`/qr/poll?id=${encodeURIComponent(d.id)}&k=${encodeURIComponent(d.secret)}`);
        if (r.status === 'approved') { stopQr(); await boot(); }
        else if (r.status === 'expired' || r.status === 'gone') { stopQr(); $('#qr-tip').textContent = '二维码已过期，点「刷新二维码」'; }
      } catch (e) { /* 轮询失败不打断 */ }
    }, 1800);
  } catch (e) {
    $('#qr-tip').textContent = '生成失败：' + e.message;
  }
}
$$('.lg-tab').forEach(b => b.onclick = () => {
  $$('.lg-tab').forEach(x => x.classList.toggle('on', x === b));
  const qr = b.dataset.lg === 'qr';
  $('#lg-qr').hidden = !qr;
  $('#login-form').querySelectorAll('.field, button.block').forEach(el => el.style.display = qr ? 'none' : '');
  if (qr) startQr(); else stopQr();
});
if ($('#qr-refresh')) $('#qr-refresh').onclick = startQr;
if ($('#hdr-report')) $('#hdr-report').onclick = () => { location.hash = 'report'; };

/* ------------------------------------------------------------------ 框架 */
function renderNav() {
  $('#nav').innerHTML = NAV.map(n =>
    `<div class="nav-item ${state.view === n.id ? 'active' : ''}" data-go="${n.id}">
       ${icon(n.icon)}<span>${n.label}</span></div>`).join('');
  $$('#nav .nav-item').forEach(el => el.onclick = () => { location.hash = el.dataset.go; });
}

function connProto() {
  // 浏览器能拿到的真实连接协议（Chromium/Firefox 都支持 nextHopProtocol）
  const nav = performance.getEntriesByType('navigation')[0] || {};
  const p = (nav.nextHopProtocol || '').toLowerCase();
  if (!p) return '';
  if (p.includes('h3') || p.includes('quic')) return 'h3';
  if (p.includes('h2')) return 'h2';
  return 'http/1.1';
}

function paintProto() {
  const nh = connProto();
  const b = $('#top-proto');
  if (!b) return;
  if (!nh) { b.hidden = true; return; }
  const label = { h3: 'H3', h2: 'H2', 'http/1.1': 'H1' }[nh] || nh;
  b.hidden = false;
  b.className = 'badge ' + (nh === 'h3' ? 'h3' : 'mono');
  b.textContent = label;
  b.title = '当前页面连接协议：' + nh + (nh === 'h3'
    ? '（HTTP/3 / QUIC 已生效）'
    : '（首次访问会先走 ' + nh + '，拿到 Alt-Svc 后自动升级 h3）');
}

async function boot() {
  state.me = await api('/me');
  showApp();
  paintProto();
  $('#brand-ver').textContent = 'v' + state.me.version;
  $('#top-user').textContent = state.me.user;
  $('#top-demo').hidden = !state.me.demo;
  if (state.me.pending_updates) {
    const b = $('#top-update');
    b.hidden = false;
    b.className = 'badge warn';
    b.textContent = state.me.pending_updates + ' 个更新';
    b.onclick = () => { location.hash = 'updates'; };
  }
  api('/overview').then(refreshFoot).catch(() => {});   /* 底栏主机名/HTTP3 状态与当前页无关 */
  if (!location.hash) location.hash = 'dashboard';   /* hashchange 会触发首次渲染 */
  else await route();
}

async function refreshFoot(d) {
  $('#foot-host').textContent = d.hostname || '—';
  const h3 = d.http3 || {};
  $('#foot-h3').innerHTML = h3.enabled
    ? badge('HTTP/3 已启用', 'h3')
    : badge('HTTP/3 未启用', 'warn');
  $('#top-update').hidden = !d.pending_updates;
  if (d.pending_updates) {
    const b = $('#top-update');
    b.className = 'badge warn';
    b.textContent = d.pending_updates + ' 个更新';
    b.onclick = () => { location.hash = 'updates'; };
  }
}

const TITLES = {
  dashboard: ['概览', '服务器与协议栈状态'],
  sites: ['网站', '域名 / TLS / HTTP3'],
  waf: ['WAF 防火墙', 'nginx 原生规则 · WordPress 专属'],
  app: ['打包 App', '站点转安卓 APK / 环境自检'],
  mysql: ['数据库', 'MySQL 实例与库表'],
  php: ['PHP', '多版本与扩展'],
  redis: ['Redis', '缓存 / 会话 / 队列'],
  certs: ['证书', '签发与到期'],
  files: ['文件', '/www/wwwroot'],
  cron: ['计划任务', '/etc/cron.d/quicpanel'],
  system: ['系统', '端口 / 防火墙 / 自检'],
  optimize: ['优化', 'Nginx / PHP / MySQL / 内核'],
  updates: ['更新', '面板与组件版本'],
  settings: ['设置', '安全与更新源'],
  report: ['监控报表', '流量来路 · IP 统计 · 属地'],
};

function abortInflight() {
  // 切页就把上一页还没回来的请求掐掉：晚到的响应既不该覆盖当前页，
  // 也没必要继续占着浏览器的那几个连接
  (state.inflight || []).forEach(c => { try { c.abort(); } catch (e) {} });
  state.inflight = [];
}

async function route() {
  const token = (state.rt = (state.rt || 0) + 1);
  abortInflight();
  const id = (location.hash || '#dashboard').slice(1).split('?')[0];
  state.view = TITLES[id] ? id : 'dashboard';
  const [title, sub] = TITLES[state.view];
  $('#page-title').textContent = title;
  $('#page-sub').textContent = sub;
  renderNav();
  $('#sidebar').classList.remove('open');
  // 换一个全新的 #view 节点：上一个页面还没回来的请求即使晚到，也只是写进
  // 已经脱离文档的旧节点，不会把当前页覆盖掉（快速点导航时最常见的错页/一直转圈）
  const old = $('#view');
  const fresh = document.createElement('div');
  fresh.id = 'view';
  fresh.className = old ? old.className : '';
  fresh.innerHTML = '<div class="empty"><span class="spin"></span> 加载中…</div>';
  if (old) old.replaceWith(fresh); else document.querySelector('#main-inner, .main').appendChild(fresh);
  try {
    await VIEWS[state.view]();
  } catch (e) {
    if (token === state.rt) fresh.innerHTML = `<div class="empty">加载失败：${esc(e.message)}</div>`;
  }
}
window.addEventListener('hashchange', route);

/* ------------------------------------------------------------------ 概览 */
const VIEWS = {};

VIEWS.dashboard = async () => {
  const d = await api('/overview');
  refreshFoot(d);
  const h3 = d.http3 || {};
  const svc = d.services || [];
  const memPct = d.memory.percent, cpuPct = d.cpu.percent, diskPct = d.disk.percent;
  const cls = p => p > 88 ? 'danger' : p > 70 ? 'warn' : '';

  $('#view').innerHTML = `
    <div class="grid g4">
      <div class="card">
        <div class="stat-label">CPU 使用率</div>
        <div class="stat-value" id="m-cpu">${cpuPct.toFixed(0)}<small>%</small></div>
        <div class="bar ${cls(cpuPct)}"><i style="width:${cpuPct}%"></i></div>
        <div class="stat-foot">${d.cpu.cores} 核 · 负载 ${d.cpu.load.join(' / ')}</div>
      </div>
      <div class="card">
        <div class="stat-label">内存</div>
        <div class="stat-value" id="m-mem">${memPct.toFixed(0)}<small>%</small></div>
        <div class="bar blue ${cls(memPct)}"><i style="width:${memPct}%"></i></div>
        <div class="stat-foot">${fmtBytes(d.memory.used)} / ${fmtBytes(d.memory.total)}</div>
      </div>
      <div class="card">
        <div class="stat-label">磁盘 /</div>
        <div class="stat-value" id="m-disk">${diskPct.toFixed(0)}<small>%</small></div>
        <div class="bar warn ${cls(diskPct)}"><i style="width:${diskPct}%"></i></div>
        <div class="stat-foot">${fmtBytes(d.disk.used)} / ${fmtBytes(d.disk.total)}</div>
      </div>
      <div class="card">
        <div class="stat-label">运行时长</div>
        <div class="stat-value">${fmtUptime(d.uptime)}</div>
        <div class="stat-foot">${esc(d.distro)} · ${esc(d.arch)}</div>
      </div>
    </div>

    <div class="grid g2" style="margin-top:14px">
      <div class="card">
        <div class="card-head">
          <div class="card-title">HTTP/3 状态</div>
          <div class="card-actions">${badge(h3.enabled ? 'QUIC 就绪' : '需要安装', h3.enabled ? 'ok' : 'warn')}</div>
        </div>
        <div class="h3-hero">
          <div class="h3-ring ${h3.enabled ? '' : 'off'}">${h3.enabled ? 'H3' : '—'}</div>
          <div class="kv">
            <div><b>Nginx</b><span>${esc(h3.nginx_version || '未安装')}</span></div>
            <div><b>OpenSSL</b><span>${esc(h3.openssl || '—')}</span></div>
            <div><b>UDP 443</b><span>${h3.udp_listening ? '监听中 ✓' : '未监听'}</span></div>
            <div><b>H3 站点</b><span>${h3.sites} 个</span></div>
          </div>
        </div>
        <div class="stat-foot" style="margin-top:12px">${esc(h3.hint || '')}</div>
        ${h3.enabled ? '' : `<button class="btn primary block" id="btn-install-nginx" style="margin-top:12px">安装最新 Nginx（含 HTTP/3）</button>`}
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">服务状态</div>
          <div class="card-actions"><button class="btn sm ghost" id="btn-check-svc">刷新</button></div></div>
        <div class="list-plain">
          ${svc.map(s => `<div class="list-row">
            <span class="dot ${s.active ? 'on' : 'off'}"></span>
            <div style="flex:1"><div>${esc(s.name)}</div>
              <div class="muted" style="font-size:11.5px">${esc(s.detail || '')}</div></div>
            <span class="mono muted">${esc(s.version || '-')}</span>
            ${badge(s.active ? '运行' : '停止', s.active ? 'ok' : 'danger')}
          </div>`).join('')}
        </div>
      </div>
    </div>

    <div class="grid g2" style="margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">最近任务</div>
          <div class="card-actions"><span class="muted">站点 ${d.sites.total} · HTTP/3 ${d.sites.http3} · 数据库 ${d.dbs}</span></div></div>
        ${(d.tasks || []).length ? d.tasks.map(t => `
          <div class="task-row">
            <span class="dot ${t.status === 'running' ? 'on' : t.status === 'done' ? 'on' : 'off'}"></span>
            <div style="flex:1"><div class="task-name">${esc(t.title)}</div>
              <div class="task-meta">${esc(t.status)} · ${esc(t.message || '')}</div></div>
            <span class="mono muted">${t.progress}%</span>
          </div>`).join('') : '<div class="empty">还没有后台任务</div>'}
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">快捷操作</div></div>
        <div class="grid" style="grid-template-columns:1fr 1fr;gap:10px">
          <button class="btn" data-go="sites">＋ 新建站点</button>
          <button class="btn" data-go="mysql">＋ 新建数据库</button>
          <button class="btn" data-go="php">安装 PHP</button>
          <button class="btn" data-go="updates">检查更新</button>
        </div>
        <div class="stat-foot" style="margin-top:14px">
          主机 ${esc(d.hostname)} · 内核 ${esc(d.kernel)} · 进程 ${d.processes}
        </div>
        <div class="stat-foot">数据目录 /www/server/panel · 站点 /www/wwwroot</div>
      </div>
    </div>`;

  $$('[data-go]', $('#view')).forEach(b => b.onclick = () => { location.hash = b.dataset.go; });
  $('#btn-check-svc')?.addEventListener('click', route);
  $('#btn-install-nginx')?.addEventListener('click', () => {
    confirmBox('将从 nginx.org 官方仓库安装最新 mainline，并校验 http_v3 模块。继续？', async () => {
      const r = await api('/updates/component', { method: 'POST', body: { kind: 'nginx' } });
      watchTask(r.task_id, '安装 Nginx（HTTP/3）', route);
    }, '开始安装');
  });
};

/* ------------------------------------------------------------------ 网站 */
VIEWS.sites = async () => {
  const [d, php] = await Promise.all([api('/sites'), api('/php')]);
  const phpVers = (php.versions || []).map(v => v.version);
  const h3ok = d.nginx && d.nginx.http_v3;
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head">
        <div class="card-title">站点列表</div>
        <div class="card-actions">
          ${h3ok ? badge('Nginx 支持 HTTP/3', 'ok') : badge('Nginx 未带 http_v3', 'danger')}
          <button class="btn sm ghost" id="btn-reload-nginx">重载 Nginx</button>
          <button class="btn primary sm" id="btn-new-site">＋ 新建站点</button>
        </div>
      </div>
      ${d.sites.length ? `<table class="tbl">
        <thead><tr><th>站点</th><th>域名</th><th>类型</th><th>PHP</th><th>TLS</th><th>HTTP/3</th><th></th></tr></thead>
        <tbody>${d.sites.map(s => `<tr data-id="${s.id}">
          <td><div>${esc(s.name)}</div><div class="muted mono" style="font-size:11px">${esc(s.root)}</div></td>
          <td class="mono">${esc(s.domains)}</td>
          <td>${badge(s.kind, 'blue')}</td>
          <td class="mono">${esc(s.php_version || '-')}</td>
          <td>${s.ssl ? badge('已开启', 'ok') : badge('未开启')}</td>
          <td>${s.h3_live ? badge('H3', 'h3') : s.http3 ? badge('待生效', 'warn') : badge('关闭')}</td>
          <td class="actions"><div class="row-actions">
            <button class="btn sm ghost" data-act="detail">配置</button>
            <button class="btn sm ghost" data-act="log">日志</button>
            <button class="btn sm danger" data-act="del">删除</button>
          </div></td></tr>`).join('')}</tbody></table>`
      : '<div class="empty">还没有站点，点右上角「新建站点」开始</div>'}
    </div>`;

  $('#btn-reload-nginx').onclick = async () => {
    const r = await api('/nginx/reload', { method: 'POST' });
    toast(r.ok ? 'Nginx 已重载' : '重载失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 5000);
    if (!r.ok) openModal({ title: 'nginx -t 输出', body: `<pre class="code">${esc(r.output || '')}</pre>`, hideFoot: true });
  };
  $('#btn-new-site').onclick = () => siteForm(null, { ...d, phpVers });

  $$('#view tbody tr').forEach(tr => {
    const id = Number(tr.dataset.id);
    const site = d.sites.find(s => s.id === id);
    $('[data-act="detail"]', tr).onclick = () => siteDetail(site, { ...d, phpVers });
    $('[data-act="log"]', tr).onclick = () => siteLogs(site);
    $('[data-act="del"]', tr).onclick = () => confirmBox(
      `删除站点 <b>${esc(site.name)}</b>？<br>默认保留站点文件，可在弹窗里勾选一并删除。`,
      async () => { await api(`/sites/${id}`, { method: 'DELETE' }); toast('已删除'); route(); }, '删除站点');
  });
};

const TLS_VERS = ['1.0', '1.1', '1.2', '1.3'];
const tlsOn = (site, v) => site
  ? (site.tls_versions || '1.1,1.2,1.3').split(',').map(x => x.trim()).includes(v)
  : v !== '1.0';

function siteForm(site, meta) {
  const phpVers = (meta && meta.phpVers) || [];
  const isNew = !site;
  const rwPresets = meta.rewrite_presets || (meta.rewrites || ['none']).map(k => ({ key: k, title: k }));
  const body = `
    <div class="grid g2" style="gap:0 16px">
      <div class="field"><label>站点名称（英文/数字）</label>
        <input type="text" id="f-name" value="${esc(site?.name || '')}" placeholder="mysite" ${isNew ? '' : 'disabled'}></div>
      <div class="field"><label>域名（多个用空格分隔）</label>
        <input type="text" id="f-domains" value="${esc(site?.domains || '')}" placeholder="example.com www.example.com"></div>
      <div class="field"><label>站点类型</label>
        <select id="f-kind">
          <option value="php" ${site?.kind === 'php' || isNew ? 'selected' : ''}>PHP 站点</option>
          <option value="static" ${site?.kind === 'static' ? 'selected' : ''}>纯静态</option>
          <option value="proxy" ${site?.kind === 'proxy' ? 'selected' : ''}>反向代理</option>
        </select></div>
      <div class="field" id="f-php-wrap"><label>PHP 版本</label>
        <select id="f-php">${(phpVers.length ? phpVers : ['8.6']).map(v =>
          `<option ${site?.php_version === v ? 'selected' : ''}>${esc(v)}</option>`).join('')}</select></div>
      <div class="field" id="f-proxy-wrap"><label>反代目标（仅反代站点）</label>
        <input type="text" id="f-proxy" value="${esc(site?.proxy_pass || '')}" placeholder="http://127.0.0.1:3000"></div>
      <div class="field"><label>伪静态</label>
        <select id="f-rewrite">${rwPresets.map(r =>
          `<option value="${r.key}" data-kind="${esc((r.kinds || ['php']).join(','))}" ${site?.rewrite === r.key ? 'selected' : ''}>${esc(r.title)}</option>`).join('')}</select>
        <div class="stat-foot" style="margin-top:4px" id="f-rewrite-note">伪静态会接管 location /，按站点类型自动过滤不相容的预设</div></div>
    </div>
    <div class="card tight" style="margin-top:4px">
      <div class="grid g3" style="gap:12px">
        <label class="switch"><input type="checkbox" id="f-ssl" ${site?.ssl ? 'checked' : ''}><i></i><span>开启 SSL</span></label>
        <label class="switch"><input type="checkbox" id="f-http3" ${site?.http3 !== 0 ? 'checked' : ''}><i></i><span>开启 HTTP/3</span></label>
        <label class="switch"><input type="checkbox" id="f-force" ${site?.force_https ? 'checked' : ''}><i></i><span>强制 HTTPS</span></label>
      </div>
      <div class="tls-pick" style="margin-top:12px">
        <div class="tls-pick-head">TLS 版本（逐个开关，1.0–1.3 可同时允许）</div>
        <div class="chip-row" id="f-tls">
          ${TLS_VERS.map(v => `<label class="chip tls-chip ${tlsOn(site, v) ? 'on' : ''}" data-v="${v}">
            <input type="checkbox" ${tlsOn(site, v) ? 'checked' : ''}> TLS ${v}</label>`).join('')}
        </div>
        <div class="stat-foot" id="f-tls-note" style="margin-top:6px"></div>
      </div>
      <div class="stat-foot" style="margin-top:8px">
        勾了 HTTP/3 但没证书时，面板会先签一张自签证书让 QUIC 跑起来；拿到正式证书后可在「证书」页替换。
      </div>
    </div>`;

  const syncRewrite = sheet => {
    const kind = $('#f-kind', sheet).value;
    let firstOk = null, curOk = false;
    $$('#f-rewrite option', sheet).forEach(o => {
      const kinds = (o.dataset.kind || 'php').split(',');
      const on = kinds.includes(kind);
      o.hidden = !on; o.disabled = !on;
      if (on && !firstOk) firstOk = o;
      if (on && o.selected) curOk = true;
    });
    if (!curOk && firstOk) firstOk.selected = true;
    const sel = $('#f-rewrite', sheet);
    $('#f-rewrite-note', sheet).textContent = kind === 'php'
      ? 'PHP 站可选全部预设；带 location / 的预设会自动接管站点根路由'
      : (kind === 'static' ? '静态站只能选「不使用 / 单页应用 SPA」（其他预设要 PHP 解释器）'
                          : '反代站的请求全给后端，伪静态只能用「不使用」');
    if (kind === 'proxy') { sel.value = 'none'; }
    $('#f-php-wrap', sheet).style.display = kind === 'php' ? '' : 'none';
    $('#f-proxy-wrap', sheet).style.display = kind === 'proxy' ? '' : 'none';
  };

  openModal({
    title: isNew ? '新建站点' : `站点设置 · ${site.name}`,
    body, okText: isNew ? '创建' : '保存', wide: true,
    onShow: sheet => {
      $('#f-kind', sheet).onchange = () => syncRewrite(sheet);
      syncRewrite(sheet);
      const paintTlsNote = () => {
        const on = $$('#f-tls .tls-chip', sheet).filter(c => c.querySelector('input').checked)
          .map(c => c.dataset.v);
        const h3 = $('#f-http3', sheet).checked;
        let note = on.length ? `已允许 TLS ${on.join(' / ')}` : '一个都没开，HTTPS 会连不上';
        if (on.some(v => v === '1.0' || v === '1.1')) {
          note += '；1.0/1.1 属老协议，只为老设备兼容，现代浏览器会标「不安全」，不需要就别开';
        }
        if (h3) note += '；HTTP/3 走 QUIC，协议固定 TLS1.3，与上面开关无关';
        $('#f-tls-note', sheet).textContent = note;
      };
      $$('#f-tls .tls-chip', sheet).forEach(c => c.onclick = e => {
        e.preventDefault();
        const box = c.querySelector('input');
        box.checked = !box.checked;
        c.classList.toggle('on', box.checked);
        paintTlsNote();
      });
      $('#f-http3', sheet).onchange = paintTlsNote;
      paintTlsNote();
    },
    onOk: async sheet => {
      const payload = {
        domains: $('#f-domains', sheet).value.trim(),
        kind: $('#f-kind', sheet).value,
        php_version: $('#f-php', sheet).value,
        proxy_pass: $('#f-proxy', sheet).value.trim() || null,
        rewrite: $('#f-rewrite', sheet).value,
        ssl: $('#f-ssl', sheet).checked,
        http3: $('#f-http3', sheet).checked,
        force_https: $('#f-force', sheet).checked,
        tls_versions: $$('#f-tls .tls-chip', sheet)
          .filter(c => c.querySelector('input').checked).map(c => c.dataset.v).join(','),
      };
      if (payload.http3 && !payload.ssl) { toast('开 HTTP/3 需要先开 SSL', 'err'); return false; }
      if (payload.ssl && !payload.tls_versions) { toast('至少允许一个 TLS 版本', 'err'); return false; }
      if (payload.kind !== 'php' && ['wordpress', 'laravel', 'thinkphp', 'nextcloud', 'discuz', 'dedecms', 'typecho'].includes(payload.rewrite)) {
        toast('这个伪静态预设只给 PHP 站用，换个预设', 'err'); return false;
      }
      if (payload.kind === 'proxy' && payload.rewrite !== 'none') { toast('反代站只能用「不使用」伪静态', 'err'); return false; }
      if (isNew) {
        payload.name = $('#f-name', sheet).value.trim();
        if (!payload.name) { toast('站点名不能为空', 'err'); return false; }
        const r = await api('/sites', { method: 'POST', body: payload });
        toast(r.ok ? '站点已创建' : '站点已建但 Nginx 报错', r.ok ? 'ok' : 'err');
        if (!r.ok && r.apply) {
          openModal({ title: 'nginx 校验失败', body: `<pre class="code">${esc(r.apply.output || '')}</pre>`, hideFoot: true });
        }
      } else {
        const r = await api(`/sites/${site.id}`, { method: 'PATCH', body: payload });
        toast(r.ok ? '已保存' : '保存后 Nginx 报错', r.ok ? 'ok' : 'err');
      }
      route();
    },
  });
}

async function siteDetail(site, meta) {
  const [conf, phpList, rw] = await Promise.all([
    api(`/sites/${site.id}/conf`), api('/php'), api(`/sites/${site.id}/rewrite`)]);
  const versions = phpList.versions.map(v => v.version);
  const body = `
    <div class="kv" style="margin-bottom:12px">
      <div><b>根目录</b><span>${esc(site.root)}</span></div>
      <div><b>配置文件</b><span>${esc(conf.path)}</span></div>
      <div><b>PHP 池</b><span>${site.kind === 'php' ? '独立 FPM 池 /run/php/qp-' + site.name + '-' + site.php_version + '.sock' : '不使用'}</span></div>
      <div><b>证书</b><span>${esc(site.cert_path || '未配置')}</span></div>
      <div><b>TLS 版本</b><span>${esc((site.tls_versions || '1.1,1.2,1.3').split(',').map(v => 'TLS ' + v).join(' / '))}${site.http3 && site.ssl ? ' · HTTP/3 强制 TLS 1.3' : ''}</span></div>
    </div>
    <div class="card-actions" style="margin-bottom:10px">
      <button class="btn sm" id="d-edit">编辑设置</button>
      <button class="btn sm" id="d-ssl">签发正式证书</button>
      <button class="btn sm" id="d-self">自签证书</button>
    </div>

    <div class="card tight" style="margin-bottom:12px">
      <div class="card-head" style="margin-bottom:8px"><div class="card-title">伪静态</div>
        <div class="card-actions"><span class="mono muted" style="font-size:11px">${esc(rw.path)}</span></div></div>
      <div class="chip-row" id="rw-chips" style="margin-bottom:8px">
        ${(rw.presets || []).map(p => `<div class="chip ${p.key === rw.preset ? 'on' : ''}" data-preset="${esc(p.key)}">${esc(p.title)}</div>`).join('')}
      </div>
      <textarea id="rw-text" style="min-height:150px">${esc(rw.content)}</textarea>
      <div class="card-actions" style="margin-top:8px">
        <button class="btn sm primary" id="rw-save">保存并重载</button>
        <span class="muted" style="font-size:11.5px">规则写进独立文件，保存前会跑 nginx -t，错了自动回滚</span>
      </div>
    </div>

    <div class="stat-foot">生成的站点配置（HTTP/3 部分见 quic_listen / http3 on）</div>
    <pre class="code" style="margin-top:8px">${esc(conf.conf)}</pre>`;
  const { sheet, close } = openModal({ title: `站点 · ${site.name}`, body, wide: true, hideFoot: true });
  $('#d-edit', sheet).onclick = () => { close(); siteForm(site, { rewrite_presets: meta.rewrite_presets, phpVers: versions }); };

  $$('#rw-chips .chip', sheet).forEach(c => c.onclick = async () => {
    try {
      const r = await api(`/sites/${site.id}/rewrite/preset`, { method: 'POST', body: { preset: c.dataset.preset } });
      $('#rw-text', sheet).value = (await api(`/sites/${site.id}/rewrite`)).content;
      $$('#rw-chips .chip', sheet).forEach(x => x.classList.remove('on'));
      c.classList.add('on');
      toast(r.ok ? '预设已应用' : 'Nginx 校验失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 5000);
    } catch (e) { toast(e.message, 'err', 6000); }
  });
  $('#rw-save', sheet).onclick = async () => {
    try {
      const r = await api(`/sites/${site.id}/rewrite`, { method: 'POST', body: { content: $('#rw-text', sheet).value } });
      toast(r.ok ? '伪静态已保存并重载' : '配置有误，已回滚', r.ok ? 'ok' : 'err', 5000);
      if (!r.ok) openModal({ title: 'nginx -t 输出', body: `<pre class="code">${esc(r.output || '')}</pre>`, hideFoot: true });
    } catch (e) { toast(e.message, 'err'); }
  };
  $('#d-ssl', sheet).onclick = async () => {
    toast('正在通过 acme.sh 申请证书…');
    try {
      const r = await api(`/sites/${site.id}/ssl`, { method: 'POST', body: { mode: 'acme', ca: 'letsencrypt' } });
      toast(r.ok ? '证书已签发并生效' : '证书已签发，Nginx 重载失败', r.ok ? 'ok' : 'err');
      close(); route();
    } catch (e) { toast(e.message, 'err', 6000); }
  };
  $('#d-self', sheet).onclick = async () => {
    try {
      const r = await api(`/sites/${site.id}/ssl`, { method: 'POST', body: { mode: 'selfsigned' } });
      toast('已使用自签证书', 'ok'); close(); route();
    } catch (e) { toast(e.message, 'err'); }
  };
}

async function siteLogs(site) {
  const body = `<div class="chip-row" style="margin-bottom:10px">
      <div class="chip on" data-k="access">访问日志</div>
      <div class="chip" data-k="error">错误日志</div></div>
    <pre class="code" id="logbox" style="min-height:320px">加载中…</pre>`;
  const { sheet } = openModal({ title: `日志 · ${site.name}`, body, wide: true, hideFoot: true });
  const load = async kind => {
    const r = await api(`/sites/${site.id}/logs?kind=${kind}&lines=300`);
    $('#logbox', sheet).textContent = r.content || '（空）';
    $('#logbox', sheet).scrollTop = 1e6;
  };
  $$('.chip', sheet).forEach(c => c.onclick = () => {
    $$('.chip', sheet).forEach(x => x.classList.remove('on'));
    c.classList.add('on');
    load(c.dataset.k);
  });
  load('access');
}

/* ------------------------------------------------------------------ 数据库 */
VIEWS.mysql = async () => {
  const d = await api('/mysql');
  const info = d.info || {};
  const sizeMap = {};
  (d.server_dbs || []).forEach(x => sizeMap[x.name] = x);
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">MySQL 实例</div>
          <div class="card-actions">${info.active ? badge('运行中', 'ok') : info.installed ? badge('已停止', 'danger') : badge('未安装', 'warn')}</div></div>
        <div class="kv">
          <div><b>版本</b><span>${esc(info.version || '—')}</span></div>
          <div><b>Socket</b><span>${esc(info.socket || '—')}</span></div>
          <div><b>官网最新</b><span>${esc((d.latest.versions || []).join(' / ') || '—')}（LTS ${esc(d.latest.lts || '-')}）</span></div>
        </div>
        <div class="card-actions" style="margin-top:14px">
          <button class="btn sm" id="btn-my-pwd">设置 root 口令</button>
          <button class="btn sm primary" id="btn-my-install">
            ${info.installed ? '升级到最新版' : '安装 MySQL'}</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">SQL 控制台</div></div>
        <textarea id="sqlbox" placeholder="SELECT VERSION();&#10;SHOW DATABASES;"></textarea>
        <div class="card-actions" style="margin-top:10px">
          <button class="btn sm primary" id="btn-run-sql">执行</button>
          <span class="muted" style="font-size:12px">结果最多显示 20000 字符</span>
        </div>
        <pre class="code" id="sqlout" style="margin-top:10px;max-height:180px"></pre>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">数据库</div>
        <div class="card-actions"><button class="btn sm primary" id="btn-new-db">＋ 新建数据库</button></div></div>
      ${d.databases.length ? `<table class="tbl"><thead><tr>
        <th>库名</th><th>用户</th><th>字符集</th><th>表 / 体积</th><th></th></tr></thead><tbody>
        ${d.databases.map(x => {
          const s = sizeMap[x.name];
          return `<tr data-id="${x.id}">
            <td class="mono">${esc(x.name)}</td>
            <td class="mono">${esc(x.db_user)}</td>
            <td class="mono">${esc(x.charset)}</td>
            <td class="mono">${s ? `${s.tables} 表 / ${s.size_mb} MB` : '—'}</td>
            <td class="actions"><div class="row-actions">
              <button class="btn sm ghost" data-act="pwd">改密</button>
              <button class="btn sm ghost" data-act="bak">备份</button>
              <button class="btn sm danger" data-act="del">删除</button>
            </div></td></tr>`;
        }).join('')}</tbody></table>`
      : '<div class="empty">还没有数据库</div>'}
    </div>`;

  $('#btn-my-install').onclick = () => {
    const versions = d.latest.versions || [];
    openModal({
      title: info.installed ? '升级 MySQL' : '安装 MySQL',
      body: `<div class="field"><label>选择版本（来自 dev.mysql.com 官网）</label>
        <select id="v">${versions.map(v => `<option ${v === d.latest.lts ? 'selected' : ''}>${v}</option>`).join('')}</select>
        <div class="hint">升级会保留 /www/server/mysql/data 数据目录，但仍建议先备份。</div></div>`,
      okText: '开始', onOk: async sheet => {
        const r = await api('/mysql/install', { method: 'POST', body: { version: $('#v', sheet).value } });
        watchTask(r.task_id, '安装 MySQL', route);
      },
    });
  };
  $('#btn-my-pwd').onclick = () => openModal({
    title: '设置 MySQL root 口令',
    body: `<div class="field"><label>新口令</label><input type="text" id="p" value="${Math.random().toString(36).slice(2, 12)}A9"></div>
           <div class="hint">口令会写入 /www/server/panel/mysql_root.cnf（0600），命令行走 socket 免密。</div>`,
    okText: '保存', onOk: async sheet => {
      const r = await api('/mysql/root-password', { method: 'POST', body: { password: $('#p', sheet).value } });
      toast(r.ok ? 'root 口令已更新' : '失败：' + r.output, r.ok ? 'ok' : 'err');
    },
  });
  $('#btn-run-sql').onclick = async () => {
    const r = await api('/mysql/query', { method: 'POST', body: { sql: $('#sqlbox').value } });
    $('#sqlout').textContent = r.output || (r.ok ? '执行成功（无输出）' : '失败');
  };
  $('#btn-new-db').onclick = () => openModal({
    title: '新建数据库',
    body: `<div class="grid g2" style="gap:0 14px">
      <div class="field"><label>库名</label><input type="text" id="n" placeholder="app_prod"></div>
      <div class="field"><label>用户名</label><input type="text" id="u" placeholder="app_user"></div>
      <div class="field"><label>口令</label><input type="text" id="p" value="${Math.random().toString(36).slice(2, 14)}"></div>
      <div class="field"><label>字符集</label><select id="c"><option>utf8mb4</option><option>utf8mb3</option></select></div>
      </div>`,
    okText: '创建', onOk: async sheet => {
      await api('/mysql/databases', { method: 'POST', body: {
        name: $('#n', sheet).value.trim(), db_user: $('#u', sheet).value.trim(),
        password: $('#p', sheet).value, charset: $('#c', sheet).value } });
      toast('数据库已创建'); route();
    },
  });

  $$('#view tbody tr').forEach(tr => {
    const id = Number(tr.dataset.id);
    const rec = d.databases.find(x => x.id === id);
    $('[data-act="pwd"]', tr).onclick = () => openModal({
      title: `修改口令 · ${rec.db_user}`,
      body: `<div class="field"><label>新口令</label><input type="text" id="p" value="${Math.random().toString(36).slice(2, 14)}"></div>`,
      okText: '保存', onOk: async sheet => {
        await api(`/mysql/databases/${id}/password`, { method: 'POST', body: { password: $('#p', sheet).value } });
        toast('口令已更新');
      },
    });
    $('[data-act="bak"]', tr).onclick = async () => {
      const r = await api(`/mysql/databases/${id}/backup`, { method: 'POST' });
      toast(r.ok ? '已备份到 ' + r.file : '备份失败', r.ok ? 'ok' : 'err', 6000);
    };
    $('[data-act="del"]', tr).onclick = () => confirmBox(
      `删除数据库 <b>${esc(rec.name)}</b> 及用户 <b>${esc(rec.db_user)}</b>？数据不可恢复。`,
      async () => { await api(`/mysql/databases/${id}`, { method: 'DELETE' }); toast('已删除'); route(); }, '删除');
  });
  await mountConfig('mysql');
};

/* ------------------------------------------------------------------ PHP */
VIEWS.php = async () => {
  const d = await api('/php');
  state.php.version = state.php.version || (d.versions[0] && d.versions[0].version);
  const cur = d.versions.find(v => v.version === state.php.version) || d.versions[0] || {};
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">已安装版本</div>
          <div class="card-actions"><button class="btn sm primary" id="btn-php-install">安装新版本</button></div></div>
        ${d.versions.map(v => `<div class="list-row">
          <span class="dot ${v.active ? 'on' : 'off'}"></span>
          <div class="grow"><div class="mono">PHP ${esc(v.version)}</div>
            <div class="muted" style="font-size:11.5px">${esc(v.prefix)}</div></div>
          ${badge(v.active ? 'FPM 运行' : '未启动', v.active ? 'ok' : 'warn')}
          <button class="btn sm ghost" data-restart="${esc(v.version)}">重启</button>
          <button class="btn sm ghost" data-pick="${esc(v.version)}">配置</button>
        </div>`).join('')}
        <div class="stat-foot" style="margin-top:10px">官网最新：${esc((d.latest.versions || []).join(' / '))}
          ${d.latest.error ? '（' + esc(d.latest.error) + '）' : ''}</div>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">php.ini · ${esc(cur.version || '')}</div>
          <div class="card-actions"><button class="btn sm" id="btn-ini-save">保存并重启</button></div></div>
        <div class="grid g2" style="gap:0 14px">
          ${(d.ini_keys || []).map(k => `<div class="field"><label>${esc(k)}</label>
            <input type="text" data-ini="${esc(k)}" value="${esc(cur.ini_values?.[k] ?? (d.ini_defaults || {})[k] ?? '')}"></div>`).join('')}
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">扩展（PECL 最新版）</div>
        <div class="card-actions"><button class="btn sm" id="btn-ext">查看全部可装扩展</button></div></div>
      <div class="chip-row" id="ext-chips">加载中…</div>
      <div class="stat-foot" style="margin-top:12px">
        扩展版本实时取自 pecl.php.net 的 latest 通道；装完自动写 ini 并重启对应 FPM 池。
      </div>
    </div>`;

  $$('[data-restart]').forEach(b => b.onclick = async () => {
    const r = await api(`/php/${b.dataset.restart}/restart`, { method: 'POST' });
    toast(r.ok ? 'FPM 已重启' : '重启失败：' + r.output, r.ok ? 'ok' : 'err');
  });
  $$('[data-pick]').forEach(b => b.onclick = () => { state.php.version = b.dataset.pick; route(); });

  $('#btn-ini-save').onclick = async () => {
    const values = {};
    $$('[data-ini]').forEach(i => values[i.dataset.ini] = i.value);
    await api(`/php/${cur.version}/ini`, { method: 'POST', body: values });
    toast('已写入 php.ini 并重启 FPM');
  };

  if (cur.version) {
    const [ext, cat] = await Promise.all([
      api(`/php/${cur.version}/extensions`),
      api(`/php/${cur.version}/extensions/catalog`),
    ]);
    $('#ext-chips').innerHTML = (cat.catalog || []).slice(0, 10).map(e =>
      `<div class="chip ${e.installed ? 'on' : ''}" title="${esc(e.desc)}">${esc(e.name)}
        ${e.installed ? '✓' : e.latest ? '· ' + esc(e.latest) : ''}</div>`).join('');
    $('#btn-ext').onclick = () => extModal(cur.version, cat.catalog, ext.extensions);
  }

  $('#btn-php-install').onclick = () => openModal({
    title: '安装 PHP',
    body: `<div class="field"><label>版本（php.net 官网最新）</label>
      <select id="v">${(d.latest.versions || []).map(v => `<option>${v}</option>`).join('')}</select>
      <div class="hint">源码编译 + 常用扩展全家桶（GD/Imagick/Redis/Intl/Swoole 可选等），通常 8-20 分钟。</div></div>`,
    okText: '开始编译', onOk: async sheet => {
      const r = await api('/php/install', { method: 'POST', body: { version: $('#v', sheet).value } });
      watchTask(r.task_id, '编译安装 PHP', route);
    },
  });
  await mountConfig('php');
};

function extModal(version, catalog, installed) {
  const rows = catalog.map(e => `<tr>
    <td class="mono">${esc(e.name)}</td>
    <td>${esc(e.title)}<div class="muted" style="font-size:11.5px">${esc(e.desc)}</div></td>
    <td class="mono">${esc(e.latest || '—')}</td>
    <td>${e.installed ? badge('已安装', 'ok') : badge('未安装')}</td>
    <td class="right"><button class="btn sm ${e.installed ? 'ghost' : 'primary'}" data-ext="${esc(e.name)}">
      ${e.installed ? '重装最新' : '安装最新'}</button></td></tr>`).join('');
  const { sheet } = openModal({
    title: `PHP ${version} 扩展`, wide: true, hideFoot: true,
    body: `<table class="tbl"><thead><tr><th>扩展</th><th>说明</th><th>最新版</th><th>状态</th><th></th></tr></thead>
      <tbody>${rows}</tbody></table>
      <div class="stat-foot" style="margin-top:10px">已加载：${esc((installed || []).join(', '))}</div>`,
  });
  $$('[data-ext]', sheet).forEach(b => b.onclick = async () => {
    const r = await api(`/php/${version}/extensions/install`, { method: 'POST', body: { name: b.dataset.ext } });
    sheet.closest('.overlay').remove();
    watchTask(r.task_id, `安装扩展 ${b.dataset.ext}`, route);
  });
}

/* ------------------------------------------------------------------ 证书 */
VIEWS.certs = async () => {
  const d = await api('/certs');
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div class="card-title">证书</div>
        <div class="card-actions">
          ${d.acme_ready ? badge('acme.sh 就绪', 'ok') : badge('acme.sh 未安装', 'warn')}
          <button class="btn sm ghost" id="btn-renew">续签全部</button>
        </div></div>
      ${(d.certs || []).length ? `<table class="tbl"><thead><tr>
        <th>站点</th><th>域名</th><th>签发</th><th>到期</th><th>剩余</th><th>HTTP/3</th></tr></thead><tbody>
        ${d.certs.map(c => {
          const days = c.days_left;
          const pct = days == null ? 0 : Math.max(0, Math.min(100, days / 90 * 100));
          const cls = days == null ? '' : days < 15 ? 'danger' : days < 30 ? 'warn' : '';
          return `<tr>
            <td>${esc(c.site || '-')}</td>
            <td class="mono">${esc(c.domains || c.san || '-')}</td>
            <td>${badge(c.issuer === 'self-signed' ? '自签' : 'CA', c.issuer === 'self-signed' ? 'warn' : 'ok')}</td>
            <td class="mono">${esc(c.not_after || '-')}</td>
            <td class="mono ${cls}">${days == null ? '—' : days + ' 天'}</td>
            <td>${c.http3 ? badge('H3', 'h3') : badge('—')}</td></tr>`;
        }).join('')}</tbody></table>` : '<div class="empty">还没有证书。到「网站」里给站点签发，或先建站点。</div>'}
    </div>
    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">怎么签发</div></div>
      <div class="stat-foot" style="line-height:1.9">
        1. 域名 A 记录指到本机，80 端口可访问；<br>
        2. 网站列表 → 站点「配置」→「签发正式证书」，走 acme.sh + Let's Encrypt webroot；<br>
        3. HTTP/3 必须配证书，自签也能先跑通 QUIC，浏览器会提示不受信任但不影响 CDN/客户端测试。
      </div>
    </div>`;
  $('#btn-renew').onclick = async () => {
    const r = await api('/certs/renew', { method: 'POST' });
    openModal({ title: '续签结果', body: `<pre class="code">${esc(r.output || (r.ok ? '成功' : '失败'))}</pre>`, hideFoot: true });
  };
};

/* ------------------------------------------------------------------ 文件 */
VIEWS.files = async () => {
  const d = await api('/files?path=' + encodeURIComponent(state.files.path));
  const crumbs = d.path ? d.path.split('/') : [];
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head">
        <div class="card-title">文件管理</div>
        <div class="card-actions">
          <button class="btn sm ghost" id="btn-up">上传</button>
          <button class="btn sm ghost" id="btn-mkdir">新建目录</button>
        </div>
      </div>
      <div class="crumb" style="margin-bottom:10px">
        <a href="#" data-path="">/www/wwwroot</a>
        ${crumbs.map((c, i) => `<span>/</span><a href="#" data-path="${esc(crumbs.slice(0, i + 1).join('/'))}">${esc(c)}</a>`).join('')}
      </div>
      <table class="tbl"><thead><tr><th>名称</th><th>大小</th><th>权限</th><th>修改时间</th><th></th></tr></thead><tbody>
        ${d.parent !== '' ? `<tr><td colspan="5"><a href="#" data-path="${esc(d.parent)}">.. 上一级</a></td></tr>` : ''}
        ${d.entries.map(e => `<tr>
          <td>${e.dir ? '📁' : '📄'}
            ${e.dir ? `<a href="#" data-path="${esc(e.path)}">${esc(e.name)}</a>`
                    : `<span>${esc(e.name)}</span>`}</td>
          <td class="mono">${e.dir ? '—' : fmtBytes(e.size)}</td>
          <td class="mono">${esc(e.mode)}</td>
          <td class="mono muted">${new Date(e.mtime * 1000).toLocaleString()}</td>
          <td class="actions"><div class="row-actions">
            ${e.editable ? `<button class="btn sm ghost" data-edit="${esc(e.path)}">编辑</button>` : ''}
            <button class="btn sm danger" data-del="${esc(e.path)}">删除</button>
          </div></td></tr>`).join('')}
      </tbody></table>
      ${d.entries.length ? '' : '<div class="empty">空目录</div>'}
    </div>
    <input type="file" id="file-input" hidden multiple>`;

  $$('[data-path]').forEach(a => a.onclick = ev => { ev.preventDefault(); state.files.path = a.dataset.path; route(); });
  $$('[data-edit]').forEach(b => b.onclick = async () => {
    const f = await api('/files/content?path=' + encodeURIComponent(b.dataset.edit));
    openModal({
      title: f.path, wide: true, okText: '保存',
      body: `<textarea id="fc" style="min-height:360px;width:100%">${esc(f.content)}</textarea>`,
      onOk: async sheet => {
        await api('/files/save', { method: 'POST', body: { path: f.path, content: $('#fc', sheet).value } });
        toast('已保存（自动留了 .bak 备份）');
      },
    });
  });
  $$('[data-del]').forEach(b => b.onclick = () => confirmBox(
    `删除 <b>${esc(b.dataset.del)}</b>？`, async () => {
      await api('/files/delete', { method: 'POST', body: { path: b.dataset.del } });
      toast('已删除'); route();
    }, '删除'));
  $('#btn-mkdir').onclick = () => openModal({
    title: '新建目录',
    body: `<div class="field"><label>目录名</label><input type="text" id="n" placeholder="uploads"></div>`,
    okText: '创建', onOk: async sheet => {
      const p = (state.files.path ? state.files.path + '/' : '') + $('#n', sheet).value.trim();
      await api('/files/mkdir', { method: 'POST', body: { path: p } });
      toast('已创建'); route();
    },
  });
  $('#btn-up').onclick = () => $('#file-input').click();
  $('#file-input').onchange = async ev => {
    const form = new FormData();
    form.append('path', state.files.path || '');
    Array.from(ev.target.files).forEach(f => form.append('file', f));
    await api('/files/upload', { method: 'POST', form });
    toast('上传完成'); route();
  };
};

/* ------------------------------------------------------------------ 计划任务 */
VIEWS.cron = async () => {
  const d = await api('/cron');
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div class="card-title">计划任务</div>
        <div class="card-actions"><span class="mono muted">${esc(d.file)}</span>
          <button class="btn sm primary" id="btn-new-cron">＋ 新建</button></div></div>
      ${d.jobs.length ? `<table class="tbl"><thead><tr><th>名称</th><th>表达式</th><th>命令</th><th>状态</th><th></th></tr></thead><tbody>
        ${d.jobs.map(j => `<tr data-id="${j.id}">
          <td>${esc(j.name)}</td><td class="mono">${esc(j.expr)}</td>
          <td class="mono" style="max-width:420px;overflow:hidden;text-overflow:ellipsis">${esc(j.command)}</td>
          <td>${j.enabled ? badge('启用', 'ok') : badge('停用')}</td>
          <td class="actions"><div class="row-actions">
            <button class="btn sm ghost" data-act="run">立即执行</button>
            <button class="btn sm ghost" data-act="toggle">${j.enabled ? '停用' : '启用'}</button>
            <button class="btn sm danger" data-act="del">删除</button>
          </div></td></tr>`).join('')}</tbody></table>` : '<div class="empty">还没有计划任务</div>'}
    </div>`;

  $('#btn-new-cron').onclick = () => openModal({
    title: '新建计划任务',
    body: `<div class="grid g2" style="gap:0 14px">
        <div class="field"><label>名称</label><input type="text" id="n" placeholder="每日备份"></div>
        <div class="field"><label>cron 表达式</label><input type="text" id="e" value="0 3 * * *"></div>
      </div>
      <div class="field"><label>命令</label><input type="text" id="c" placeholder="/usr/bin/php /www/wwwroot/app/artisan schedule:run"></div>
      <div class="chip-row">${Object.keys(d.presets).map(k => `<div class="chip" data-preset="${esc(k)}">${esc(k)}</div>`).join('')}</div>`,
    okText: '创建', onOk: async sheet => {
      await api('/cron', { method: 'POST', body: {
        name: $('#n', sheet).value, expr: $('#e', sheet).value, command: $('#c', sheet).value } });
      toast('已添加'); route();
    },
  });
  $$('[data-preset]').forEach(c => c.onclick = () => {
    const v = d.presets[c.dataset.preset];
    const [expr, ...rest] = v.split(' ');
    $('#e').value = expr;
    $('#c').value = rest.join(' ');
    $('#n').value = c.dataset.preset;
  });

  $$('#view tbody tr').forEach(tr => {
    const id = Number(tr.dataset.id);
    const job = d.jobs.find(j => j.id === id);
    $('[data-act="run"]', tr).onclick = async () => {
      const r = await api('/cron/run', { method: 'POST', body: { command: job.command } });
      openModal({ title: '执行结果', body: `<pre class="code">${esc(r.output || '无输出')}</pre>`, hideFoot: true });
    };
    $('[data-act="toggle"]', tr).onclick = async () => {
      await api(`/cron/${id}/toggle`, { method: 'POST', body: { enabled: !job.enabled } });
      route();
    };
    $('[data-act="del"]', tr).onclick = () => confirmBox('删除该计划任务？', async () => {
      await api(`/cron/${id}`, { method: 'DELETE' }); toast('已删除'); route();
    }, '删除');
  });
};

/* ------------------------------------------------------------------ 系统 */
VIEWS.system = async () => {
  const [d, logs] = await Promise.all([api('/system'), api('/logs?source=exec&lines=60')]);
  const fw = d.firewall || {};
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">HTTP/3 自检</div>
          <div class="card-actions">${d.http3.enabled ? badge('已启用', 'ok') : badge('未启用', 'warn')}</div></div>
        <div class="kv">
          <div><b>Nginx</b><span>${esc(d.nginx.version || '-')}</span></div>
          <div><b>http_v3</b><span>${d.nginx.http_v3 ? '已编译 ✓' : '缺失'}</span></div>
          <div><b>OpenSSL</b><span>${esc(d.nginx.openssl || '-')}</span></div>
          <div><b>UDP 443</b><span>${d.http3.udp_listening ? '监听中 ✓' : '未监听'}</span></div>
          <div><b>防火墙</b><span>${esc(fw.kind || 'none')} ${fw.active ? '(启用)' : '(未启用)'}</span></div>
        </div>
        <div class="stat-foot" style="margin-top:10px">${esc(d.http3.hint || '')}</div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">防火墙</div>
          <div class="card-actions">${fw.active ? badge('已启用', 'ok') : badge('未启用')}</div></div>
        <div class="card-actions" style="margin-bottom:10px">
          <input type="number" id="p-port" placeholder="端口" style="width:110px">
          <select id="p-proto" style="width:100px"><option>tcp</option><option>udp</option></select>
          <button class="btn sm primary" id="btn-open">放行</button>
          <button class="btn sm danger" id="btn-close">关闭</button>
        </div>
        <div class="stat-foot">HTTP/3 需要放行 <b class="mono">udp/443</b></div>
        <div class="list-plain" style="margin-top:10px">
          ${(fw.rules || []).slice(0, 8).map(r => `<div class="list-row mono" style="font-size:12px">${esc(r)}</div>`).join('') || '<div class="muted">无规则</div>'}
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">监听端口</div>
        <div class="card-actions"><span class="muted">${d.ports.length} 个</span></div></div>
      <table class="tbl"><thead><tr><th>协议</th><th>地址</th><th>进程</th></tr></thead><tbody>
        ${d.ports.slice(0, 14).map(p => `<tr><td class="mono">${esc(p.proto)}</td>
          <td class="mono">${esc(p.local)}</td><td class="mono muted">${esc(p.proc)}</td></tr>`).join('')}
      </tbody></table>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">执行日志（最近 60 行）</div>
        <div class="card-actions"><span class="mono muted">${esc(logs.path)}</span></div></div>
      <pre class="code" style="max-height:260px">${esc(logs.content || '（空）')}</pre>
    </div>`;

  const act = async action => {
    const port = Number($('#p-port').value);
    if (!port) return toast('先填端口', 'err');
    const r = await api('/system/port', { method: 'POST', body: {
      port, proto: $('#p-proto').value, action } });
    toast(r.ok ? '已提交：' + r.output : '失败：' + r.output, r.ok ? 'ok' : 'err', 5000);
    route();
  };
  $('#btn-open').onclick = () => act('open');
  $('#btn-close').onclick = () => act('close');
};

async function restartPanel() {
  try { await api('/system/restart', { method: 'POST' }); } catch {}
  toast('面板正在重启…', 'ok', 5000);
  setTimeout(() => location.reload(), 5000);
}


/* ------------------------------------------------------------------ Redis */
VIEWS.app = async () => {
  const d = await api('/app');
  const t = d.tools || {};
  const items = t.items || [];
  const apps = d.apps || [];
  const ks = d.keystore || {};
  const leaf = t.ok
    ? '<span class="badge ok">环境就绪</span>'
    : `<span class="badge warn">缺 ${t.missing.length} 项</span>`;

  const toolRows = items.map(i => `
    <div class="list-row">
      <div>
        <div class="row-title">${i.ok ? '✓' : '✗'} ${esc(i.name)}</div>
        <div class="row-sub">${esc(i.detail || '')}</div>
      </div>
      <div class="row-actions">
        ${i.ok ? '<span class="badge ok">已就绪</span>'
               : `<span class="badge warn">缺失</span><span class="muted" style="font-size:12px">${esc(i.fix || '')}</span>`}
      </div>
    </div>`).join('');

  const rows = apps.map(a => `
    <tr>
      <td><b>${esc(a.name)}</b></td>
      <td class="mono">${esc(a.package)}</td>
      <td class="mono">${esc(a.version)} (${a.version_code})</td>
      <td class="mono">${fmtBytes(a.size)}</td>
      <td class="mono muted">${new Date((a.mtime || a.created) * 1000).toLocaleString('zh-CN')}</td>
      <td><div class="row-actions">
        <a class="btn sm" href="/api/app/download/${encodeURIComponent(a.file)}">下载 APK</a>
        <button class="btn sm ghost" data-del="${esc(a.file)}">删除</button>
      </div></td>
    </tr>`).join('');

  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head">
        <div class="card-title">打包环境自检</div>
        <div class="card-actions">${leaf}
          ${t.ok ? '' : '<button class="btn sm primary" id="app-fix">一键补齐</button>'}
          <button class="btn sm ghost" id="app-refresh">重新检测</button>
        </div>
      </div>
      <div class="list">${toolRows}</div>
      <div class="stat-foot" style="margin-top:10px">
        ${t.ok ? '四样东西齐了，可以直接出 APK。'
               : '缺什么点什么：JDK 走 apt 装，build-tools 与 platform 从 Google 官方清单取最新稳定版，包体走国内镜像测速择优（实测 15–20MB/s）。'}
        · SDK 目录 <span class="mono">${esc(t.sdk || d.sdk || '')}</span>
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div class="card-title">生成 APK</div>
        <div class="card-actions"><span class="badge blue">WebView 外壳</span></div></div>
      <div class="grid g2" style="gap:0 18px">
        <div class="field"><label>从站点填充（可选）</label>
          <select id="a-site">
            <option value="">— 手动填写 —</option>
            ${(d.sites || []).map(s => `<option value="${s.id}" data-domain="${esc((s.domains || s.name).split(' ')[0])}"
              data-ssl="${s.ssl ? 1 : 0}" data-name="${esc(s.name)}">${esc(s.name)} · ${esc((s.domains || '').split(' ')[0] || '-')}</option>`).join('')}
          </select></div>
        <div class="field"><label>App 名称（显示在手机桌面）</label>
          <input type="text" id="a-name" maxlength="24" placeholder="陈雄博客"></div>
        <div class="field"><label>站点地址</label>
          <input type="text" id="a-url" placeholder="https://blog.example.com"></div>
        <div class="field"><label>包名（一个包名对应一个 App，升级要保持一致）</label>
          <input type="text" id="a-pkg" class="mono" placeholder="com.example.blog"></div>
        <div class="field"><label>版本号</label>
          <input type="text" id="a-ver" value="1.0.0" class="mono"></div>
        <div class="field"><label>版本序号（整数，升级必须比上一个大）</label>
          <input type="number" id="a-code" value="1" min="1" class="mono"></div>
      </div>
      <div class="field"><label>应用图标（PNG，建议 512×512，可不填用默认）</label>
        <input type="file" id="a-icon" accept="image/png"></div>
      <div class="card-actions" style="margin-top:6px">
        <button class="btn primary" id="a-build">生成 APK</button>
        <span class="muted" style="font-size:12px">构建约 10–30 秒，日志可实时看</span>
      </div>
      <div class="stat-foot" style="margin-top:10px">
        生成的 App 是原生 WebView 外壳：站内链接留在 App 内，站外链接交系统浏览器，
        文件下载走系统下载器，返回键可回退页面。站点没开 HTTPS 也能用（已允许明文）。
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div class="card-title">签名证书</div>
        <div class="card-actions">${ks.exists ? '<span class="badge ok">已生成</span>' : '<span class="badge blue">首次打包时自动生成</span>'}</div></div>
      <div class="kv">
        <div><b>证书</b><span class="mono">${esc(ks.path || '')}</span></div>
        <div><b>主体</b><span>${esc(ks.dn || 'CN=QuicPanel App, O=QuicPanel, C=CN')}</span></div>
        <div><b>有效期至</b><span>${esc(ks.valid_to || '30 年')}</span></div>
      </div>
      <div class="stat-foot" style="margin-top:10px">
        证书一旦生成就固定下来，同一个包名升级必须用同一张证书，否则手机上会提示"签名不一致"装不上。
      </div>
    </div>

    <div class="card" style="margin-top:16px">
      <div class="card-head"><div class="card-title">已生成的 APK</div>
        <div class="card-actions"><span class="muted">${apps.length} 个</span></div></div>
      ${apps.length ? `<table class="tbl">
        <thead><tr><th>名称</th><th>包名</th><th>版本</th><th>大小</th><th>生成时间</th><th></th></tr></thead>
        <tbody>${rows}</tbody></table>`
      : '<div class="empty">还没有生成过 APK</div>'}
    </div>`;

  $('#app-refresh').onclick = () => route();
  const fix = $('#app-fix');
  if (fix) fix.onclick = async () => {
    try {
      const r = await api('/app/tools', { method: 'POST' });
      watchTask(r.task_id, '补齐打包工具链', route);
    } catch (e) { toast(e.message, 'err'); }
  };

  const site = $('#a-site');
  site.onchange = () => {
    const opt = site.selectedOptions[0];
    if (!opt || !opt.value) return;
    const domain = opt.dataset.domain || '';
    if (domain) {
      $('#a-url').value = (opt.dataset.ssl === '1' ? 'https://' : 'http://') + domain;
      if (!$('#a-name').value) $('#a-name').value = opt.dataset.name || domain;
      if (!$('#a-pkg').value) $('#a-pkg').value = pkgFromDomain(domain);
    }
  };

  $('#a-build').onclick = async () => {
    const body = {
      site_id: site.value || null,
      name: $('#a-name').value.trim(),
      url: $('#a-url').value.trim(),
      pkg: $('#a-pkg').value.trim(),
      version: $('#a-ver').value.trim(),
      version_code: Number($('#a-code').value || 1),
    };
    if (!body.name || !body.url || !body.pkg) { toast('名称、地址、包名都要填', 'err'); return; }
    const f = $('#a-icon').files[0];
    try {
      if (f) {
        const fd = new FormData();
        fd.append('file', f);
        const up = await api('/app/icon', { method: 'POST', form: fd });
        body.icon_path = up.path;
      }
      const r = await api('/app/build', { method: 'POST', body });
      watchTask(r.task_id, `打包 ${body.name}`, () => {
        const code = Number($('#a-code').value || 1);
        $('#a-code').value = code + 1;
        route();
      });
    } catch (e) { toast(e.message, 'err'); }
  };

  $$('[data-del]').forEach(b => b.onclick = () => confirmBox(
    `删除 <b>${esc(b.dataset.del)}</b>？文件删掉就找不回来了。`,
    async () => { await api(`/app/${encodeURIComponent(b.dataset.del)}`, { method: 'DELETE' }); toast('已删除'); route(); },
    '删除'));
};

function pkgFromDomain(domain) {
  const parts = String(domain).toLowerCase().replace(/^https?:\/\//, '').split('/')[0].split(':')[0]
    .split('.').filter(p => p && p !== 'www');
  const rev = parts.length >= 2 ? parts.slice().reverse() : ['app'].concat(parts);
  return 'com.' + rev.map(p => p.replace(/[^a-z0-9_]/g, '') || 'app').join('.');
}

VIEWS.redis = async () => {
  const d = await api('/redis');
  const latest = d.latest || {};
  const v = d.values || {};
  const st = d.stats || {};
  const keys = d.conf_keys || {};
  const hasUpd = d.upgrade_available;
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">Redis 实例</div>
          <div class="card-actions">
            ${d.installed ? (d.active ? badge('运行中', 'ok') : badge('未运行', 'warn')) : badge('未安装', 'blue')}
          </div></div>
        ${d.installed ? `
        <div class="kv">
          <div><b>版本</b><span>${esc(d.version || '')}</span></div>
          <div><b>端口</b><span>${esc(d.port)}（仅监听 127.0.0.1）</span></div>
          <div><b>配置文件</b><span>${esc(d.conf || '')}</span></div>
          <div><b>数据目录</b><span>${esc(d.data_dir || '')}</span></div>
          <div><b>访问密码</b><span>${d.password_set ? '已设置' : '未设置（建议设置）'}</span></div>
          ${st.used_memory_human ? `<div><b>已用内存</b><span>${esc(st.used_memory_human)}${st.maxmemory_human ? ' / ' + esc(st.maxmemory_human) : ''}</span></div>` : ''}
          ${st.hit_rate != null ? `<div><b>命中率</b><span>${esc(st.hit_rate)}%</span></div>` : ''}
        </div>
        <div class="card-actions" style="margin-top:14px">
          <button class="btn sm" id="r-restart">重启</button>
          <button class="btn sm" id="r-pass">设置访问密码</button>
          ${hasUpd ? `<button class="btn sm primary" id="r-upgrade">升级到 ${esc(latest.version)}</button>` : ''}
        </div>` : `
        <div class="stat-foot" style="margin-bottom:12px">
          还没有装 Redis。装完可直接给站点做缓存 / 会话 / 队列，PHP 侧再装 redis 扩展即可用。
        </div>
        <div class="card-actions">
          <button class="btn primary" id="r-install">安装 Redis ${esc(latest.version || '最新版')}</button>
        </div>`}
        <div class="stat-foot" style="margin-top:12px">
          官网最新：${esc(latest.version || '探测失败')}${latest.error ? '（' + esc(latest.error) + '）' : ''}
          · 源码编译，镜像自动择优（华为云 / 官方）
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">连接信息</div></div>
        <div class="kv">
          <div><b>主机</b><span>127.0.0.1</span></div>
          <div><b>端口</b><span>${esc(d.port)}</span></div>
          <div><b>密码</b><span>${d.password_set ? '见 redis.conf requirepass' : '无（仅本机可连）'}</span></div>
        </div>
        <pre class="code" style="margin-top:12px"># PHP 里连（装了 redis 扩展后）
$redis = new Redis();
$redis->connect('127.0.0.1', ${esc(d.port)});
${d.password_set ? "$redis->auth('你的密码');" : "// 未设置密码"}

# WordPress 缓存
define('WP_REDIS_HOST', '127.0.0.1');
define('WP_REDIS_PORT', ${esc(d.port)});</pre>
        <div class="stat-foot" style="margin-top:10px">
          默认只绑 127.0.0.1 + protected-mode，公网扫不到；要跨机用请自行改 bind 并务必设密码。
        </div>
      </div>
    </div>

    ${d.installed ? `<div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">运行参数</div>
        <div class="card-actions"><button class="btn sm primary" id="r-save">保存并重启</button></div></div>
      <div class="grid g2" style="gap:0 14px">
        ${Object.entries(keys).map(([k, meta]) => `<div class="field">
          <label>${esc(k)}<span class="muted"> · ${esc(meta.hint)}</span></label>
          <input type="text" data-rk="${esc(k)}" value="${esc(v[k] ?? meta.default)}" placeholder="${esc(meta.options)}">
        </div>`).join('')}
      </div>
      <div class="stat-foot" style="margin-top:8px">改完写回 redis.conf 并重启实例，重启期间缓存会清空（AOF 开着则数据还在）。</div>
    </div>` : ''}`;

  if (!d.installed) {
    $('#r-install').onclick = async () => {
      const r = await api('/redis/install', { method: 'POST', body: { version: latest.version || '' } });
      watchTask(r.task_id, '安装 Redis', route);
    };
    return;
  }
  $('#r-restart').onclick = async () => {
    const r = await api('/redis/restart', { method: 'POST' });
    toast(r.ok ? 'Redis 已重启' : '重启失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 5000);
    route();
  };
  $('#r-pass').onclick = async () => {
    let suggest = '';
    try { suggest = (await api('/redis/password/suggest')).password; } catch (e) { suggest = ''; }
    openModal({
      title: '修改 Redis 访问密码',
      body: `<div class="field"><label>新密码（≥ 8 位）</label>
          <div style="display:flex;gap:8px">
            <input type="text" id="rp-pwd" value="${esc(suggest)}" style="flex:1">
            <button class="btn sm" type="button" id="rp-gen">随机生成</button>
          </div></div>
        <div class="stat-foot" style="margin-top:8px;line-height:1.7">
          保存后会写进 <span class="mono">redis.conf</span> 的 <span class="mono">requirepass</span> 并<b>重启 Redis</b>（连接会断约 1–3 秒，客户端需支持重连），
          启动后密码即时生效；应用里的连接配置记得同步改。
        </div>`,
      okText: '保存并重启',
      onShow: sheet => {
        $('#rp-gen', sheet).onclick = async () => {
          try { $('#rp-pwd', sheet).value = (await api('/redis/password/suggest')).password; }
          catch (e) { toast(e.message, 'err'); }
        };
      },
      onOk: async sheet => {
        const pwd = $('#rp-pwd', sheet).value.trim();
        if (pwd.length < 8) { toast('密码至少 8 位', 'err'); return false; }
        try {
          const r = await api('/redis/password', { method: 'POST', body: { password: pwd } });
          openModal({ title: '密码已更新，Redis 已重启', hideFoot: true,
            body: `<div>新密码已写入 redis.conf 并重启生效：</div>
                   <pre class="code" style="margin-top:10px">requirepass ${esc(r.password)}</pre>
                   <div class="card-actions" style="margin-top:10px">
                     <button class="btn sm" id="rp-copy">复制密码</button></div>
                   <div class="stat-foot">记得同步更新应用里的连接配置；忘了可用「配置文件」里 requirepass 或这里再改一次。</div>` });
          setTimeout(() => {
            const btn = $('#rp-copy');
            if (btn) btn.onclick = () => {
              navigator.clipboard?.writeText(r.password);
              toast('已复制');
            };
          }, 30);
          route();
        } catch (e) { toast(e.message, 'err', 6000); }
      },
    });
  };
  if ($('#r-upgrade')) $('#r-upgrade').onclick = async () => {
    const r = await api('/redis/install', { method: 'POST', body: { version: latest.version } });
    watchTask(r.task_id, `升级 Redis ${latest.version}`, route);
  };
  $('#r-save').onclick = async () => {
    const values = {};
    $$('[data-rk]').forEach(i => values[i.dataset.rk] = i.value);
    try {
      await api('/redis/config', { method: 'POST', body: { values } });
      toast('已写入 redis.conf 并重启');
      route();
    } catch (e) { toast(e.message, 'err', 6000); }
  };
  await mountConfig('redis');
};


/* ------------------------------------------------------------- 配置文件中心
   Nginx / MySQL / Redis / PHP 的主配置都能在面板里直接改：
   左边编辑原文，右边按行列出每条指令「作用 / 默认值 / 影响范围 / 建议」，
   保存前备份、保存后跑组件自己的语法校验，不通过自动回滚。 */
const CFG_META = {
  nginx:  { title: 'Nginx 配置文件', sub: '改完自动 nginx -t + reload' },
  mysql:  { title: 'MySQL 配置文件', sub: '改完校验并重启 mysqld 才生效' },
  redis:  { title: 'Redis 配置文件', sub: '改完重启 Redis 才生效' },
  php:    { title: 'PHP 配置文件', sub: '每个版本独立 php.ini，只影响该版本' },
};

async function mountConfig(comp) {
  const host = document.createElement('div');
  host.className = 'cfg-slot';
  host.style.marginTop = '14px';
  $('#view').appendChild(host);
  await configCard(comp, host);
}

async function mountOfflineCard(off) {
  const host = document.createElement('div');
  host.className = 'offline-slot';
  host.style.marginTop = '14px';
  $('#view').appendChild(host);
  const okBadge = off.present && off.ready === off.files ? badge('全部就绪', 'ok')
    : off.present ? badge(`缺 ${off.files - off.ready} 个`, 'warn') : badge('未启用', 'blue');
  host.innerHTML = `<div class="card">
    <div class="card-head"><div class="card-title">离线安装包</div>
      <div class="card-actions">${okBadge}</div></div>
    ${off.present ? `
      <div class="kv">
        <div><b>目录</b><span class="mono">${esc(off.dir)}</span></div>
        <div><b>包数</b><span>${off.ready} / ${off.files} 就绪 · ${esc(off.total_human || '')}</span></div>
        <div><b>生成时间</b><span>${esc(off.generated_at || '')}</span></div>
      </div>
      <div class="chip-row" style="margin-top:10px">
        ${(off.packages || []).map(x => `<div class="chip ${x.exists && x.actual_bytes === x.bytes ? 'on' : ''}"
           title="${esc(x.file)}">${esc(x.component)} ${esc((x.version || '').replace(/^[a-z0-9-]*?-/i, ''))}</div>`).join('')}
      </div>
      <div class="stat-foot" style="margin-top:8px">装组件时自动命中本地包，不再走公网；包名要和官网一致。</div>`
    : `<div class="muted" style="font-size:12.5px;line-height:1.8">${esc(off.hint || '')}</div>
       <div class="stat-foot" style="margin-top:6px">
         在服务器上执行 <span class="mono">bash scripts/offline_pack.sh</span> 会自动下载官方原版包并生成清单；
         也可直接下载 Release 里的离线包解压到 <span class="mono">${esc(off.dir)}</span>。</div>`}
  </div>`;
}

async function configCard(comp, host) {
  if (!host) return;
  const meta = CFG_META[comp] || { title: '配置文件', sub: '' };
  host.innerHTML = `<div class="card"><div class="card-head"><div class="card-title">${esc(meta.title)}</div>
      <div class="card-actions"><span class="muted" style="font-size:11.5px">${esc(meta.sub)}</span></div></div>
      <div class="muted" style="font-size:12px">读取文件清单…</div></div>`;
  let list;
  try { list = (await api(`/configs?comp=${comp}`)).files || []; }
  catch (e) { host.innerHTML = `<div class="card"><div class="card-title">${esc(meta.title)}</div>
      <div class="muted">${esc(e.message)}</div></div>`; return; }
  if (!list.length) {
    host.innerHTML = `<div class="card"><div class="card-head"><div class="card-title">${esc(meta.title)}</div></div>
      <div class="muted" style="font-size:12.5px">这个组件还没安装，装好后会自动出现可编辑的配置文件。</div></div>`;
    return;
  }
  const cur = (state.cfgSel && state.cfgSel[comp]) || list[0].id;
  let d;
  try { d = await api(`/config?comp=${comp}&file=${encodeURIComponent(cur)}`); }
  catch (e) { host.innerHTML = `<div class="card"><div class="muted">${esc(e.message)}</div></div>`; return; }
  state.cfgSel = state.cfgSel || {};
  state.cfgSel[comp] = d.id;

  host.innerHTML = `
    <div class="card">
      <div class="card-head">
        <div class="card-title">${esc(meta.title)}</div>
        <div class="card-actions"><span class="mono muted" style="font-size:11px">${esc(d.path)}</span></div>
      </div>
      <div class="chip-row" id="cfg-files" style="margin-bottom:10px">
        ${list.map(f => `<div class="chip ${f.id === d.id ? 'on' : ''}" data-f="${esc(f.id)}" title="${esc(f.role)}">${esc(f.title)}</div>`).join('')}
      </div>
      <div class="cfg-role">这个文件管什么：${esc(list.find(f => f.id === d.id)?.role || '')}</div>
      <div class="cfg-wrap">
        <div class="cfg-edit">
          <textarea id="cfg-text" spellcheck="false" wrap="off">${esc(d.content)}</textarea>
          <div class="card-actions" style="margin-top:8px">
            <button class="btn sm primary" id="cfg-save">保存并生效</button>
            <button class="btn sm" id="cfg-reload">重新读取</button>
            <span class="muted" style="font-size:11.5px">保存前自动备份，语法不过自动回滚</span>
          </div>
        </div>
        <div class="cfg-docs">
          <div class="cfg-docs-head">参数说明 <span class="muted">（${d.docs.length} 条命中）</span></div>
          ${d.docs.length ? d.docs.map(x => `
            <div class="cfg-doc" data-line="${x.line}">
              <div class="cfg-doc-t"><b>${esc(x.key)}</b><span class="mono">第 ${x.line} 行</span></div>
              <div class="cfg-doc-v mono">${esc(x.value)}</div>
              <div class="cfg-doc-l"><b>作用</b>${esc(x.effect)}</div>
              <div class="cfg-doc-l"><b>默认</b>${esc(x.default)}</div>
              <div class="cfg-doc-l"><b>影响范围</b>${esc(x.scope)}</div>
              ${x.tip ? `<div class="cfg-doc-l tip"><b>建议</b>${esc(x.tip)}</div>` : ''}
            </div>`).join('') : `<div class="muted" style="font-size:12px;padding:10px">
              这个文件里的指令暂没有内置说明（说明库覆盖 nginx / mysql / redis / php 的常用参数）。</div>`}
        </div>
      </div>
    </div>`;

  $$('#cfg-files .chip', host).forEach(c => c.onclick = () => {
    state.cfgSel[comp] = c.dataset.f; configCard(comp, host);
  });
  $('#cfg-reload', host).onclick = () => configCard(comp, host);
  $$('.cfg-doc', host).forEach(el => el.onclick = () => {
    const ta = $('#cfg-text', host), line = +el.dataset.line;
    const lines = ta.value.split('\n');
    let pos = 0;
    for (let i = 0; i < line - 1 && i < lines.length; i++) pos += lines[i].length + 1;
    ta.focus();
    ta.setSelectionRange(pos, pos + (lines[line - 1] || '').length);
    ta.scrollTop = Math.max(0, (line - 6) * 18);
    $$('.cfg-doc', host).forEach(x => x.classList.remove('on'));
    el.classList.add('on');
  });
  $('#cfg-save', host).onclick = async () => {
    const content = $('#cfg-text', host).value;
    try {
      const r = await api('/config', { method: 'POST', body: { comp, file: d.id, content } });
      if (r.ok) toast('已保存并生效（已备份原文件）');
      else toast('已保存但重载失败：' + (r.output || ''), 'err', 6000);
    } catch (e) {
      toast(e.message, 'err', 7000);
    }
    configCard(comp, host);
  };
}

/* ------------------------------------------------------------------ 更新 */
VIEWS.updates = async (force = false) => {
  const [d, comp, off] = await Promise.all([api('/updates' + (force ? '?force=true' : '')),
                                       api('/components').catch(() => ({ items: [] })),
                                       api('/offline').catch(() => ({ present: false }))]);
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">面板版本</div>
          <div class="card-actions">${d.manifest_ok ? badge(d.offline ? '内置清单' : '更新源可达', d.offline ? 'warn' : 'ok') : badge('更新源不可达', 'warn')}</div></div>
        <div class="kv">
          <div><b>当前版本</b><span>v${esc(d.current)}</span></div>
          <div><b>通道</b><span>${esc(d.channel)}</span></div>
          <div><b>更新源</b><span title="${esc(d.manifest_error || '')}">${esc(d.manifest_source || '')}</span></div>
          ${d.offline ? `<div><b>说明</b><span class="muted" style="font-family:inherit">
            远端暂时不可达，已用内置清单比对；组件（Nginx / PHP / MySQL / Redis）仍可照常从官网升级。</span></div>` : ''}
        </div>
        <div class="card-actions" style="margin-top:14px">
          <button class="btn sm" id="btn-recheck">重新检查</button>
          <button class="btn sm primary" id="btn-upd-panel" ${d.updates.some(u => u.type === 'panel') ? '' : 'disabled'}>
            更新面板</button>
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">组件清单</div>
          <div class="card-actions"><span class="muted" style="font-size:12px">已装 / 官网最新</span></div></div>
        ${(comp.items || []).length ? `<table class="tbl">
          <thead><tr><th>组件</th><th>已装</th><th>官网最新</th><th>状态</th></tr></thead>
          <tbody>${comp.items.map(i => `<tr>
            <td><b>${esc(i.name)}</b><div class="muted" style="font-size:11.5px">${esc(i.note || '')}</div></td>
            <td class="mono">${esc(i.installed || '未装')}${i.extra ? `<div class="muted" style="font-size:11px">${esc(i.extra)}</div>` : ''}</td>
            <td class="mono">${esc(i.latest || '探测失败')}</td>
            <td>${i.missing ? badge('未安装', 'blue') : i.upgradable ? badge('可升级', 'warn') : badge('最新', 'ok')}</td>
          </tr>`).join('')}</tbody></table>`
        : '<div class="empty">拿不到组件信息</div>'}
        <div class="card-actions" style="margin-top:12px">
          <button class="btn sm" id="btn-toolchain">升级 OpenSSL + PCRE2（重编 nginx）</button>
          <span class="muted" style="font-size:12px">约 6-10 分钟，装完 HTTP/3 的 0-RTT 才完整可用</span>
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
        <div class="card-head"><div class="card-title">待升级的组件</div></div>
        ${d.updates.filter(u => u.type !== 'panel').length
          ? d.updates.filter(u => u.type !== 'panel').map(u => `<div class="list-row">
              <div style="flex:1"><div>${esc(u.name)}</div>
                <div class="muted mono" style="font-size:11.5px">${esc(u.current)} → ${esc(u.latest)}</div></div>
              <button class="btn sm primary" data-comp="${esc(u.type)}" data-ver="${esc(u.latest)}">升级</button>
            </div>`).join('')
          : '<div class="empty">组件都是最新的</div>'}
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">更新说明</div></div>
      ${d.updates.length ? d.updates.map(u => `<div style="margin-bottom:14px">
          <div style="display:flex;gap:8px;align-items:center">
            ${badge(u.type, 'blue')}<b>${esc(u.name)}</b>
            <span class="mono muted">${esc(u.current || '')} → ${esc(u.latest)}</span>
          </div>
          <ul class="muted" style="margin:6px 0 0 18px;font-size:12.5px">
            ${(u.notes || []).map(n => `<li>${esc(n)}</li>`).join('')}
          </ul></div>`).join('') : '<div class="empty">没有可用更新</div>'}
      <div class="stat-foot" style="margin-top:6px">
        更新源是发布方维护的 manifest：面板版本走整包替换（自动备份 + 重启 + 探活），
        组件版本走各自的官方安装脚本（PHP / Redis 源码编译、MySQL 官方二进制、Nginx 用新底座重编）。
      </div>
    </div>`;

  $('#btn-recheck').onclick = () => VIEWS.updates(true).then(() => toast('已重新检查'));
  $('#btn-upd-panel').onclick = async () => {
    const r = await api('/updates/panel', { method: 'POST' });
    toast(r.ok ? '面板已更新，正在重启' : '更新失败：' + r.error, r.ok ? 'ok' : 'err', 6000);
  };
  $('#btn-toolchain').onclick = async () => {
    if (!confirm('升级会重新编译 OpenSSL、PCRE2 和 nginx，期间站点短暂不可用（约 6-10 分钟）。继续？')) return;
    try {
      const r = await api('/updates/component', { method: 'POST', body: { kind: 'toolchain' } });
      watchTask(r.task_id, '升级编译底座', route);
    } catch (e) { toast(e.message, 'err'); }
  };
  $$('[data-comp]').forEach(b => b.onclick = async () => {
    const r = await api('/updates/component', { method: 'POST', body: {
      kind: b.dataset.comp, version: b.dataset.ver } });
    watchTask(r.task_id, `升级 ${b.dataset.comp}`, route);
  });
  await mountOfflineCard(off);
};

/* ------------------------------------------------------------------ 设置 */
VIEWS.settings = async () => {
  const [st, me, h3] = await Promise.all([api('/settings'), api('/me'), api('/panel/h3').catch(() => ({ on: false }))]);
  const pn = st.panel || {};
  const scheme = pn.https ? 'https' : 'http';
  $('#view').innerHTML = `
    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">登录地址与加密</div>
          <div class="card-actions">${pn.https ? badge('HTTPS 已开启', 'ok') : badge('HTTP', 'warn')}</div></div>
        <div class="kv" style="margin-bottom:12px">
          <div><b>当前地址</b><span>${esc(scheme)}://&lt;服务器IP&gt;:${esc(pn.port)}${esc(pn.access_path || '/')}</span></div>
        </div>
        <div class="field"><label>面板端口</label>
          <input type="text" id="s-port" value="${esc(pn.port || '')}" placeholder="8888"></div>
        <div class="field"><label>安全入口（登录地址后缀，留空=根路径）</label>
          <input type="text" id="s-entry" value="${esc(pn.entry || '')}" placeholder="qp_8f3a2c">
          <div class="stat-foot" style="margin-top:4px">开启后只有 /后缀 能打开面板，直接访问根路径返回 404，扫描器扫不到登录页。</div></div>
        <label class="switch" style="margin:6px 0 12px"><input type="checkbox" id="s-https" ${pn.https ? 'checked' : ''}><i></i><span>面板 HTTPS（自签证书，加密访问）</span></label>
        <div class="card-actions">
          <button class="btn primary sm" id="btn-save-panel">保存</button>
          <button class="btn sm ghost" id="btn-restart-panel">重启面板生效</button>
        </div>
      </div>

      <div class="card">
        <div class="card-head"><div class="card-title">账号</div>
          <div class="card-actions">${badge(esc(st.username || me.user || 'admin'), 'blue')}</div></div>
        <div class="field"><label>登录用户名</label>
          <input type="text" id="s-user" value="${esc(st.username || me.user || 'admin')}"></div>
        <div class="field"><label>新口令（留空不改，≥ 8 位）</label>
          <input type="password" id="s-pass" placeholder="不修改就留空" autocomplete="new-password"></div>
        <div class="field"><label>当前口令（改口令时必填）</label>
          <input type="password" id="s-old" placeholder="改口令需要验证" autocomplete="current-password"></div>
        <button class="btn primary sm" id="btn-save-account">保存账号</button>
        <div class="stat-foot" style="margin-top:8px">改口令后所有会话失效，需要用新口令重新登录。</div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">更新源</div>
        <div class="card-actions">${badge('manifest', 'blue')}</div></div>
      <div class="grid g2" style="gap:0 14px">
        <div class="field"><label>manifest 地址</label>
          <input type="text" id="s-manifest" value="${esc(st.update_manifest_url || '')}"></div>
        <div class="field"><label>自动检查</label>
          <select id="s-auto">
            <option value="1" ${st.auto_update_check !== '0' ? 'selected' : ''}>每天检查一次</option>
            <option value="0" ${st.auto_update_check === '0' ? 'selected' : ''}>手动检查</option>
          </select></div>
      </div>
      <button class="btn sm" id="btn-save-settings">保存</button>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head">
        <div class="card-title">面板 HTTP/3 加速</div>
        <div class="card-actions"><span id="h3-cur"></span></div>
      </div>
      <div class="stat-foot" style="margin-bottom:10px">
        面板开了 HTTPS 之后，H3 是<b>可选项</b>：勾了就开，不勾就只用 HTTPS（h2/HTTP1.1）；Nginx 在独立端口终结 TLS 并反代回面板，
        浏览器拿到 Alt-Svc 后自动升级到 h3，不支持 UDP 的网络自动回退。443 留给站点，这里用单独端口。
      </div>
      <div class="grid g3" style="gap:12px;align-items:end">
        <label class="switch ${h3.available ? '' : 'is-off'}">
          <input type="checkbox" id="ph3-on" ${h3.on ? 'checked' : ''} ${h3.available ? '' : 'disabled'}><i></i>
          <span>面板走 HTTP/3${h3.available ? '' : '（需先开 HTTPS）'}</span></label>
        <div class="field"><label>H3 端口</label><input type="number" id="ph3-port" min="1" max="65535"
          value="${h3.port || 8443}" ${h3.available ? '' : 'disabled'}></div>
        <div class="field"><label>访问地址</label><input type="text" id="ph3-url" readonly value="${esc(h3.on ? h3.url : '开启后生成')}"></div>
      </div>
      <div class="card-actions" style="margin-top:10px">
        <button class="btn sm primary" id="btn-save-h3" ${h3.available ? '' : 'disabled'}>保存并生效</button>
        <button class="btn sm ghost" id="btn-goto-https" ${h3.available ? 'hidden' : ''}>去开面板 HTTPS</button>
        <span class="stat-foot" id="ph3-note">${esc(h3.note || '')}</span>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">运行信息</div></div>
      <div class="kv">
        <div><b>面板版本</b><span>v${esc(me.version)}</span></div>
        <div><b>面板端口</b><span>${esc(pn.port)}${pn.entry ? "（入口 /" + esc(pn.entry) + "）" : ""}</span></div>
        <div><b>上次登录</b><span>${me.last_login ? new Date(me.last_login * 1000).toLocaleString() : '—'}</span></div>
        <div><b>数据目录</b><span>/www/server/panel</span></div>
      </div>
      <div class="card-actions" style="margin-top:14px">
        <button class="btn sm" id="btn-backup">导出面板备份</button>
        <button class="btn sm ghost" id="btn-audit">查看操作审计</button>
      </div>
    </div>`;

  $('#btn-save-panel').onclick = async () => {
    try {
      const r = await api('/settings/panel', { method: 'POST', body: {
        port: $('#s-port').value.trim(),
        entry: $('#s-entry').value.trim(),
        https: $('#s-https').checked,
      } });
      if (!r.changed || !r.changed.length) { toast('没有变化'); return; }
      setTimeout(() => route(), 300);   // 让下面的「面板 HTTP/3」跟着 HTTPS 状态变
      toast(r.changed.join('、') + '，' + (r.note || '重启后生效'), 'ok', 6000);
      if (r.restart_required) {
        setTimeout(() => { if (confirm('现在重启面板让新配置生效？重启约 3 秒。')) restartPanel(); }, 400);
      }
    } catch (e) { toast(e.message, 'err', 6000); }
  };
  $('#btn-restart-panel').onclick = () => {
    if (confirm('确定重启面板？约 3 秒后自动恢复。')) restartPanel();
  };
  $('#btn-save-account').onclick = async () => {
    const username = $('#s-user').value.trim();
    const password = $('#s-pass').value;
    if (password && !$('#s-old').value) { toast('改口令需要先填当前口令', 'err'); return; }
    try {
      if (password) {
        await api('/password', { method: 'POST', body: { old: $('#s-old').value, new: password } });
        toast('口令已更新，请重新登录');
        setTimeout(showLogin, 900);
        return;
      }
      const r = await api('/settings/account', { method: 'POST', body: { username } });
      toast('用户名已改为 ' + r.username + '，下次用新用户名登录', 'ok', 6000);
    } catch (e) { toast(e.message, 'err', 6000); }
  };
  const cp = connProto();
  $('#h3-cur').innerHTML = cp
    ? `当前连接：<b>${cp === 'h3' ? 'HTTP/3' : cp.toUpperCase()}</b>`
    : '<span class="muted">当前连接协议未知</span>';
  if ($('#btn-goto-https')) $('#btn-goto-https').onclick = () => {
    const box = $('#s-https');
    if (box) { box.scrollIntoView({ behavior: 'smooth', block: 'center' }); box.parentElement.classList.add('pulse'); }
    toast('先打开下面的「面板 HTTPS」并保存，然后再回来勾 H3', 'ok', 6000);
  };
  $('#btn-save-h3').onclick = async () => {
    const on = $('#ph3-on').checked, port = +$('#ph3-port').value || 8443;
    try {
      const r = await api('/panel/h3', { method: 'POST', body: { on, port } });
      $('#ph3-url').value = r.on ? r.url : '—';
      $('#ph3-note').textContent = r.on ? '已开启：用 HTTPS 打开上面的地址，Alt-Svc 生效后浏览器会自动走 h3'
                                        : '已关闭，面板 H3 入口已从 Nginx 配置里移除';
      toast(on ? '面板 HTTP/3 已开启' : '面板 HTTP/3 已关闭', 'ok', 5000);
      route();
    } catch (e) { toast(e.message, 'err', 6000); }
  };
  $('#btn-save-settings').onclick = async () => {
    await api('/settings', { method: 'POST', body: {
      update_manifest_url: $('#s-manifest').value.trim(),
      auto_update_check: $('#s-auto').value } });
    toast('已保存');
  };
  $('#btn-backup').onclick = async () => {
    const r = await api('/backup', { method: 'POST' });
    openModal({ title: '备份完成', body: `<div class="mono">${esc(r.file || '')}</div>`, hideFoot: true });
  };
  $('#btn-audit').onclick = async () => {
    const a = await api('/audit');
    openModal({
      title: '操作审计', wide: true, hideFoot: true,
      body: `<table class="tbl"><thead><tr><th>时间</th><th>操作</th><th>详情</th><th>IP</th></tr></thead><tbody>
        ${a.items.map(i => `<tr><td class="mono">${new Date(i.ts * 1000).toLocaleString()}</td>
          <td>${esc(i.action)}</td><td class="mono">${esc(i.detail || '')}</td>
          <td class="mono muted">${esc(i.ip || '')}</td></tr>`).join('')}</tbody></table>`,
    });
  };
};


/* ------------------------------------------------------------------ 优化 */
VIEWS.optimize = async () => {
  const d = await api('/optimize');
  const v = d.values || {};
  const sections = d.sections || [];
  $('#view').innerHTML = `
    <div class="card">
      <div class="card-head"><div class="card-title">一键档位</div>
        <div class="card-actions">
          <button class="btn sm primary" id="opt-apply">按当前值应用</button>
        </div></div>
      <div class="chip-row" id="opt-presets">
        ${Object.entries(d.presets || {}).map(([k, p]) =>
          `<div class="chip ${d.current_preset === k ? 'on' : ''}" data-preset="${k}">
             ${esc(p.title)}<span class="muted"> · ${esc(p.desc)}</span></div>`).join('')}
      </div>
      <div class="stat-foot" style="margin-top:10px">
        套用档位会把下面所有参数改成该档位的推荐值并立即生效；单项微调后点「保存并应用」。
        ${d.applied_at ? '上次应用：' + new Date(Number(d.applied_at) * 1000).toLocaleString('zh-CN') : ''}
      </div>
    </div>

    <div class="grid g2" style="margin-top:14px">
      ${sections.map(sec => `<div class="card">
        <div class="card-head"><div class="card-title">${esc(sec.title)}</div>
          <div class="card-actions"><span class="muted" style="font-size:11.5px">${esc(sec.hint)}</span></div></div>
        ${Object.entries(sec.keys).map(([k, meta]) => `<div class="field">
          <label>${esc(k)}<span class="muted"> · ${esc(meta[0])}</span></label>
          <input type="text" data-opt="${esc(k)}" value="${esc(v[k] ?? meta[1])}">
        </div>`).join('')}
      </div>`).join('')}
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">应用范围</div></div>
      <div class="stat-foot" style="line-height:1.9">
        Nginx → /etc/nginx/conf.d/00-quicpanel-global.conf（http 块内，全局生效，跑 nginx -t 再 reload）<br>
        PHP → 每个已安装版本的 php.ini（写入后重启对应 FPM，站点无感）<br>
        MySQL → /etc/my.cnf.d/quicpanel.cnf（重启 mysqld 生效，已有连接会断几秒）<br>
        内核 → /etc/sysctl.d/99-quicpanel.conf（sysctl --system 立即生效）
      </div>
    </div>`;

  const collect = () => {
    const out = {};
    $$('[data-opt]').forEach(i => out[i.dataset.opt] = i.value.trim());
    return out;
  };
  const showResult = r => {
    openModal({
      title: r.ok ? '已全部应用' : '部分目标失败',
      wide: true, hideFoot: true,
      body: `<table class="tbl"><thead><tr><th>目标</th><th>结果</th><th>详情</th></tr></thead><tbody>
        ${(r.results || []).map(x => `<tr><td class="mono">${esc(x.target)}</td>
          <td>${x.ok ? badge('成功', 'ok') : badge('失败', 'danger')}</td>
          <td class="mono muted">${esc(x.detail || '')}</td></tr>`).join('')}
      </tbody></table>`,
    });
  };

  $$('#opt-presets .chip').forEach(c => c.onclick = async () => {
    const r = await api('/optimize/preset', { method: 'POST', body: { name: c.dataset.preset } });
    showResult(r);
    VIEWS.optimize();
  });
  $('#opt-apply').onclick = async () => {
    const r = await api('/optimize', { method: 'POST', body: { values: collect() } });
    showResult(r);
  };
  await mountConfig('nginx');
};

/* ------------------------------------------------------------------ WAF */
VIEWS.waf = async () => {
  const d = await api('/waf');
  const st = d.stats || {};
  const wl = d.whitelist || { ips: [], urls: [] };
  const groups = [
    { key: 'core', label: '通用规则' },
    { key: 'wp', label: 'WordPress 专属' },
  ];
  const ruleRows = (group) => d.rules.filter(r => (r.group || 'core') === group).map(r => `
    <div class="list-row">
      <div style="flex:1">
        <div>${esc(r.name)}${r.custom ? ' ' + badge('自定义', 'blue') : ''}</div>
        <div class="muted mono" style="font-size:11px">${esc(r.target)} · ${esc(r.pattern)}</div>
      </div>
      ${r.custom ? `<button class="btn sm ghost" data-del-rule="${esc(r.id)}">删除</button>` : ''}
      <label class="switch"><input type="checkbox" data-rule="${esc(r.id)}" ${r.on ? 'checked' : ''}><i></i></label>
    </div>`).join('');

  const siteRows = (d.sites || []).length ? d.sites.map(s => `
    <tr>
      <td><b>${esc(s.name)}</b><div class="muted" style="font-size:11px">${esc(s.slug)}</div></td>
      <td>${s.on ? badge('已开启', 'ok') : badge('未开启', 'blue')}</td>
      <td>${s.wp ? badge('WordPress', 'ok') : '<span class="muted">通用</span>'}</td>
      <td class="mono">${s.blocked || 0}</td>
      <td style="text-align:right">
        <button class="btn sm" data-site="${esc(s.name)}" data-on="${s.on ? 0 : 1}" data-wp="${s.wp ? 1 : 0}">
          ${s.on ? '关闭' : '开启'}</button>
        <button class="btn sm ghost" data-site="${esc(s.name)}" data-on="${s.on ? 1 : 0}" data-wp="${s.wp ? 0 : 1}">
          ${s.wp ? '取消 WP' : '设为 WordPress'}</button>
        <button class="btn sm ghost" data-log="${esc(s.name)}">日志</button>
      </td>
    </tr>`).join('') : '<tr><td colspan="5" class="muted">还没有站点</td></tr>';

  const shield = d.shield || { on: false, left_min: 0 };
  const ab = d.autoban || { on: false, threshold: 20, window_min: 10, ban_min: 30 };
  const bans = d.blacklist || [];
  const banRows = bans.length ? bans.map(b => `
    <div class="list-row">
      <div style="flex:1">
        <div class="mono">${esc(b.ip)} ${badge('封禁中', 'danger')}</div>
        <div class="muted" style="font-size:11.5px">${esc(b.reason || '')} · 还剩 ${b.left_min} 分钟</div>
      </div>
      <button class="btn sm ghost" data-unban="${esc(b.ip)}">解封</button>
    </div>`).join('') : '<div class="empty">暂无封禁 IP</div>';

  $('#view').innerHTML = `
    <div class="card" style="margin-bottom:14px">
      <div class="card-head">
        <div class="card-title">防护状态</div>
        <div class="card-actions">
          ${d.enabled ? badge('已开启', 'ok') : badge('已关闭', 'blue')}
          ${shield.on ? badge('盾 · 生效中', 'danger') : badge('盾 · 未开启', 'blue')}
        </div>
      </div>
      <div class="kv">
        <div><b>规则条数</b><span>${st.rules_on || 0} 条启用</span></div>
        <div><b>生效站点</b><span>${st.sites_on || 0} 个</span></div>
        <div><b>近期拦截</b><span>${st.blocked || 0} 次（各站 WAF 日志合计）</span></div>
        <div><b>封禁 IP</b><span>${st.banned || 0} 个（自动封禁 + 手动）</span></div>
      </div>
      <div style="display:flex;gap:18px;flex-wrap:wrap;margin-top:14px">
        <label class="switch"><input type="checkbox" id="waf-on" ${d.enabled ? 'checked' : ''}><i></i><span>总开关</span></label>
        <label class="switch"><input type="checkbox" id="waf-mode" ${d.mode === 'block' ? 'checked' : ''}><i></i><span>拦截模式（关＝只记录）</span></label>
      </div>
      <div class="card-actions" style="margin-top:14px">
        <button class="btn sm" id="waf-apply">重新生成并生效</button>
        <button class="btn sm ghost" id="waf-test">规则自测</button>
        <button class="btn sm ghost" data-preview="403">预览拦截页</button>
        <button class="btn sm ghost" data-preview="challenge">预览验证页</button>
         <button class="btn sm ghost" data-preview="429">预览限速页</button>
      </div>
      <div class="stat-foot" style="margin-top:12px">
        纯 nginx 实现（map 正则 + limit_req），不依赖 ModSecurity / naxsi，组件升级不用重编。
        正则只看 URI / 参数 / UA / 方法；请求体（POST body）不在本层检查。
      </div>
    </div>

    <div class="grid g2">
      <div class="card">
        <div class="card-head"><div class="card-title">盾 · 临时强化防护</div>
          <div class="card-actions">${shield.on
            ? badge(shield.left_min ? `剩 ${shield.left_min} 分钟` : '手动关闭', 'danger')
            : badge('待命', 'blue')}</div></div>
        <div class="stat-foot" style="margin-top:0;border-top:none;padding-top:0">
          对应 Cloudflare 的「I'm Under Attack」：限速收紧到 5 请求/秒，所有首次访问的非静态资源
          先过一次 JS 验证（30 分钟通行 cookie），静态资源不受影响，老访客几乎无感。
          站点被刷、被打时就开它，撑过去再关。
        </div>
        <div class="card-actions" style="margin-top:14px">
          ${shield.on
            ? `<button class="btn sm danger" id="shield-off">立即关闭盾</button>`
            : `<button class="btn sm primary" id="shield-on">开启盾</button>`}
          ${shield.on ? '' : `<button class="chip" data-shield="1">1 小时</button>
          <button class="chip" data-shield="6">6 小时</button>
          <button class="chip" data-shield="24">24 小时</button>`}
        </div>
        <div class="stat-foot" style="margin-top:10px">
          点时长按钮＝按该时长开启并自动关闭；不选时长时一直生效，直到手动关。
          到期由后台任务自动关掉，不会漏着不开。
        </div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">自动封禁</div>
          <div class="card-actions">${ab.on ? badge('已开启', 'ok') : badge('已关闭', 'blue')}</div></div>
        <label class="switch"><input type="checkbox" id="ab-on" ${ab.on ? 'checked' : ''}><i></i><span>按日志自动拉黑高频攻击 IP</span></label>
        <div class="grid g3" style="margin-top:12px">
          <div class="field"><label>阈值（次）</label><input id="ab-th" type="number" min="3" max="500" value="${ab.threshold}"></div>
          <div class="field"><label>统计窗口（分）</label><input id="ab-win" type="number" min="1" max="1440" value="${ab.window_min}"></div>
          <div class="field"><label>封禁时长（分）</label><input id="ab-ban" type="number" min="1" max="43200" value="${ab.ban_min}"></div>
        </div>
        <div class="card-actions">
          <button class="btn sm primary" id="ab-save">保存并立即扫描</button>
        </div>
        <div class="stat-foot" style="margin-top:10px">
          后台每 2 分钟统计一次：同一 IP 在窗口期内被拦 ${ab.threshold} 次以上就封 ${ab.ban_min} 分钟，
          到期自动解除；白名单里的 IP 永远不封。
        </div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">封禁名单</div>
        <div class="card-actions">
          <input id="bl-ip" placeholder="手动封禁的 IP" style="width:170px">
          <button class="btn sm" id="bl-add">封禁 1 小时</button>
          <button class="btn sm ghost" id="bl-clear">全部解封</button>
        </div></div>
      ${banRows}
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">预设</div>
        <div class="card-actions"><span class="muted" style="font-size:12px">当前：${esc((d.presets.find(p => p.key === d.preset) || {}).title || '')}</span></div></div>
      <div class="card-actions" id="waf-presets" style="margin-bottom:6px">
        ${d.presets.map(p => `<button class="chip ${d.preset === p.key ? 'on' : ''}" data-preset="${p.key}">
          ${esc(p.title)}</button>`).join('')}
      </div>
      <div class="muted" style="font-size:12.5px">
        ${esc((d.presets.find(p => p.key === d.preset) || {}).desc || '')}
      </div>
      <div class="stat-foot" style="margin-top:10px">
        WordPress 预设会给每个站点加：wp-login 限速、xmlrpc 限速/拒绝、wp-cron 限速、
        上传目录禁 PHP、wp-config 禁止直接访问、?author= 与 /wp/v2/users 枚举送验证。
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">站点防护</div>
        <div class="card-actions"><span class="muted" style="font-size:12px">拦截次数 = 该站 WAF 日志里 403/429 的条数</span></div></div>
      <table class="tbl">
        <thead><tr><th>站点</th><th>WAF</th><th>规则集</th><th>拦截</th><th></th></tr></thead>
        <tbody>${siteRows}</tbody>
      </table>
    </div>

    <div class="grid g2" style="margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">规则清单</div>
          <div class="card-actions"><button class="btn sm ghost" id="waf-add-rule">加自定义规则</button></div></div>
        ${groups.map(g => `
          <div class="card-title" style="font-size:13px;margin:10px 0 4px">${g.label}</div>
          ${ruleRows(g.key) || '<div class="empty">无</div>'}`).join('')}
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">白名单</div></div>
        <div class="field"><label>IP / 网段（一行一个，支持前缀如 10.）</label>
          <textarea id="waf-ips" rows="4" placeholder="127.0.0.1&#10;192.168.1.">${esc((wl.ips || []).join('\n'))}</textarea></div>
        <div class="field"><label>URL 前缀（正则，一行一个）</label>
          <textarea id="waf-urls" rows="3" placeholder="/pay/notify&#10;^/api/webhook">${esc((wl.urls || []).join('\n'))}</textarea></div>
        <div class="card-actions"><button class="btn primary sm" id="waf-save-wl">保存白名单</button></div>
        <div class="stat-foot" style="margin-top:10px">白名单里的来源不被拦截，也不会被自动封禁，但仍受基础限速。</div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">拦截日志</div>
        <div class="card-actions">
          <select id="waf-log-site" style="min-width:180px">
            ${(d.sites || []).map(s => `<option value="${esc(s.name)}">${esc(s.name)}</option>`).join('')}
          </select>
          <button class="btn sm" id="waf-log-refresh">刷新</button>
          <button class="btn sm ghost" id="waf-log-clear">清空</button>
        </div></div>
      <div id="waf-log-body"><div class="empty">选站点后点刷新</div></div>
      <div class="stat-foot" style="margin-top:8px">
        配置：<span class="mono">${esc(d.conf.http)}</span> ·
        页面：<span class="mono">${esc(d.conf.pages || '')}</span>
      </div>
    </div>`;

  const reload = async (p) => {
    const r = await api(p.url, { method: 'POST', body: p.body });
    toast(r.ok ? '已重新生成并 reload' : '失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 6000);
    VIEWS.waf();
  };

  $('#waf-on').onchange = (e) => reload({ url: '/waf/settings', body: { enabled: e.target.checked } });
  $('#waf-mode').onchange = (e) => reload({ url: '/waf/settings', body: { mode: e.target.checked ? 'block' : 'log' } });
  $$('#waf-presets .chip').forEach(c => c.onclick = () => reload({ url: '/waf/settings', body: { preset: c.dataset.preset } }));
  $('#waf-apply').onclick = () => reload({ url: '/waf/settings', body: {} });

  /* 盾 */
  const shieldOn = (hours) => reload({ url: '/waf/shield', body: { on: true, hours } });
  if ($('#shield-on')) $('#shield-on').onclick = () => shieldOn(0);
  if ($('#shield-off')) $('#shield-off').onclick = () => reload({ url: '/waf/shield', body: { on: false, hours: 0 } });
  $$('[data-shield]').forEach(b => b.onclick = () => shieldOn(Number(b.dataset.shield)));

  /* 自动封禁 */
  $('#ab-on').onchange = (e) => api('/waf/autoban', { method: 'POST', body: {
    on: e.target.checked, threshold: +$('#ab-th').value, window_min: +$('#ab-win').value,
    ban_min: +$('#ab-ban').value } }).then(r => { toast(r.ok ? '已保存' : '失败', r.ok ? 'ok' : 'err'); VIEWS.waf(); });
  $('#ab-save').onclick = async () => {
    const r = await api('/waf/autoban', { method: 'POST', body: {
      on: $('#ab-on').checked, threshold: +$('#ab-th').value,
      window_min: +$('#ab-win').value, ban_min: +$('#ab-ban').value } });
    if (!r.ok) return toast('保存失败', 'err');
    const scan = await api('/waf/autoban/run', { method: 'POST', body: {} });
    toast(scan.added && scan.added.length
      ? `已封禁 ${scan.added.length} 个 IP：${scan.added.join(', ')}`
      : '已保存，本轮没有达到阈值的 IP', 'ok', 6000);
    VIEWS.waf();
  };

  /* 黑名单 */
  $$('[data-unban]').forEach(b => b.onclick = () => reload({ url: '/waf/blacklist', body: { action: 'unban', ip: b.dataset.unban } }));
  $('#bl-add').onclick = () => reload({ url: '/waf/blacklist', body: { action: 'add', ip: $('#bl-ip').value.trim() } });
  $('#bl-clear').onclick = () => reload({ url: '/waf/blacklist', body: { action: 'clear' } });

  /* 拦截页预览 */
  $$('[data-preview]').forEach(b => b.onclick = () => {
    openModal({
      title: b.dataset.preview === 'challenge' ? '验证页预览'
             : (b.dataset.preview === '429' ? '限速页预览' : '拦截页预览'),
      wide: true, hideFoot: true, okText: '关闭',
      body: `<div class="stat-foot" style="margin:0 0 10px">
          SSI 占位：真机上这几项由 nginx 实时填入，页面还会带上你的域名和原始请求行。
        </div>
        <iframe src="/api/waf/preview?kind=${b.dataset.preview}" style="width:100%;height:560px;
        border:0;border-radius:10px;background:#0d1214"></iframe>`,
    });
  });

  $$('[data-rule]').forEach(el => el.onchange = () => reload({ url: '/waf/rule', body: { id: el.dataset.rule, on: el.checked } }));
  $$('[data-del-rule]').forEach(b => b.onclick = () => reload({ url: '/waf/rule/delete', body: { id: b.dataset.delRule } }));
  $$('[data-site]').forEach(b => b.onclick = () => reload({
    url: '/waf/site', body: { name: b.dataset.site, on: b.dataset.on === '1', wp: b.dataset.wp === '1' } }));

  $('#waf-add-rule').onclick = () => {
    openModal({
      title: '加自定义规则', okText: '添加',
      body: `
        <div class="field"><label>规则名称</label><input id="nr-name" placeholder="例如：拦截特定扫描路径"></div>
        <div class="field"><label>检查位置</label>
          <select id="nr-target">
            <option value="uri">URI（路径）</option>
            <option value="args">查询参数</option>
            <option value="ua">User-Agent</option>
            <option value="method">请求方法</option>
            <option value="all">URI + 参数</option>
          </select></div>
        <div class="field"><label>命中后</label>
          <select id="nr-action">
            <option value="block">直接拦截（403，确定是攻击）</option>
            <option value="challenge">先验证（可疑行为，真人一秒过）</option>
          </select></div>
        <div class="field"><label>正则（nginx PCRE，不要写 $ 和引号）</label>
          <input id="nr-pattern" placeholder="^/admin-ajax\\.php"></div>`,
      onOk: async () => {
        const r = await api('/waf/rule/add', { method: 'POST', body: {
          name: $('#nr-name').value.trim(), target: $('#nr-target').value,
          action: $('#nr-action').value,
          pattern: $('#nr-pattern').value.trim() } });
        toast(r.ok ? '已添加并生效' : '失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 6000);
        VIEWS.waf();
      },
    });
  };

  $('#waf-save-wl').onclick = async () => {
    const ips = $('#waf-ips').value.split('\n').map(x => x.trim()).filter(Boolean);
    const urls = $('#waf-urls').value.split('\n').map(x => x.trim()).filter(Boolean);
    const r = await api('/waf/whitelist', { method: 'POST', body: { ips, urls } });
    toast(r.ok ? '白名单已保存' : '失败：' + (r.output || ''), r.ok ? 'ok' : 'err', 6000);
    VIEWS.waf();
  };

  const loadLog = async (site) => {
    const r = await api('/waf/logs?site=' + encodeURIComponent(site) + '&lines=100');
    $('#waf-log-body').innerHTML = r.items.length ? `
      <table class="tbl">
        <thead><tr><th>时间</th><th>IP</th><th>请求</th><th>状态</th><th>命中</th></tr></thead>
        <tbody>${r.items.map(x => `<tr>
          <td class="mono muted" style="font-size:11.5px">${esc(x.time)}</td>
          <td class="mono">${esc(x.ip)}</td>
          <td class="mono" style="font-size:11.5px">${esc(x.request)}</td>
          <td>${x.status === 403 ? badge('403 拦截', 'danger')
                : x.status === 511 ? badge('511 验证', 'warn')
                : badge(x.status, 'warn')}</td>
          <td class="muted">${esc(x.kind || '')}</td></tr>`).join('')}</tbody></table>
      <div class="stat-foot" style="margin-top:8px">文件：<span class="mono">${esc(r.path)}</span></div>`
      : '<div class="empty">还没有拦截记录</div>';
  };
  $$('[data-log]').forEach(b => b.onclick = () => loadLog(b.dataset.log));
  $('#waf-log-refresh').onclick = () => loadLog($('#waf-log-site').value);
  $('#waf-log-clear').onclick = async () => {
    await api('/waf/logs/clear', { method: 'POST', body: { name: $('#waf-log-site').value } });
    toast('日志已清空');
    loadLog($('#waf-log-site').value);
  };

  $('#waf-test').onclick = async () => {
    const site = $('#waf-log-site').value || (d.sites[0] || {}).name || '';
    if (!site) return toast('先建一个站点', 'warn');
    const r = await api('/waf/test', { method: 'POST', body: { name: site } });
    openModal({
      title: '规则自测 · ' + site, wide: true, hideFoot: true, okText: '关闭',
      body: `
        <table class="tbl">
          <thead><tr><th>样本</th><th>内容</th><th>结果</th></tr></thead>
          <tbody>${r.results.map(x => `<tr>
            <td><b>${esc(x.name)}</b></td>
            <td class="mono" style="font-size:11.5px">${esc(x.value)}</td>
            <td>${x.blocked ? badge('会拦下', 'ok') : badge('放行（没开对应规则）', 'warn')}
              <div class="muted" style="font-size:11px">${esc((x.hits || []).join(' / '))}</div></td></tr>`).join('')}
          </tbody></table>
        <div class="stat-foot" style="margin-top:10px">${esc(r.note)}</div>
        ${(r.live || []).length ? `<table class="tbl" style="margin-top:10px">
          <thead><tr><th>真机探测</th><th>HTTP 状态</th></tr></thead>
          <tbody>${r.live.map(x => `<tr><td>${esc(x.name)}</td>
            <td>${x.status === '403' ? badge('403 已拦', 'ok') : badge(x.status || '无响应', 'warn')}</td></tr>`).join('')}
          </tbody></table>` : ''}`,
    });
  };
};

/* ------------------------------------------------------------------ 启动 */
(async () => {
  try {
    await boot();
  } catch (e) {
    showLogin();
  }
})();

/* ------------------------------------------------------------------ 监控报表 */
const fmtN = n => n >= 1e6 ? (n / 1e6).toFixed(1) + 'M' : n >= 1e4 ? (n / 1e3).toFixed(1) + 'k' : String(n ?? 0);
const fmtDur = s => !s ? '—' : (s < 60 ? s + ' 秒' : Math.floor(s / 60) + ' 分 ' + (s % 60) + ' 秒');
const fmtTime = t => t ? new Date(t * 1000).toLocaleString('zh-CN', { hour12: false }).slice(5) : '—';

function sparkChart(series, keyPv = 'pv', keyUv = 'uv') {
  const w = 1000, h = 180, bt = 12, bb = 22;
  const n = series.length || 1;
  const max = Math.max(1, ...series.map(s => s[keyPv] || 0));
  const X = i => (n <= 1 ? 0 : (i * w) / (n - 1));
  const Y = v => h - bb - (v / max) * (h - bt - bb);
  const pvPts = series.map((s, i) => `${X(i).toFixed(1)},${Y(s[keyPv] || 0).toFixed(1)}`).join(' ');
  const uvPts = series.map((s, i) => `${X(i).toFixed(1)},${Y(s[keyUv] || 0).toFixed(1)}`).join(' ');
  const area = `M0,${h - bb} L${pvPts.replace(/ /g, ' L')} L${w},${h - bb} Z`;
  const ticks = [0, 0.5, 1].map(f => `<text x="2" y="${(Y(max * f) + 4).toFixed(0)}" fill="#5d6f6a" font-size="11">${fmtN(Math.round(max * f))}</text>`).join('');
  const step = Math.max(1, Math.floor(n / 6));
  const xlab = series.map((s, i) => (i % step === 0 || i === n - 1)
    ? `<text x="${X(i).toFixed(0)}" y="${h - 4}" fill="#5d6f6a" font-size="11" text-anchor="middle">${new Date(s.t * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', hour12: false })}</text>`
    : '').join('');
  return `<svg class="rp-chart" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none">
    <defs><linearGradient id="rpGrad" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#35e0a1" stop-opacity=".38"/>
      <stop offset="100%" stop-color="#35e0a1" stop-opacity="0"/>
    </linearGradient></defs>
    ${ticks}
    <path d="${area}" fill="url(#rpGrad)"/>
    <polyline points="${pvPts}" fill="none" stroke="#35e0a1" stroke-width="2"/>
    <polyline points="${uvPts}" fill="none" stroke="#7aa7ff" stroke-width="1.6" stroke-dasharray="5 4"/>
    ${xlab}
  </svg>`;
}

const barRows = (items, labelKey = 'label', valKey = 'pv', nameKey = 'name') => items.length
  ? items.map(it => {
      const label = esc(it[labelKey] ?? it[nameKey] ?? '');
      const pct = it.pct ?? 0;
      return `<div class="rp-bar-row"><span>${label}</span>
        <span class="rp-bar-track"><span class="rp-bar-fill" style="width:${Math.max(2, pct)}%"></span></span>
        <span class="rp-bar-val">${fmtN(it[valKey])} · ${pct}%</span></div>`;
    }).join('')
  : '<div class="rp-empty">暂无数据</div>';

VIEWS.report = async () => {
  const sites = (await api('/sites')).sites || [];
  if (!sites.length) { $('#view').innerHTML = '<div class="empty">还没有站点，先去「网站」建一个</div>'; return; }
  state.rpList = sites;
  state.rpSite = state.rpSite || sites[0].name;
  state.rpHours = state.rpHours || 24;
  await renderReport();
};

async function renderReport() {
  const sel = state.rpSite, hours = state.rpHours;
  const d = await api(`/report?site=${encodeURIComponent(sel)}&hours=${hours}`);
  const probe = d.probe || {}, acc = d.accuracy || {}, k = d.kpi || {};
  const useProbe = (acc.source === 'probe');
  const pv = useProbe ? probe.pv : k.pv;
  const uv = useProbe ? probe.uv : k.uv;
  const series = useProbe && probe.series && probe.series.length ? probe.series : d.series;
  const geoConf = (d.geo && d.geo.conf) || {};
  const cache = (d.geo && d.geo.cache) || {};
  const sites = state.rpList && state.rpList.length ? state.rpList : (state.rpList = (await api('/sites')).sites || []);
  const delta = (cur, prev) => {
    if (!prev || prev < 30) return "";   // 上一周期样本太少，百分比没意义
    const p = ((cur - prev) / prev) * 100;
    const cls = p >= 0 ? 'up' : 'down';
    return `<div class="d ${cls}">${p >= 0 ? '▲' : '▼'} ${Math.abs(p).toFixed(1)}% 对比上期</div>`;
  };

  $('#view').innerHTML = `
    <div class="card" style="display:flex;gap:10px;align-items:center;flex-wrap:wrap">
      <select id="rp-site" class="rp-sel">${sites.map(s =>
        `<option value="${esc(s.name)}" ${s.name === sel ? 'selected' : ''}>${esc(s.name)}${s.domains ? ' · ' + esc((s.domains || '').split(' ')[0]) : ''}</option>`).join('')}</select>
      ${[24, 168, 720].map(h => `<button class="chip ${h === hours ? 'on' : ''}" data-rp="${h}">${h === 24 ? '近 24 小时' : h === 168 ? '近 7 天' : '近 30 天'}</button>`).join('')}
      <span style="flex:1"></span>
      <span class="badge ${useProbe ? '' : 'warn'}">${useProbe ? '探针口径 · 准'
        : (acc.probe_pv ? `日志口径 · 探针覆盖 ${acc.cover_pct}%` : '日志口径 · 探针未收数')}</span>
      <button class="btn sm ghost" id="rp-refresh">刷新</button>
    </div>

    <div class="rp-kpi" style="margin-top:14px">
      <div class="k"><div class="v">${fmtN(pv)}</div><div class="l">浏览量 PV</div>${useProbe ? '' : delta(k.pv, k.pv_prev)}</div>
      <div class="k"><div class="v">${fmtN(uv)}</div><div class="l">访客 UV（按访客 ID）</div>${useProbe ? '' : delta(k.uv, k.uv_prev)}</div>
      <div class="k"><div class="v">${fmtN(useProbe ? probe.sessions : k.ips)}</div><div class="l">${useProbe ? '会话数' : '独立 IP'}</div></div>
      <div class="k"><div class="v">${useProbe ? fmtDur(probe.avg_dur) : k.bytes_h}</div><div class="l">${useProbe ? '平均停留' : '流量'}</div></div>
      <div class="k"><div class="v">${useProbe ? probe.bounce_pct + '%' : k.err_pct + '%'}</div><div class="l">${useProbe ? '跳出率' : '4xx/5xx 占比'}</div></div>
      <div class="k"><div class="v">${useProbe ? acc.cover_pct + '%' : (k.bot_pct + '%')}</div><div class="l">${useProbe ? '探针覆盖率' : '爬虫占比'}</div></div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">访问趋势</div>
        <span class="stat-foot"><b style="color:#35e0a1">━</b> PV &nbsp; <b style="color:#7aa7ff">┅</b> UV</span></div>
      ${series && series.length ? sparkChart(series) : '<div class="rp-empty">这段时间没有数据</div>'}
      <div class="rp-note">${esc(acc.note || '')}</div>
    </div>

    <div class="rp-grid2" style="margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">流量来路</div><span class="stat-foot">按 referer 归类</span></div>
        <div class="rp-bars">${barRows(useProbe ? (probe.sources || []) : (d.sources || []))}</div>
        <div class="rp-note" style="margin-top:12px">外链明细</div>
        <table class="table" style="margin-top:6px"><tbody>
          ${(d.referrers || []).slice(0, 8).map(r => `<tr><td>${esc(r.host)}</td><td style="text-align:right">${fmtN(r.pv)} · ${r.pct}%</td></tr>`).join('') || '<tr><td class="rp-empty">没有外部来源</td></tr>'}
        </tbody></table>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">访客属地</div>
          <span class="stat-foot">${geoConf.provider === 'off' ? '已关闭' : esc(geoConf.provider || '')} · 缓存 ${cache.fresh || 0}/${cache.total || 0} 条 · ${cache.ttl_hours || 12}h</span></div>
        <div class="rp-bars">${barRows((d.geo && d.geo.regions) || [])}</div>
        <div class="rp-note">${(d.geo && d.geo.unknown) ? `还有 ${fmtN(d.geo.unknown)} 次访问没有属地（未查到或来自内网）` : '全部访问都已识别属地'}</div>
      </div>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">IP 统计</div><span class="stat-foot">Top 12 · 属地按 IP 缓存 12 小时</span></div>
      <table class="table">
        <thead><tr><th>IP</th><th>次数</th><th>占比</th><th>属地</th><th>运营商</th><th>设备</th><th>最近</th></tr></thead>
        <tbody>${(d.top_ips || []).map(r => `<tr>
          <td class="mono">${esc(r.ip)}</td><td>${fmtN(r.pv)}</td><td>${r.pct}%</td>
          <td>${esc(r.geo)} ${r.cached ? '<span class="rp-tag">缓存</span>' : ''}</td>
          <td>${esc(r.isp || '—')}</td><td>${esc(r.device)}</td><td class="mono">${fmtTime(r.last)}</td>
        </tr>`).join('') || '<tr><td colspan="7" class="rp-empty">暂无访问</td></tr>'}</tbody>
      </table>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">URL 热度榜 Top 20</div>
        <span class="stat-foot">${useProbe ? '探针口径 · 访客按访客 ID 去重' : '日志口径 · 只数被请求的路径，访客数要开探针才有'}</span></div>
      <table class="table rp-hot">
        <thead><tr><th style="width:56px">#</th><th>URL / 页面标题</th><th class="num" style="width:100px">浏览</th>${useProbe ? '<th class="num" style="width:100px">访客</th>' : ''}<th class="num" style="width:100px">占比</th></tr></thead>
        <tbody>${(d.hot_urls || []).map((r, i) => `<tr>
          <td class="mono rp-rank ${i < 3 ? 'top' : ''}">${r.rank}</td>
          <td><div class="mono rp-url">${esc(r.path)}</div>${r.title ? `<div class="rp-title">${esc(r.title)}</div>` : ''}</td>
          <td class="num">${fmtN(r.pv)}</td>${useProbe ? `<td class="num">${r.uv ? fmtN(r.uv) : '—'}</td>` : ''}<td class="num">${r.pct}%</td>
        </tr>`).join('') || `<tr><td colspan="${useProbe ? 5 : 4}" class="rp-empty">暂无访问</td></tr>`}</tbody>
      </table>
    </div>

    <div class="card" style="margin-top:14px">
      <div class="card-head"><div class="card-title">连接协议</div>
        <span class="stat-foot">HTTP/3 占比 ${k.h3_pct}% · 来自 nginx 日志的 $server_protocol</span></div>
      ${(d.protocols || []).length ? `<div class="rp-bars">${barRows(d.protocols, 'name', 'pv', 'name')}</div>`
        : `<div class="rp-empty">${esc(d.protocols_note || '这批日志里没有协议字段')}</div>`}
      <div class="rp-note">站点开了 HTTP/3 后，浏览器首次访问走 h2，拿到 Alt-Svc 后自动切到 h3；这里能直接看到切换有没有发生。</div>
    </div>

    <div class="rp-grid2" style="margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">设备与浏览器</div></div>
        <div class="rp-bars">${barRows(useProbe ? (probe.devices || []) : (d.devices || []))}</div>
        <div class="rp-note">浏览器</div>
        <div class="rp-bars" style="margin-top:6px">${barRows(useProbe ? (probe.browsers || []) : (d.browsers || []), 'name', 'pv', 'name')}</div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">热门页面 / 爬虫</div></div>
        <div class="rp-bars">${barRows(useProbe ? (probe.top_pages || []) : (d.top_paths || []), 'path', 'pv', 'path')}</div>
        <div class="rp-note">爬虫（日志口径）</div>
        <div class="rp-bars" style="margin-top:6px">${barRows(d.bots || [], 'name', 'pv', 'name')}</div>
      </div>
    </div>

    <div class="rp-grid2" style="margin-top:14px">
      <div class="card">
        <div class="card-head"><div class="card-title">IP 属地接口</div>
          <span class="stat-foot">第三方开放接口 · 缓存 12 小时</span></div>
        <div class="field"><label>接口</label>
          <select id="geo-provider">
            <option value="ip-api" ${geoConf.provider === 'ip-api' ? 'selected' : ''}>ip-api.com（免费批量 100 个/请求，中文地名，默认）</option>
            <option value="ip-sb" ${geoConf.provider === 'ip-sb' ? 'selected' : ''}>api.ip.sb（HTTPS，一次一个）</option>
            <option value="custom" ${geoConf.provider === 'custom' ? 'selected' : ''}>自填 URL 模板</option>
            <option value="off" ${geoConf.provider === 'off' ? 'selected' : ''}>关闭（只用内网判断）</option>
          </select></div>
        <div class="field"><label>URL 模板（{ip} 占位，选「自填」时用）</label>
          <input id="geo-url" value="${esc(geoConf.custom_url || '')}" placeholder="https://ipapi.co/{ip}/json/"></div>
        <div class="field"><label>缓存时长（小时，默认 12）</label>
          <input id="geo-ttl" type="number" min="1" max="168" value="${geoConf.ttl_hours || 12}"></div>
        <div class="card-actions">
          <button class="btn primary sm" id="geo-save">保存并自测</button>
          <button class="btn sm ghost" id="geo-test">只自测</button>
          <button class="btn sm ghost" id="geo-purge">清空属地缓存</button>
        </div>
        <div class="rp-note" id="geo-out">缓存 ${cache.fresh || 0} 条有效 · ${cache.stale || 0} 条过期</div>
      </div>
      <div class="card">
        <div class="card-head"><div class="card-title">统计探针</div>
          <span class="stat-foot">${d.probe && d.probe.on ? '已收到数据' : '还没收到数据'}</span></div>
        <div class="rp-note">探针由 nginx 自动注入到站点的 HTML 里（<code>/__qp_stat.js</code>），
          浏览器端上报，爬虫不发 JS，所以这里的数据天然是真人流量。
          不想要就在下面关掉，或者只在部分站点开。</div>
        <div class="rp-note" id="stat-sites" style="margin-top:10px">加载中…</div>
        <div class="card-actions">
          <button class="btn sm ghost" id="stat-purge">清空本站探针数据</button>
        </div>
      </div>
    </div>`;

  $('#rp-site').onchange = e => { state.rpSite = e.target.value; renderReport(); };
  $$('[data-rp]').forEach(b => b.onclick = () => { state.rpHours = +b.dataset.rp; renderReport(); });
  $('#rp-refresh').onclick = renderReport;

  const geoOut = $('#geo-out');
  const doTest = async (save) => {
    geoOut.textContent = '测试中…';
    const body = { provider: $('#geo-provider').value, custom_url: $('#geo-url').value.trim(), ttl_hours: +$('#geo-ttl').value || 12, enabled: true };
    if (body.provider === 'off') body.enabled = false;
    try {
      const r = await api('/report/geo', { method: 'POST', body });
      const p = r.probe || {};
      geoOut.innerHTML = p.ok
        ? `接口正常：${esc(p.sample)} → ${esc((p.result.country || '') + ' ' + (p.result.region || '') + ' ' + (p.result.city || ''))}（${p.ms}ms）`
        : `接口没通：${esc(p.error || '未知错误')}`;
      if (save) renderReport();
    } catch (e) { geoOut.textContent = '保存失败：' + e.message; }
  };
  $('#geo-save').onclick = () => doTest(true);
  $('#geo-test').onclick = () => doTest(false);
  $('#geo-purge').onclick = async () => {
    const r = await api('/report/geo/purge', { method: 'POST', body: {} });
    toast(`已清掉 ${r.removed} 条属地缓存`, 'ok');
    renderReport();
  };
  $('#stat-purge').onclick = async () => {
    const r = await api('/stats/purge', { method: 'POST', body: { site: sel } });
    toast(`已清掉 ${r.removed} 条探针数据`, 'ok');
    renderReport();
  };
  api('/stats').then(st => {
    state.rpSites = st.sites || [];
    $('#stat-sites').innerHTML = (st.sites || []).map(s =>
      `<div class="rp-bar-row" style="grid-template-columns:1fr auto auto;gap:8px">
         <span>${esc(s.name)}</span>
         <span class="rp-tag ${s.on ? '' : 'warn'}">${s.on ? '注入中' : '已关'}</span>
         <button class="btn sm ghost" data-stat-toggle="${esc(s.name)}" data-on="${s.on ? 0 : 1}">${s.on ? '关闭' : '开启'}</button>
       </div>`).join('');
    $$('[data-stat-toggle]').forEach(b => b.onclick = async () => {
      await api('/stats', { method: 'POST', body: { site: b.dataset.statToggle, on: b.dataset.on === '1' } });
      toast('已生效，nginx 已重新加载', 'ok');
      renderReport();
    });
    const siteSel = $('#rp-site');
    if (siteSel && !state.rpSites.some(s => s.name === sel)) renderReport();
  }).catch(() => {});
}
