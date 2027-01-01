/* ==========================================================================
   Game Library — frontend (vanilla JS, pywebview bridge)
   ========================================================================== */
'use strict';

const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

const S = {
  api: null,
  version: '',
  settings: {},
  items: [],
  byPath: new Map(),
  filtered: [],
  picked: new Set(),
  pickOrder: [],
  selected: null,
  view: 'covers',
  sort: 'title',
  filter: { console: 'all', type: 'all', fmt: 'all', drive: 'all' },
  farsi: false,
  onlyFav: false,
  query: '',
  covers: new Map(),      // key path|size -> dataURL | null
  coverWait: new Map(),   // key -> [elements]
  lastRoots: [],
  restored: false,
  restoredMtime: 0,
  fav: new Set(),         // favourite paths (persisted in settings.favorites)
  scanning: false,
  scanTimer: null,
  loadingLibrary: false,
};

const CON_NAME = { ps5: 'PS5', ps4: 'PS4', ps3: 'PS3' };
const TYPE_NAME = { game: 'BASE', patch: 'UPDATE', dlc: 'DLC' };
const TYPE_LABEL = { game: 'Base', patch: 'Update', dlc: 'DLC' };

/* Shared PKG Viewer signature: the same format icons + colours as PKG Viewer. */
const FMT_META = {
  pkg:    { icon: 'icons/pkg.png',    short: 'PKG', label: 'PKG',         cls: 'fmt-pkg',    color: '#d4d4d8' },
  iso:    { icon: 'icons/iso.png',    short: 'ISO', label: 'ISO image',   cls: 'fmt-iso',    color: '#d8a36c' },
  exfat:  { icon: 'icons/exfat.png',  short: 'EXF', label: 'exFAT image', cls: 'fmt-exfat',  color: '#4fc7a4' },
  ffpfsc: { icon: 'icons/ffpfsc.png', short: 'PFS', label: 'FFPFSC image', cls: 'fmt-ffpfsc', color: '#e5b25c' },
  ffpkg:  { icon: 'icons/ffpkg.png',  short: 'FPK', label: 'FFPKG image', cls: 'fmt-ffpkg',  color: '#b07ac9' },
  folder: { icon: 'icons/folder.png', short: 'APP', label: 'App folder',  cls: 'fmt-folder', color: '#9ca3af' },
};
function fmtKey(it) { const f = String((it && it.fmt) || '').toLowerCase(); return FMT_META[f] ? f : '?'; }
function fmtMeta(it) {
  const k = fmtKey(it);
  if (FMT_META[k]) return FMT_META[k];
  const raw = String((it && it.fmt) || '').toLowerCase();
  return { icon: '', short: raw ? raw.toUpperCase().slice(0, 3) : '?', label: raw ? raw.toUpperCase() : '—', cls: 'fmt-other', color: '#6b7280' };
}
function fmtIcon(it, extraCls = '') {
  const m = fmtMeta(it);
  return m.icon ? `<img class="fmt-ic ${extraCls}" src="${m.icon}" alt="">` : '';
}
const fmtClass = it => fmtMeta(it).cls;
const fmtShort = it => fmtMeta(it).short;
const sigInfo = it => it && it.sig === 'official' ? { label: 'Official PKG (retail)', cls: 'sig-official' }
  : it && it.sig === 'fpkg' ? { label: 'FPKG', cls: 'sig-fpkg' } : { label: '—', cls: '' };
const ICON = {
  check: '<svg class="ic" viewBox="0 0 24 24"><path d="m5 12 5 5L20 7"/></svg>',
  box: '<svg class="ic" viewBox="0 0 24 24"><path d="M21 8 12 3 3 8v8l9 5 9-5z"/><path d="m3 8 9 5 9-5M12 13v8"/></svg>',
  folder: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/></svg>',
  search: '<svg class="ic" viewBox="0 0 24 24"><circle cx="11" cy="11" r="7"/><path d="m20 20-3.4-3.4"/></svg>',
  layers: '<svg class="ic" viewBox="0 0 24 24"><path d="m12 3 9 5-9 5-9-5z"/><path d="m3 13 9 5 9-5"/></svg>',
  pdf: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 4v11m0 0-4-4m4 4 4-4"/><path d="M5 19h14"/></svg>',
  undo: '<svg class="ic" viewBox="0 0 24 24"><path d="M9 7 4 12l5 5"/><path d="M4 12h9a6 6 0 0 1 6 6v1"/></svg>',
  edit: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 20h4l10-10-4-4L4 16z"/><path d="m13 7 4 4"/></svg>',
  layers2: '<svg class="ic" viewBox="0 0 24 24"><rect x="4" y="4" width="16" height="5" rx="1.5"/><rect x="4" y="11" width="16" height="5" rx="1.5"/><rect x="4" y="18" width="10" height="2.5" rx="1.2"/></svg>',
  shield: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 3 5 6v6c0 4.4 3 7.6 7 9 4-1.4 7-4.6 7-9V6z"/><path d="m9 12 2 2 4-4"/></svg>',
  organize: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 7h6l2 2h8"/><path d="M4 7v11a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2v-7"/><path d="M12 11v6m0 0-2.5-2.5M12 17l2.5-2.5"/></svg>',
  revert: '<svg class="ic" viewBox="0 0 24 24"><path d="M4 12a8 8 0 1 0 2.3-5.7"/><path d="M4 5v5h5"/></svg>',
  warn: '<svg class="ic" viewBox="0 0 24 24"><path d="M12 4 3 20h18z"/><path d="M12 10v4m0 3v.4"/></svg>',
  info: '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/></svg>',
  ok: '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="m8 12 3 3 5-6"/></svg>',
  disc: '<svg class="ic" viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="2.5"/></svg>',
  star: '<svg class="ic" viewBox="0 0 24 24"><path d="m12 3.6 2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8L3.5 9.8l5.9-.9z"/></svg>',
  sync: '<svg class="ic" viewBox="0 0 24 24"><path d="M20 11a8 8 0 1 0-2.3 5.7"/><path d="M20 5v6h-6"/></svg>',
  pulse: '<svg class="ic" viewBox="0 0 24 24"><path d="M3 12h4l2-5 4 10 2-5h6"/></svg>',
  copy: '<svg class="ic" viewBox="0 0 24 24"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>',
  tools: '<svg class="ic" viewBox="0 0 24 24"><path d="M14.5 6.5a4 4 0 0 0-5.2 5.2L3 18l3 3 6.3-6.3a4 4 0 0 0 5.2-5.2l-2.4 2.4-2.1-.6-.6-2.1z"/></svg>',
  close: '<svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg>',
};

/* ------------------------------ helpers ------------------------------ */
function esc(s) {
  return String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}
function fmtSize(n) {
  // Matches core fmt_size() in pkgviewer.py (decimal SI units) so totals agree everywhere.
  n = Number(n || 0);
  if (!isFinite(n) || n <= 0) return '0 B';
  if (n >= 1e9) return (n / 1e9).toFixed(2) + ' GB';
  if (n >= 1e6) return (n / 1e6).toFixed(1) + ' MB';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + ' KB';
  return Math.round(n) + ' B';
}
function fmtDate(ts, withTime) {
  if (!ts) return '—';
  const d = new Date(ts * 1000);
  if (isNaN(d.getTime())) return '—';
  const p = n => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}` + (withTime ? ` ${p(d.getHours())}:${p(d.getMinutes())}` : '');
}
function baseName(p) { return String(p || '').replace(/[\\/]+$/, '').split(/[\\/]/).pop() || ''; }
function dirName(p) { const s = String(p || '').replace(/[\\/]+$/, ''); const i = Math.max(s.lastIndexOf('\\'), s.lastIndexOf('/')); return i > 0 ? s.slice(0, i) : s; }
function debounce(fn, ms) { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; }
async function call(name, ...args) {
  if (!S.api || !S.api[name]) throw new Error('API not ready: ' + name);
  return await S.api[name](...args);
}
function toast(msg, kind = 'info', ms = 4200) {
  const root = $('#toast-root');
  const t = document.createElement('div');
  t.className = `toast ${kind}`;
  const ic = kind === 'ok' ? ICON.ok : kind === 'err' ? ICON.warn : kind === 'warn' ? ICON.warn : ICON.info;
  t.innerHTML = `${ic}<div>${esc(msg)}</div>`;
  root.appendChild(t);
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 280); }, ms);
}
function setStatus(msg, kind = 'idle') {
  $('#status-text').textContent = msg;
  const dot = $('#status-dot');
  dot.className = 'status-dot' + (kind === 'ok' ? ' ok' : kind === 'busy' ? ' busy' : kind === 'err' ? ' err' : '');
}
async function copyToClipboard(text) {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; }
  } catch (e) { /* fall through */ }
  try {
    const ta = document.createElement('textarea');
    ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove();
    return true;
  } catch (e) { return false; }
}
async function copyAny(text) {
  // Prefer the Python side (Win32 clipboard) — always works inside WebView2, even without a user gesture.
  try { const cb = await call('copy_to_clipboard', text); if (cb && cb.ok) return true; } catch (e) { /* fall through */ }
  return await copyToClipboard(text);
}
function showBusy(title, detail = '') {
  $('#busy-title').textContent = title;
  $('#busy-detail').textContent = detail || '';
  $('#busy-overlay').classList.remove('hidden');
}
function hideBusy() { $('#busy-overlay').classList.add('hidden'); }
async function withBusy(title, detail, fn) {
  showBusy(title, detail);
  try { return await fn(); } finally { hideBusy(); }
}

/* ------------------------------ modal ------------------------------ */
function openModal(opts) {
  const { title, sub = '', width = 480, body = '', foot = '', onMount = null, onClose = null } = opts;
  const root = $('#modal-root');
  const back = document.createElement('div');
  back.className = 'modal-backdrop';
  back.innerHTML = `<div class="modal" style="--mw:${width}px" role="dialog" aria-modal="true">
    <div class="modal-head">
      <div><div class="modal-title">${esc(title)}</div>${sub ? `<div class="modal-sub">${sub}</div>` : ''}</div>
      <button class="modal-close" title="Close (Esc)"><svg class="ic" viewBox="0 0 24 24"><path d="M6 6l12 12M18 6 6 18"/></svg></button>
    </div>
    <div class="modal-body">${body}</div>
    ${foot ? `<div class="modal-foot">${foot}</div>` : ''}
  </div>`;
  root.appendChild(back);
  const close = () => {
    if (!back.isConnected) return;
    back.remove();
    if (onClose) { try { onClose(); } catch (e) { /* ignore */ } }
  };
  back.addEventListener('mousedown', e => { if (e.target === back) close(); });
  back.querySelector('.modal-close').addEventListener('click', close);
  if (onMount) onMount(back, close);
  const firstInput = back.querySelector('input.input:not([readonly])');
  if (firstInput) setTimeout(() => { try { firstInput.focus(); firstInput.select(); } catch (e) {} }, 40);
  return { el: back, close };
}
function closeTopModal() {
  const backs = $$('#modal-root .modal-backdrop');
  if (!backs.length) return false;
  const top = backs[backs.length - 1];
  const btn = top.querySelector('.modal-close');
  if (btn) btn.click(); else top.remove();
  return true;
}

/* ============================== state ============================== */
function setItems(items) {
  S.items = Array.isArray(items) ? items : [];
  S.byPath = new Map(S.items.map(it => [it.path, it]));
  S.covers.clear();
  S.coverWait.clear();
}
async function reloadItems() {
  const items = await call('get_items');
  setItems(items);
  return items;
}
function orderedPicked() {
  const pos = new Map(S.pickOrder.map((p, i) => [p, i]));
  return [...S.picked].map(p => S.byPath.get(p)).filter(Boolean)
    .sort((a, b) => (pos.get(a.path) ?? 1e9) - (pos.get(b.path) ?? 1e9));
}
function selectedItem() { return S.selected ? S.byPath.get(S.selected) || null : null; }

function matches(it) {
  const f = S.filter;
  if (f.console !== 'all' && it.console !== f.console) return false;
  if (f.type !== 'all' && it.ptype !== f.type) return false;
  if (f.fmt !== 'all' && (it.fmt || '?') !== f.fmt) return false;
  if (f.drive !== 'all' && it.drive !== f.drive) return false;
  if (S.farsi && !it.fa) return false;
  if (S.onlyFav && !S.fav.has(it.path)) return false;
  if (S.query) {
    const hay = `${it.title} ${it.title_id} ${it.region} ${it.content_id} ${it.path} ${it.version} ${it.platform} ${it.filename}`.toLowerCase();
    if (!hay.includes(S.query)) return false;
  }
  return true;
}
function computeFiltered() {
  const arr = S.items.filter(matches);
  switch (S.sort) {
    case 'size': arr.sort((a, b) => (b.size - a.size) || a.title.localeCompare(b.title)); break;
    case 'added': arr.sort((a, b) => ((b.ctime || 0) - (a.ctime || 0)) || a.title.localeCompare(b.title)); break;
    case 'modified': arr.sort((a, b) => ((b.mtime || 0) - (a.mtime || 0)) || a.title.localeCompare(b.title)); break;
    default: arr.sort((a, b) => a.title.toLowerCase().localeCompare(b.title.toLowerCase()) || a.title_id.localeCompare(b.title_id));
  }
  S.filtered = arr;
}
function hasActiveFilters() {
  return !!(S.query || S.farsi || S.onlyFav || Object.values(S.filter).some(v => v !== 'all'));
}
function countsFor(group, value) {
  const items = S.items;
  if (value === 'all') return items.length;
  if (group === 'console') return items.filter(i => i.console === value).length;
  if (group === 'type') return items.filter(i => i.ptype === value).length;
  if (group === 'fmt') return items.filter(i => (i.fmt || '?') === value).length;
  if (group === 'drive') return items.filter(i => i.drive === value).length;
  if (group === 'farsi') return items.filter(i => i.fa).length;
  if (group === 'fav') return items.filter(i => S.fav.has(i.path)).length;
  return 0;
}

/* ============================== covers ============================== */
let coverObserver = null;
function disconnectCoverObserver() {
  if (coverObserver) { try { coverObserver.disconnect(); } catch (e) {} coverObserver = null; }
}
function observeCovers() {
  disconnectCoverObserver();
  const targets = $$('[data-cover]');
  if (!targets.length) return;
  if (!('IntersectionObserver' in window)) { targets.forEach(requestCover); return; }
  coverObserver = new IntersectionObserver(entries => {
    for (const en of entries) {
      if (en.isIntersecting) {
        try { coverObserver.unobserve(en.target); } catch (e) {}
        requestCover(en.target);
      }
    }
  }, { root: null, rootMargin: '260px 0px' });
  targets.forEach(t => coverObserver.observe(t));
}
function requestCover(el) {
  const path = el.dataset.path;
  const size = Number(el.dataset.size || 320);
  if (!path) return;
  const key = `${path}|${size}`;
  if (S.covers.has(key)) { applyCover(el, key); return; }
  if (!S.coverWait.has(key)) {
    S.coverWait.set(key, []);
    call('get_cover', path, size).then(url => {
      S.covers.set(key, url || null);
      const list = S.coverWait.get(key) || [];
      S.coverWait.delete(key);
      list.forEach(e => applyCover(e, key));
    }).catch(() => {
      S.covers.set(key, null);
      const list = S.coverWait.get(key) || [];
      S.coverWait.delete(key);
      list.forEach(e => applyCover(e, key));
    });
  }
  S.coverWait.get(key).push(el);
}
function applyCover(el, key) {
  if (!el || !el.isConnected) return;
  const url = S.covers.get(key);
  const box = el.closest('.cover-box, .lr-thumb, .det-cover, .card');
  if (!url) {
    el.remove();
    if (box) box.classList.remove('loading');
    return;
  }
  const done = () => { el.classList.add('loaded'); const b = el.closest('.cover-box, .lr-thumb, .det-cover'); if (b) b.classList.remove('loading'); };
  el.onload = done;
  el.src = url;
  if (el.complete && el.naturalWidth) done();
}

/* ============================== sidebar ============================== */
const SIDEBAR = [
  ['COLLECTION', 'console', [['all', 'All games', ''], ['ps5', 'PlayStation 5', 'ps5'], ['ps4', 'PlayStation 4', 'ps4'], ['ps3', 'PlayStation 3', 'ps3']]],
  ['TYPE', 'type', [['all', 'All types', ''], ['game', 'Base games', 'pt-base'], ['patch', 'Updates', 'pt-patch'], ['dlc', 'DLC / add-ons', 'pt-dlc']]],
  ['FORMAT', 'fmt', [['all', 'Any format', ''], ['pkg', 'PKG', 'fmt:pkg'], ['iso', 'ISO image', 'fmt:iso'], ['exfat', 'exFAT image', 'fmt:exfat'], ['ffpfsc', 'FFPFSC image', 'fmt:ffpfsc'], ['ffpkg', 'FFPKG image', 'fmt:ffpkg'], ['folder', 'App folder', 'fmt:folder']]],
];
function renderSidebar() {
  const root = $('#side-filters');
  if (!root) return;
  let html = '';
  const row = (group, value, label, ic) => {
    const active = group === 'fav' ? S.onlyFav : group === 'farsi' ? S.farsi : S.filter[group] === value;
    const n = countsFor(group, value);
    const off = (!S.items.length || (value !== 'all' && n === 0 && !active)) ? ' off' : '';
    let lead = '', nameCls = '';
    if (ic && ic.startsWith('fmt:')) {
      const k = ic.slice(4);
      lead = `<img class="sico" src="${FMT_META[k].icon}" alt="">`;
      nameCls = ' ' + FMT_META[k].cls;
    } else if (ic === 'pt-base') lead = `<span class="sdot" style="background:var(--base)"></span>`;
    else if (ic === 'pt-patch') lead = `<span class="sdot" style="background:var(--update)"></span>`;
    else if (ic === 'pt-dlc') lead = `<span class="sdot" style="background:var(--dlc)"></span>`;
    else if (ic === 'fav') lead = `<span class="sstar">★</span>`;
    else if (ic) lead = `<span class="sdot ${ic}"></span>`;
    const on = group === 'fav' ? S.onlyFav : group === 'farsi' ? S.farsi : false;
    const countTxt = (group === 'fav' || group === 'farsi') ? (on ? '✓' : n) : n;
    return `<button class="srow${active ? ' active' : ''}${off}" data-group="${group}" data-value="${esc(value)}">
      ${lead}<span class="sname${nameCls}">${esc(label)}</span><span class="scount">${countTxt}</span></button>`;
  };
  for (const [sec, group, opts] of SIDEBAR) {
    html += `<div class="side-sec">${sec}</div>`;
    for (const [val, label, ic] of opts) {
      if (group === 'fmt' && val !== 'all' && countsFor('fmt', val) === 0 && S.filter.fmt !== val && S.items.length) continue;
      html += row(group, val, label, ic);
    }
  }
  const drives = [...new Set(S.items.map(i => i.drive).filter(d => d && d !== '?'))].sort();
  if (drives.length) {
    html += `<div class="side-sec">DRIVE</div>`;
    html += row('drive', 'all', 'Any drive', '');
    for (const d of drives) html += row('drive', d, 'Drive ' + d, '');
  }
  html += `<div class="side-sec">TAG</div>` + row('fav', 'on', 'Favorites', 'fav') + row('farsi', 'on', 'Farsi subtitle only', '');
  root.innerHTML = html;
}
function renderStats() {
  const items = S.items;
  const total = items.length;
  const size = items.reduce((a, i) => a + (i.size || 0), 0);
  $('#stats-total').textContent = `${total} title${total === 1 ? '' : 's'}`;
  $('#stats-size').textContent = fmtSize(size);
  const n = { game: 0, patch: 0, dlc: 0 };
  items.forEach(i => { if (n[i.ptype] != null) n[i.ptype]++; });
  const sum = Math.max(1, n.game + n.patch + n.dlc);
  const bar = $('#type-bar');
  bar.children[0].style.width = (n.game / sum * 100) + '%';
  bar.children[1].style.width = (n.patch / sum * 100) + '%';
  bar.children[2].style.width = (n.dlc / sum * 100) + '%';
  bar.style.display = total ? 'flex' : 'none';
  $('#stats-legend').innerHTML = total
    ? `<span class="lg-base"><b>${n.game}</b> base</span><span class="lg-upd"><b>${n.patch}</b> updates</span><span class="lg-dlc"><b>${n.dlc}</b> DLC</span>`
    : '';
}

/* ============================== center header ============================== */
function filterTitle() {
  const bits = [];
  const f = S.filter;
  if (f.console !== 'all') bits.push(CON_NAME[f.console] || f.console);
  if (f.type !== 'all') bits.push({ game: 'Base games', patch: 'Updates', dlc: 'DLC' }[f.type] || f.type);
  if (f.fmt !== 'all') bits.push((FMT_META[f.fmt] ? FMT_META[f.fmt].short : (f.fmt || '?').toUpperCase()));
  if (f.drive !== 'all') bits.push('Drive ' + f.drive);
  if (S.onlyFav) bits.push('★ Favorites');
  if (S.farsi) bits.push('Farsi subtitle');
  if (S.query) bits.push(`“${S.query}”`);
  return bits.length ? bits.join(' · ') : 'All games';
}
function renderCenterHead() {
  const items = S.filtered;
  const total = items.reduce((a, i) => a + (i.size || 0), 0);
  $('#center-title').textContent = filterTitle();
  if (!S.items.length) {
    $('#center-sub').textContent = S.loadingLibrary ? 'Loading…' : 'No library loaded yet';
  } else {
    let sub = `${items.length} title${items.length === 1 ? '' : 's'} · ${fmtSize(total)}`;
    if (items.length !== S.items.length) sub += `  (of ${S.items.length})`;
    if (hasActiveFilters()) sub += '  · filtered';
    $('#center-sub').textContent = sub;
  }
}

/* ============================== empty / welcome ============================== */
function renderEmpty(kind) {
  const ev = $('#empty-view');
  ev.classList.remove('hidden');
  let html = '';
  if (kind === 'welcome') {
    html = `<div class="empty-card">
      <div class="empty-logo"><img src="../assets/logo.png" alt=""></div>
      <div class="empty-title">Build your game archive</div>
      <div class="empty-desc">Point Game Library at your drives or a folder. It indexes PS3, PS4 and PS5 packages, disc images and app folders — then lets you browse the collection and export picked titles as a PDF.</div>
      <div class="empty-cta">
        <button class="btn primary" data-act="scan-all">${ICON.layers} Scan all drives</button>
        <button class="btn ghost" data-act="pick-folder">${ICON.folder} Choose folder…</button>
      </div>
      <div class="empty-feats">
        <span class="empty-feat">${ICON.box} .pkg · .exfat · .ffpfsc · .ffpkg</span>
        <span class="empty-feat">${ICON.layers} Multi-part PKGs merged</span>
        <span class="empty-feat">${ICON.search} Smart dev-folder skip</span>
        <span class="empty-feat">${ICON.pdf} PDF · TXT export</span>
      </div>
      <div class="empty-note">Windows, system, build &amp; dev folders (<b>dist</b>, <b>build</b>, <b>obj</b>, <b>node_modules</b>, <b>OpenCode</b>, <b>GitHub</b>, …) are skipped automatically.<br>You can also open a saved <b>.gamelibrary</b> snapshot from the Library menu.</div>
    </div>`;
  } else if (kind === 'nofilter') {
    html = `<div class="empty-card">
      <div class="empty-title">No games match these filters</div>
      <div class="empty-desc">Try a different search, or clear the active sidebar filters to see the whole collection again.</div>
      <div class="empty-cta"><button class="btn primary" data-act="clear-filters">${ICON.revert} Clear filters</button></div>
    </div>`;
  } else {
    html = `<div class="empty-card">
      <div class="empty-title">No readable games found</div>
      <div class="empty-desc">${esc(kind || 'Nothing in this location could be parsed.')}</div>
      <div class="empty-cta">
        <button class="btn primary" data-act="scan-all">${ICON.layers} Scan all drives</button>
        <button class="btn ghost" data-act="pick-folder">${ICON.folder} Choose folder…</button>
      </div>
    </div>`;
  }
  ev.innerHTML = html;
}
function hideEmpty() { $('#empty-view').classList.add('hidden'); }

/* ============================== cover view ============================== */
function coverPlaceholderHTML(it, cls = 'cover-ph') {
  const con = it.console || 'ps5';
  return `<div class="${cls} ${con}"><span class="ph-con">${esc(CON_NAME[con] || 'PS')}</span><span class="ph-sub">NO COVER</span></div>`;
}
function renderCovers() {
  const view = $('#cover-view');
  const items = S.filtered;
  const html = [];
  for (let idx = 0; idx < items.length; idx++) {
    const it = items[idx];
    const picked = S.picked.has(it.path);
    const sel = it.path === S.selected;
    const con = it.console || 'ps5';
    const fm = fmtMeta(it);
    const fav = S.fav.has(it.path);
    const badge = it.ptype === 'patch' ? `<span class="type-badge update">UPDATE</span>`
      : it.ptype === 'dlc' ? `<span class="type-badge dlc">DLC</span>` : '';
    const split = it.parts_count > 1 ? `<span class="split-chip">${it.parts_count} PARTS</span>` : '';
    const img = it.has_cover
      ? `<img alt="" data-cover data-path="${esc(it.path)}" data-size="320">`
      : '';
    html.push(`<div class="card${sel ? ' selected' : ''}${picked ? ' picked' : ''}" data-path="${esc(it.path)}" data-idx="${idx}">
      <div class="cover-box${it.has_cover ? ' loading' : ''}">
        ${coverPlaceholderHTML(it)}${img}
        ${fm.icon ? `<img class="fmt-badge" src="${fm.icon}" alt="" title="${esc(fm.label)}">` : ''}
        <button class="pick${picked ? ' on' : ''}" data-pick title="Pick for export (Space)" aria-label="Pick">${ICON.check}</button>
        ${badge}${split}
      </div>
      <div class="card-title"><span class="fav-star${fav ? '' : ' hidden'}" style="margin:0 5px 0 0">★</span>${esc(it.title)}</div>
      <div class="card-meta">
        <span class="con ${con}">${esc(CON_NAME[con] || 'PS')}</span><span class="sep">·</span>
        <span class="fmt ${fm.cls}" title="${esc(fm.label)}">${esc(fm.short)}</span><span class="sep">·</span>
        <span class="sz">${esc(it.size_str)}</span>${it.fa ? `<span class="fa-chip">FA</span>` : ''}
      </div>
    </div>`);
  }
  view.innerHTML = html.join('');
  observeCovers();
}

/* ============================== list view ============================== */
function renderList() {
  const rows = [];
  for (let idx = 0; idx < S.filtered.length; idx++) {
    const it = S.filtered[idx];
    const picked = S.picked.has(it.path);
    const sel = it.path === S.selected;
    const con = it.console || 'ps5';
    const fm = fmtMeta(it);
    const fav = S.fav.has(it.path);
    const thumb = it.has_cover
      ? `<div class="lr-thumb loading"><img alt="" data-cover data-path="${esc(it.path)}" data-size="96"></div>`
      : `<div class="lr-thumb"><span class="lr-con ${con}">${esc(CON_NAME[con] || 'PS')}</span></div>`;
    rows.push(`<div class="list-row${sel ? ' selected' : ''}${picked ? ' picked' : ''}" data-path="${esc(it.path)}" data-idx="${idx}">
      <div class="c-pick lr-pick"><button class="pick-box${picked ? ' on' : ''}" data-pick title="Pick for export (Space)">${ICON.check}</button></div>
      <div class="c-thumb">${thumb}</div>
      <div class="c-title lr-title" title="${esc(it.title)}"><span class="fav-star${fav ? '' : ' hidden'}">★</span>${esc(it.title)}</div>
      <div class="c-type"><span class="lr-badge ${it.ptype}">${TYPE_NAME[it.ptype] || '?'}</span></div>
      <div class="c-con lr-con ${con}">${esc(CON_NAME[con] || 'PS')}</div>
      <div class="c-fmt lr-fmt ${fm.cls}" title="${esc(fm.label)}">${fm.icon ? `<img class="fmt-ic sm" src="${fm.icon}" alt="">` : ''}<span>${esc(fm.short)}</span></div>
      <div class="c-tid lr-mono">${esc(it.title_id)}</div>
      <div class="c-ver lr-mono">${esc(it.version)}</div>
      <div class="c-size lr-size">${esc(it.size_str)}</div>
      <div class="c-added lr-added">${esc(it.added || '—')}</div>
    </div>`);
  }
  $('#list-rows').innerHTML = rows.join('');
  observeCovers();
}

/* ============================== details ============================== */
let detailsSeq = 0;
function renderDetails() {
  const body = $('#details-body');
  const tag = $('#det-tag');
  const it = selectedItem();
  if (!it) {
    tag.textContent = '';
    body.innerHTML = `<div class="det-empty">${ICON.disc}<div>Select a game to see its cover,<br>metadata and actions.</div></div>`;
    return;
  }
  tag.textContent = 'selected';
  const con = it.console || 'ps5';
  const fm = fmtMeta(it);
  const sig = sigInfo(it);
  const picked = S.picked.has(it.path);
  const fav = S.fav.has(it.path);
  const chips = [
    `<span class="chip ${con}">${esc(CON_NAME[con] || 'PS')}</span>`,
    `<span class="chip ${it.ptype}">${esc(TYPE_NAME[it.ptype] || '?')}</span>`,
    `<span class="chip fmt ${fm.cls}">${fm.icon ? `<img class="fmt-ic" src="${fm.icon}" alt="">` : ''}${esc(fm.label)}</span>`,
  ];
  if (it.sig === 'official') chips.push('<span class="chip off">OFFICIAL PKG</span>');
  else if (it.sig === 'fpkg') chips.push('<span class="chip fpkg">FPKG</span>');
  if (it.fa) chips.push('<span class="chip fa">FA SUBTITLE</span>');
  if (it.parts_count > 1) chips.push(`<span class="chip split">SPLIT ×${it.parts_count}</span>`);
  const cover = it.has_cover ? `<img id="det-img" alt="">` : coverPlaceholderHTML(it, 'det-ph');
  const badgeHtml = fm.icon ? `<img class="det-fmt-badge" src="${fm.icon}" alt="" title="${esc(fm.label)}">` : '';
  body.innerHTML = `
    <div class="det-cover" id="det-cover">${cover}${badgeHtml}</div>
    <div class="det-titlerow">
      <div class="det-title">${esc(it.title)}</div>
      <button class="fav-btn${fav ? ' on' : ''}" id="det-fav" title="${fav ? 'Remove from favorites' : 'Add to favorites'}">${ICON.star}</button>
    </div>
    <div class="det-chips">${chips.join('')}</div>
    <div class="det-sep"></div>
    <div class="meta-row"><div class="meta-l">Title ID</div><div class="meta-v mono">${esc(it.title_id)}</div></div>
    <div class="meta-row"><div class="meta-l">Version</div><div class="meta-v">${esc(it.version)}</div></div>
    <div class="meta-row"><div class="meta-l">Region</div><div class="meta-v">${esc(it.region)}</div></div>
    <div class="meta-row"><div class="meta-l">Size</div><div class="meta-v">${esc(it.size_str)}${it.parts_count > 1 ? ` <span style="color:var(--muted)">· total of ${it.parts_count} parts</span>` : ''}</div></div>
    <div class="meta-row"><div class="meta-l">Format</div><div class="meta-v"><span class="fmt-inline ${fm.cls}">${fm.icon ? `<img class="fmt-ic sm" src="${fm.icon}" alt="">` : ''}${esc(fm.label)}</span></div></div>
    <div class="meta-row"><div class="meta-l">Platform</div><div class="meta-v">${esc(it.platform)}</div></div>
    <div class="meta-row"><div class="meta-l">Added</div><div class="meta-v">${esc(it.added)}</div></div>
    <div class="meta-row"><div class="meta-l">Modified</div><div class="meta-v">${esc(fmtDate(it.mtime, true))}</div></div>
    <div class="meta-row"><div class="meta-l">Signature</div><div class="meta-v"><span class="${sig.cls}">${esc(sig.label)}</span></div></div>
    ${it.content_id ? `<div class="meta-row"><div class="meta-l">Content ID</div><div class="meta-v mono">${esc(it.content_id)}</div></div>` : ''}
    <div class="meta-row"><div class="meta-l">File</div><div class="meta-v path">${esc(it.filename)}</div></div>
    <div class="meta-row"><div class="meta-l">Folder</div><div class="meta-v path">${esc(dirName(it.path))}<button class="copy-mini" data-copy="${esc(dirName(it.path))}" title="Copy folder path">copy</button></div></div>
    <div class="det-actions">
      <button class="btn ${picked ? 'ghost' : 'primary'}" id="det-pick">${picked ? '✓ Picked — click to unpick' : 'Pick for export'}</button>
      <div class="row">
        <button class="btn ghost" id="det-open" title="Reveal in Explorer (Enter)">${ICON.folder} Open folder</button>
        <button class="btn ghost" id="det-rename" title="Rename this title">${ICON.edit} Rename…</button>
      </div>
      <button class="btn ghost accent-line" id="det-organize" title="Move this title into an organized folder layout (presets, official PKG always kept apart from FPKG)">${ICON.organize} Organize into folders…</button>
    </div>`;
  // cover
  if (it.has_cover) {
    const seq = ++detailsSeq;
    const img = $('#det-img');
    const key = `${it.path}|480`;
    const show = url => {
      if (seq !== detailsSeq || !img || !img.isConnected) return;
      if (!url) {
        const box = $('#det-cover');
        if (box) box.innerHTML = coverPlaceholderHTML(it, 'det-ph') + badgeHtml;
        return;
      }
      img.onload = () => img.classList.add('loaded');
      img.src = url;
    };
    if (S.covers.has(key)) show(S.covers.get(key));
    else {
      call('get_cover', it.path, 480).then(url => {
        S.covers.set(key, url || null);
        if (it.path === S.selected) show(url || null);
      }).catch(() => {});
    }
  }
  const pickBtn = $('#det-pick');
  if (pickBtn) pickBtn.addEventListener('click', () => togglePick(it.path));
  const openBtn = $('#det-open');
  if (openBtn) openBtn.addEventListener('click', () => openFolder(it.path));
  const renBtn = $('#det-rename');
  if (renBtn) renBtn.addEventListener('click', () => openRenameModal(it.path));
  const orgBtn = $('#det-organize');
  if (orgBtn) orgBtn.addEventListener('click', () => openOrganizeModal(organizePathsFor(it.path)));
  const favBtn = $('#det-fav');
  if (favBtn) favBtn.addEventListener('click', () => toggleFav(it.path));
  const copyBtn = body.querySelector('[data-copy]');
  if (copyBtn) copyBtn.addEventListener('click', async e => {
    e.stopPropagation();
    if (await copyAny(copyBtn.dataset.copy)) toast('Folder path copied', 'ok', 1800);
  });
}

/* ============================== selection & picks ============================== */
function selectPath(path, opts = {}) {
  if (!path) return;
  if (S.selected === path && !opts.force) return;
  S.selected = path;
  updateSelectionDOM();
  renderDetails();
  if (opts.scroll) {
    const el = findElByPath(S.view === 'covers' ? '#cover-view' : '#list-rows', path);
    if (el) el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }
}
function findElByPath(rootSel, path) {
  const root = $(rootSel);
  if (!root) return null;
  for (const el of root.querySelectorAll('[data-path]')) if (el.dataset.path === path) return el;
  return null;
}
function updateSelectionDOM() {
  for (const el of $$('#cover-view .card, #list-rows .list-row')) {
    el.classList.toggle('selected', el.dataset.path === S.selected);
  }
}
function togglePick(path) {
  if (!path) return;
  if (S.picked.has(path)) {
    S.picked.delete(path);
    S.pickOrder = S.pickOrder.filter(p => p !== path);
  } else {
    S.picked.add(path);
    S.pickOrder.push(path);
  }
  updatePickDOM(path);
  updatePickedUI();
  renderDetails();
}
function updatePickDOM(path) {
  const on = S.picked.has(path);
  for (const root of ['#cover-view', '#list-rows']) {
    const el = findElByPath(root, path);
    if (!el) continue;
    el.classList.toggle('picked', on);
    el.querySelectorAll('[data-pick]').forEach(b => b.classList.toggle('on', on));
  }
}
function updateFavDOM(path, on) {
  for (const root of ['#cover-view', '#list-rows']) {
    const el = findElByPath(root, path);
    if (!el) continue;
    el.querySelectorAll('.fav-star').forEach(s => s.classList.toggle('hidden', !on));
  }
}
function toggleFav(path, opts = {}) {
  if (!path) return;
  const on = !S.fav.has(path);
  if (on) S.fav.add(path); else S.fav.delete(path);
  call('save_settings', { favorites: [...S.fav] }).catch(() => {});
  updateFavDOM(path, on);
  renderSidebar();
  if (S.onlyFav && !on) refreshAll();
  else if (opts.renderDetails !== false) renderDetails();
  setStatus(on ? 'Added to favorites ★' : 'Removed from favorites', 'idle');
}
function updatePickedUI() {
  const pick = orderedPicked();
  const st = pick.reduce((a, i) => a + (i.size || 0), 0);
  const sum = $('#pick-summary');
  if (pick.length) { sum.textContent = `✓ ${pick.length} picked · ${fmtSize(st)}`; sum.classList.add('on'); }
  else { sum.textContent = 'No picks'; sum.classList.remove('on'); }
  const hasLib = S.items.length > 0;
  $('#btn-clear-picks').disabled = !pick.length;
  for (const id of ['btn-pdf', 'btn-txt', 'btn-copy']) $('#' + id).disabled = !hasLib;
}
function exportItems() {
  const pick = orderedPicked();
  if (pick.length) return { items: pick, tag: 'picked' };
  const sel = selectedItem();
  if (sel) return { items: [sel], tag: 'selected' };
  return { items: S.filtered.slice(), tag: 'shown' };
}
function openFolder(path) {
  call('open_folder', path).then(r => { if (r && r.ok === false) toast(r.error || 'Could not open folder', 'err'); });
}

/* ============================== refresh ============================== */
function refreshAll(opts = {}) {
  const keepSelected = opts.keepSelected !== false;
  computeFiltered();
  if (!S.items.length) S.selected = null;
  else if (!S.selected || !S.filtered.some(i => i.path === S.selected)) {
    if (!keepSelected || !S.selected) S.selected = S.filtered.length ? S.filtered[0].path : null;
    else S.selected = S.filtered.length ? S.filtered[0].path : null;
  }
  renderSidebar();
  renderStats();
  renderCenterHead();
  const covers = $('#cover-view'), list = $('#list-view'), empty = $('#empty-view');
  if (!S.items.length) {
    covers.classList.add('hidden'); list.classList.add('hidden');
    renderEmpty('welcome');
  } else if (!S.filtered.length) {
    covers.classList.add('hidden'); list.classList.add('hidden');
    renderEmpty('nofilter');
  } else {
    hideEmpty();
    if (S.view === 'covers') {
      list.classList.add('hidden'); covers.classList.remove('hidden');
      renderCovers();
    } else {
      covers.classList.add('hidden'); list.classList.remove('hidden');
      renderList();
    }
  }
  if (opts.scrollTop) { const cb = $('#center-body'); if (cb) cb.scrollTop = 0; }
  renderDetails();
  updatePickedUI();
}

/* ============================== events: views/lists ============================== */
function bindCenterEvents() {
  const cv = $('#cover-view');
  cv.addEventListener('click', e => {
    const card = e.target.closest('.card');
    if (!card) return;
    const path = card.dataset.path;
    const pickBtn = e.target.closest('[data-pick]');
    if (pickBtn) { e.stopPropagation(); togglePick(path); return; }
    selectPath(path);
  });
  cv.addEventListener('dblclick', e => {
    const card = e.target.closest('.card');
    if (card) openFolder(card.dataset.path);
  });
  cv.addEventListener('contextmenu', e => {
    const card = e.target.closest('.card'); if (!card) return;
    e.preventDefault();
    selectPath(card.dataset.path);
    openContextMenu(e.clientX, e.clientY, card.dataset.path);
  });
  const lr = $('#list-rows');
  lr.addEventListener('contextmenu', e => {
    const row = e.target.closest('.list-row'); if (!row) return;
    e.preventDefault();
    selectPath(row.dataset.path);
    openContextMenu(e.clientX, e.clientY, row.dataset.path);
  });
  lr.addEventListener('click', e => {
    const row = e.target.closest('.list-row');
    if (!row) return;
    const path = row.dataset.path;
    if (e.target.closest('[data-pick]')) { e.stopPropagation(); togglePick(path); return; }
    selectPath(path);
  });
  lr.addEventListener('dblclick', e => {
    const row = e.target.closest('.list-row');
    if (row) openFolder(row.dataset.path);
  });
  $('#empty-view').addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (!b) return;
    const act = b.dataset.act;
    if (act === 'scan-all') scanAllDrives();
    else if (act === 'pick-folder') pickFolder();
    else if (act === 'clear-filters') clearFilters();
  });
  $('#side-filters').addEventListener('click', e => {
    const b = e.target.closest('.srow');
    if (!b) return;
    const g = b.dataset.group, v = b.dataset.value;
    if (!S.items.length) { toast('Scan a library first.', 'info', 2000); return; }
    if (g === 'farsi') S.farsi = !S.farsi;
    else if (g === 'fav') S.onlyFav = !S.onlyFav;
    else S.filter[g] = v;
    refreshAll({ scrollTop: true });
  });
}

/* ============================== scan ============================== */
function showScanOverlay(show) {
  $('#scan-overlay').classList.toggle('hidden', !show);
}
function setScanUI(st) {
  const fill = $('#scan-fill'), detail = $('#scan-detail'), count = $('#scan-count');
  if (st.phase === 'find') {
    fill.classList.add('indet'); fill.style.width = '';
    detail.textContent = st.current || 'Finding games…';
    count.textContent = st.done ? `${st.done} folders` : '';
    $('#scan-title').textContent = 'Looking for games…';
  } else if (st.phase === 'parse') {
    fill.classList.remove('indet');
    const pct = st.total ? Math.round(100 * st.done / st.total) : 0;
    fill.style.width = pct + '%';
    $('#scan-title').textContent = 'Reading game info…';
    detail.textContent = st.current ? `Reading: ${st.current}` : 'Reading game info…';
    count.textContent = `${st.done} / ${st.total}  ·  ${pct}%`;
  } else if (st.phase === 'done') {
    fill.classList.remove('indet'); fill.style.width = '100%';
    $('#scan-title').textContent = st.cancelled ? 'Scan cancelled' : 'Finishing…';
    detail.textContent = '';
    count.textContent = '';
  }
  $('#btn-cancel-scan').disabled = !!st.cancelled || !st.running;
}
async function startScan(roots, opts = {}) {
  if (S.scanning) { toast('A scan is already running.', 'warn'); return; }
  const res = await call('start_scan', roots, !!opts.fresh);
  if (!res || !res.ok) { toast((res && res.error) || 'Could not start scan', 'err'); return; }
  S.scanning = true;
  S.lastRoots = Array.isArray(roots) ? roots.slice() : [roots];
  showScanOverlay(true);
  setScanUI({ phase: 'find', running: true, done: 0, total: 0, current: '' });
  setStatus('Scanning…', 'busy');
  const tick = async () => {
    if (!S.scanning) return;
    let st;
    try { st = await call('scan_status'); } catch (e) { st = null; }
    if (!S.scanning) return;
    if (st) {
      setScanUI(st);
      if (!st.running && st.phase === 'done') { await finishScan(st); return; }
    }
    S.scanTimer = setTimeout(tick, 280);
  };
  S.scanTimer = setTimeout(tick, 250);
}
async function finishScan(st) {
  S.scanning = false;
  if (S.scanTimer) { clearTimeout(S.scanTimer); S.scanTimer = null; }
  showScanOverlay(false);
  await reloadItems();
  S.selected = null;
  S.picked.clear(); S.pickOrder = [];
  S.filter = { console: 'all', type: 'all', fmt: 'all', drive: 'all' };
  S.farsi = false; S.onlyFav = false; S.query = ''; $('#search').value = ''; updateSearchClear();
  refreshAll({ scrollTop: true });
  if (!S.items.length) {
    renderEmpty(st.error_samples && st.error_samples.length ? st.error_samples.slice(0, 3).join('; ') : 'Nothing in this location could be parsed.');
    setStatus('Scan finished — no readable games found.', 'err');
    return;
  }
  const bits = [];
  bits.push(st.cancelled ? 'Scan cancelled' : 'Scan complete');
  bits.push(`${st.count} title${st.count === 1 ? '' : 's'}`);
  bits.push(st.total_size_str || fmtSize(st.total_size));
  bits.push(`${(st.elapsed || 0).toFixed(1)}s`);
  if (st.split_groups) bits.push(`${st.split_groups} split PKG group${st.split_groups === 1 ? '' : 's'} merged`);
  if (st.errors) bits.push(`${st.errors} skipped`);
  const msg = bits.join('  ·  ');
  setStatus(msg, st.cancelled ? 'idle' : 'ok');
  toast(msg, st.cancelled ? 'info' : 'ok', 5200);
}
async function cancelScan() {
  try { await call('cancel_scan'); } catch (e) {}
  $('#scan-detail').textContent = 'Cancelling…';
  $('#btn-cancel-scan').disabled = true;
}
async function pickFolder() {
  const p = await call('pick_folder');
  if (p) { await startScan([p]); }
}
async function scanAllDrives() {
  const drives = await call('get_drives');
  const sel = drives.map(d => d.path).filter(p => !/^c:/i.test(p));
  if (!sel.length) { toast('No drives found.', 'err'); return; }
  await startScan(sel);
}
async function openDrivesModal() {
  const drives = await call('get_drives');
  if (!drives.length) { toast('No drives found.', 'err'); return; }
  const saved = (S.settings.drives && S.settings.drives.length) ? S.settings.drives : null;
  const sel = new Set(saved ? saved.filter(p => drives.some(d => d.path === p)) : drives.map(d => d.path).filter(p => !/^c:/i.test(p)));
  const body = `
    <div class="note-box">Pick the drives to scan. Game files, disc images and app folders are searched up to 6 levels deep. Windows, system, build &amp; dev folders are skipped automatically, and multi-part PKGs are merged into one title.</div>
    <div id="drive-list" style="margin-top:12px"></div>`;
  const foot = `<button class="btn ghost" id="dr-all">Select all</button>
    <button class="btn ghost" id="dr-none">Clear</button>
    <span style="flex:1"></span>
    <button class="btn ghost" data-close>Cancel</button>
    <button class="btn primary" id="dr-scan">${ICON.layers} Scan selected</button>`;
  openModal({
    title: 'Scan drives', sub: 'Choose your archive drives — files stay on their own drive.', width: 540, body, foot,
    onMount(el, close) {
      const draw = () => {
        const host = $('#drive-list', el);
        host.innerHTML = drives.map(d => {
          const used = d.total ? Math.max(0, Math.min(100, 100 * (d.total - d.free) / d.total)) : 0;
          const sys = /^c:/i.test(d.path);
          const on = sel.has(d.path);
          return `<div class="drive-row${on ? ' on' : ''}" data-drive="${esc(d.path)}">
            <span class="pick-box${on ? ' on' : ''}">${ICON.check}</span>
            <div class="drive-letter">${esc(d.letter || '?')}${sys ? '' : ':'}</div>
            <div class="drive-info">
              <div class="drive-name">Drive ${esc(d.letter || '?')}${sys ? '<span class="sys">System — not needed</span>' : ''}</div>
              <div class="drive-meta">${d.total ? `${esc(d.free_str)} free of ${esc(d.total_str)}` : 'No media / unavailable'}</div>
            </div>
            <div class="drive-bar"><span style="width:${used}%"></span></div>
          </div>`;
        }).join('');
        $('#dr-scan', el).disabled = sel.size === 0;
      };
      draw();
      $('#drive-list', el).addEventListener('click', e => {
        const row = e.target.closest('.drive-row'); if (!row) return;
        const p = row.dataset.drive;
        if (sel.has(p)) sel.delete(p); else sel.add(p);
        draw();
      });
      $('#dr-all', el).addEventListener('click', () => { drives.forEach(d => sel.add(d.path)); draw(); });
      $('#dr-none', el).addEventListener('click', () => { sel.clear(); draw(); });
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      $('#dr-scan', el).addEventListener('click', async () => {
        const chosen = drives.map(d => d.path).filter(p => sel.has(p));
        if (!chosen.length) return;
        close();
        S.settings.drives = chosen;
        call('save_settings', { drives: chosen }).catch(() => {});
        await startScan(chosen);
      });
      $('.modal-close', el).addEventListener('click', close);
    }
  });
}

/* ============================== library menu / save/open ============================== */
function toggleLibraryMenu(force) {
  const m = $('#library-menu');
  const show = force != null ? force : m.classList.contains('hidden');
  m.classList.toggle('hidden', !show);
}
function toggleToolsMenu(force) {
  const m = $('#tools-menu');
  if (!m) return;
  const show = force != null ? force : m.classList.contains('hidden');
  m.classList.toggle('hidden', !show);
}
async function refreshToolBadges() {
  const set = (k, v) => {
    const el = document.querySelector(`[data-badge="${k}"]`);
    if (!el) return;
    el.textContent = v || '';
    el.classList.toggle('hidden', !v);
  };
  const org = organizePathsFor(null);
  set('organize', org.paths.length ? String(org.paths.length) : '');
  set('batch', S.picked.size > 1 ? String(S.picked.size) : '');
  try {
    const ts = await call('tool_status');
    set('org-logs', ts.organize_logs ? String(ts.organize_logs) : '');
    set('ren-logs', ts.rename_logs ? String(ts.rename_logs) : '');
  } catch (e) { /* ignore */ }
}
async function saveLibrary() {
  const r = await withBusy('Saving library snapshot…', '', () => call('save_library'));
  if (!r || r.cancelled) return;
  if (r.ok) toast(r.msg || 'Library saved', 'ok'); else if (r.error) toast(r.error, 'err');
}
async function openLibrary() {
  const r = await withBusy('Opening library snapshot…', '', () => call('open_library'));
  if (!r || r.cancelled) return;
  if (!r.ok) { if (r.error) toast(r.error, 'err'); return; }
  await reloadItems();
  S.selected = null;
  S.picked.clear(); S.pickOrder = [];
  S.filter = { console: 'all', type: 'all', fmt: 'all', drive: 'all' };
  S.farsi = false; S.onlyFav = false; S.query = ''; $('#search').value = ''; updateSearchClear();
  refreshAll({ scrollTop: true });
  setStatus(r.msg || 'Library opened', 'ok');
  toast(r.msg || 'Library opened', 'ok');
}
async function rescanFresh() {
  if (!S.lastRoots.length) { toast('Scan drives or a folder first — then Rescan re-reads the same source.', 'info'); return; }
  await startScan(S.lastRoots, { fresh: true });
}
async function revertAction(kind, path) {
  const r = await withBusy(kind === 'organize' ? 'Reverting organize…' : 'Reverting renames…', '', () => call('revert_pick', kind, path || null));
  if (!r || r.cancelled) return null;
  if (!r.ok && r.error) { toast(r.error, 'err'); return r; }
  await afterPathChanges(r.moves || []);
  const msg = r.msg || 'Reverted';
  toast(msg + (r.skipped ? ` · ${r.skipped} skipped` : ''), r.ok ? 'ok' : 'warn', 5200);
  setStatus(msg, r.ok ? 'ok' : 'idle');
  return r;
}
async function undoRename() {
  const r = await call('undo_rename');
  if (!r.ok) { toast(r.error || 'Nothing to undo', 'warn'); return; }
  await afterPathChanges(r.moves || []);
  toast(r.msg || 'Undone', 'ok');
  setStatus(r.msg || 'Undone', 'ok');
}

/* ============================== export ============================== */
async function exportPdfUI() {
  const { items, tag } = exportItems();
  if (!items.length) { toast('Nothing to export — scan a library first.', 'warn'); return; }
  const total = items.reduce((a, i) => a + (i.size || 0), 0);
  const state = { theme: S.settings.pdf_theme === 'light' ? 'light' : 'dark', layout: ['list', 'grid', 'covers'].includes(S.settings.pdf_layout) ? S.settings.pdf_layout : 'list' };
  const body = `
    <div class="note-box">Exporting <b>${items.length}</b> title${items.length === 1 ? '' : 's'} (${esc(tag)}) · ${fmtSize(total)} — in the current pick order.</div>
    <div class="field-label">Theme</div>
    <div class="choice-grid" id="pdf-theme">
      <label class="choice-card${state.theme === 'dark' ? ' on' : ''}" data-val="dark">
        <input type="radio" name="pdf-theme" value="dark">
        <div class="pdf-prev dark"><div class="pp-h"></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div></div>
        <div class="cc-title"><span class="cc-radio"></span> Dark</div>
        <div class="cc-desc">Deep slate pages with bright covers — best on screen.</div>
      </label>
      <label class="choice-card${state.theme === 'light' ? ' on' : ''}" data-val="light">
        <input type="radio" name="pdf-theme" value="light">
        <div class="pdf-prev light"><div class="pp-h"></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div></div>
        <div class="cc-title"><span class="cc-radio"></span> Light</div>
        <div class="cc-desc">Clean white pages — best for printing.</div>
      </label>
    </div>
    <div class="field-label">Layout</div>
    <div class="choice-grid three" id="pdf-layout">
      <label class="choice-card${state.layout === 'list' ? ' on' : ''}" data-val="list">
        <input type="radio" name="pdf-layout" value="list">
        <div class="pdf-prev dark"><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div><div class="pp-row"><span class="pp-sq"></span><span class="pp-line"></span></div></div>
        <div class="cc-title"><span class="cc-radio"></span> List</div>
        <div class="cc-desc">Cover + row per title</div>
      </label>
      <label class="choice-card${state.layout === 'grid' ? ' on' : ''}" data-val="grid">
        <input type="radio" name="pdf-layout" value="grid">
        <div class="pdf-prev dark"><div class="pp-grid"><span class="pp-card"></span><span class="pp-card"></span><span class="pp-card"></span></div></div>
        <div class="cc-title"><span class="cc-radio"></span> Grid</div>
        <div class="cc-desc">Cover cards, 3 per row</div>
      </label>
      <label class="choice-card${state.layout === 'covers' ? ' on' : ''}" data-val="covers">
        <input type="radio" name="pdf-layout" value="covers">
        <div class="pdf-prev dark"><div class="pp-wall"><span></span><span></span><span></span><span></span><span></span><span></span><span></span><span></span></div></div>
        <div class="cc-title"><span class="cc-radio"></span> Covers wall</div>
        <div class="cc-desc">Poster of covers only</div>
      </label>
    </div>`;
  const foot = `<span class="left-note" id="pdf-note">${items.length} title${items.length === 1 ? '' : 's'} · ${fmtSize(total)}</span>
    <button class="btn ghost" data-close>Cancel</button>
    <button class="btn primary" id="pdf-go">${ICON.pdf} Export PDF…</button>`;
  openModal({
    title: 'Export PDF', sub: 'Customer-ready list with covers, Title ID, version, format and size.', width: 560, body, foot,
    onMount(el, close) {
      const wire = (wrapId, key) => {
        $('#' + wrapId, el).addEventListener('click', e => {
          const c = e.target.closest('.choice-card'); if (!c) return;
          state[key] = c.dataset.val;
          $('#' + wrapId, el).querySelectorAll('.choice-card').forEach(x => x.classList.toggle('on', x === c));
        });
      };
      wire('pdf-theme', 'theme'); wire('pdf-layout', 'layout');
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      $('#pdf-go', el).addEventListener('click', async () => {
        close();
        const paths = items.map(i => i.path);
        const r = await withBusy('Writing PDF…', `${items.length} titles · ${state.theme} / ${state.layout}`, () => call('export_pdf', paths, state.theme, state.layout));
        if (!r || r.cancelled) return;
        if (r.ok) {
          S.settings.pdf_theme = state.theme; S.settings.pdf_layout = state.layout;
          call('save_settings', { pdf_theme: state.theme, pdf_layout: state.layout }).catch(() => {});
          toast(r.msg || 'PDF saved', 'ok', 5000);
        } else toast(r.error || 'PDF failed', 'err', 5000);
      });
    }
  });
}
async function exportTxtUI() {
  const { items, tag } = exportItems();
  if (!items.length) { toast('Nothing to export — scan a library first.', 'warn'); return; }
  const r = await withBusy('Writing TXT…', '', () => call('export_txt', items.map(i => i.path)));
  if (!r || r.cancelled) return;
  if (r.ok) toast(r.msg || 'TXT saved', 'ok'); else toast(r.error || 'TXT failed', 'err');
}
async function copyTextUI() {
  const { items, tag } = exportItems();
  if (!items.length) { toast('Nothing to copy — scan a library first.', 'warn'); return; }
  const r = await call('copy_text', items.map(i => i.path));
  if (!r || !r.ok) { toast((r && r.error) || 'Copy failed', 'err'); return; }
  const ok = await copyAny(r.text);
  const label = `${items.length} title${items.length === 1 ? '' : 's'}`;
  if (ok) toast(`Copied ${label} (${tag}) — paste anywhere with Ctrl+V`, 'ok');
  else toast('Clipboard is not available.', 'err');
}

/* ============================== search / filters / view / sort ============================== */
function updateSearchClear() { $('#search-clear').classList.toggle('hidden', !$('#search').value); }
function clearFilters() {
  S.filter = { console: 'all', type: 'all', fmt: 'all', drive: 'all' };
  S.farsi = false; S.onlyFav = false; S.query = ''; $('#search').value = ''; updateSearchClear();
  refreshAll({ scrollTop: true });
}
function applyViewUI() {
  $$('#view-seg .seg-btn').forEach(b => b.classList.toggle('active', b.dataset.view === S.view));
}
function setView(v) {
  if (v !== 'covers' && v !== 'list') return;
  if (S.view === v) return;
  S.view = v; applyViewUI();
  call('save_settings', { view: v }).catch(() => {});
  refreshAll();
}

/* ============================== rename / batch / fix / organize ============================== */
async function afterPathChanges(moves) {
  const map = new Map((moves || []).map(([o, n]) => [String(o).toLowerCase(), n]));
  const remap = p => {
    if (!p) return p;
    if (map.has(p.toLowerCase())) return map.get(p.toLowerCase());
    return p;
  };
  S.picked = new Set([...S.picked].map(remap));
  S.pickOrder = S.pickOrder.map(remap);
  if (S.selected) S.selected = remap(S.selected);
  await reloadItems();
  if (S.selected && !S.byPath.has(S.selected)) S.selected = null;
  // picks for paths that no longer exist get dropped
  S.picked = new Set([...S.picked].filter(p => S.byPath.has(p)));
  S.pickOrder = S.pickOrder.filter(p => S.picked.has(p));
  if (S.fav.size) {
    const oldFav = [...S.fav];
    const nf = new Set(oldFav.map(remap));
    if ([...nf].some((p, i) => p !== oldFav[i])) {
      S.fav = nf;
      call('save_settings', { favorites: [...S.fav] }).catch(() => {});
    }
  }
  refreshAll();
}

function namePartsUI(prefix, initial) {
  const defs = [['title', 'Title'], ['tid', 'Title ID'], ['ver', 'Version'], ['region', 'Region']];
  return `<div class="chips-row" id="${prefix}-parts">${defs.map(([k, lbl]) =>
    `<button type="button" class="toggle-chip${initial[k] ? ' on' : ''}" data-part="${k}"><span class="tick">${ICON.check}</span>${lbl}</button>`).join('')}</div>`;
}
async function openRenameModal(path) {
  const it = S.byPath.get(path);
  if (!it) return;
  if (it.sig === 'official') {
    toast('Official packages are never renamed — the console requires their original names. Use “Fix official names” instead.', 'warn', 5200);
    return;
  }
  const parts = { title: true, tid: true, ver: true, region: true };
  const sug = await call('suggest_name', path, null, parts);
  let autoName = sug.base || '';
  const body = `
    <div class="field-label">Current name</div>
    <div class="note-box" style="font-family:var(--mono);font-size:11.5px;word-break:break-all">${esc(it.filename)}</div>
    ${it.parts_count > 1 ? `<div class="note-box warn" style="margin-top:8px">Split package — all <b>${it.parts_count}</b> parts will be renamed together and keep their <b>_0 … _${it.parts_count - 1}</b> suffixes.</div>` : ''}
    <div class="field-label">New name</div>
    <input class="input mono" id="rn-input" value="${esc(autoName)}" spellcheck="false">
    <div class="field-label">Build from</div>
    ${namePartsUI('rn', parts)}
    <div class="hint">Ticked parts build the name from the package metadata; edit the name directly anytime.</div>
    <div class="err-line" id="rn-err"></div>`;
  const foot = `<button class="btn ghost" data-close>Cancel</button>
    <button class="btn primary" id="rn-go">${ICON.edit} Rename</button>`;
  openModal({
    title: 'Rename', sub: 'Clean, readable file name — the extension stays.', width: 520, body, foot,
    onMount(el, close) {
      const inp = $('#rn-input', el), err = $('#rn-err', el);
      let userEdited = false;
      inp.addEventListener('input', () => { userEdited = true; });
      el.querySelectorAll('#rn-parts .toggle-chip').forEach(c => {
        c.addEventListener('click', async () => {
          c.classList.toggle('on');
          const p = {};
          el.querySelectorAll('#rn-parts .toggle-chip').forEach(x => { p[x.dataset.part] = x.classList.contains('on'); });
          const r = await call('suggest_name', path, null, p);
          if (r && r.ok) { autoName = r.base; if (!userEdited) inp.value = autoName; }
        });
      });
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      const go = async () => {
        const val = inp.value.trim();
        if (!val) { err.textContent = 'Name is empty.'; return; }
        err.textContent = '';
        const r = await call('rename_item', path, val);
        if (!r || !r.ok) { err.textContent = (r && r.error) || 'Rename failed'; return; }
        close();
        await afterPathChanges(r.moves || []);
        toast(r.msg || 'Renamed', 'ok');
        setStatus(r.msg || 'Renamed', 'ok');
      };
      $('#rn-go', el).addEventListener('click', go);
      inp.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
    }
  });
}

function toolCandidates() {
  const pick = orderedPicked();
  if (pick.length) return { items: pick, tag: 'picked' };
  const sel = selectedItem();
  if (sel) return { items: [sel], tag: 'selected' };
  return { items: S.filtered.slice(), tag: 'shown' };
}

async function openBatchModal() {
  const cands = toolCandidates();
  if (!cands.items.length) { toast('Nothing to rename — scan or open a library first.', 'warn'); return; }
  const paths = cands.items.map(i => i.path);
  let pattern = S.settings.name_pattern || '{title} - {tid} - {vver} - {region}';
  const parts = { title: true, tid: true, ver: true, region: true };
  const excluded = new Set();
  let preview = { rows: [], stats: {}, total: 0 };
  const body = `
    <div class="note-box">Renaming <b>${paths.length}</b> item${paths.length === 1 ? '' : 's'} (${esc(cands.tag)}). Official packages are always skipped; split packages stay together.</div>
    <div class="field-label">Pattern</div>
    <input class="input mono" id="bt-pattern" value="${esc(pattern)}" spellcheck="false">
    <div class="hint">Tokens: <b>{title}</b> · <b>{tid}</b> · <b>{ver}</b> (1.02) · <b>{vver}</b> (v1.02) · <b>{region}</b>. Empty tokens and their separators are dropped automatically.</div>
    <div class="field-label">Include</div>
    ${namePartsUI('bt', parts)}
    <div class="field-label">Preview <span style="text-transform:none;letter-spacing:0;color:var(--dim);font-weight:600">— click a row to exclude / include</span></div>
    <div class="btable">
      <div class="btable-head"><div></div><div>Current name</div><div>New name</div></div>
      <div class="btable-scroll" id="bt-rows"></div>
    </div>
    <div class="bstat" id="bt-stats"></div>`;
  const foot = `<span class="left-note" id="bt-note"></span>
    <button class="btn ghost" data-close>Close</button>
    <button class="btn primary" id="bt-go" disabled>${ICON.edit} Rename selected</button>`;
  openModal({
    title: 'Batch rename', sub: 'Preview every change before anything touches the disk.', width: 820, body, foot,
    onMount(el, close) {
      const rowsEl = $('#bt-rows', el), statsEl = $('#bt-stats', el), goBtn = $('#bt-go', el), noteEl = $('#bt-note', el);
      const draw = () => {
        rowsEl.innerHTML = preview.rows.map((r, i) => {
          const off = !r.ok ? false : excluded.has(r.path);
          return `<div class="btable-row${off ? ' off' : ''}${r.ok ? '' : ' bad'}" data-i="${i}">
            <div>${r.ok ? `<span class="pick-box${off ? '' : ' on'}">${ICON.check}</span>` : ''}</div>
            <div class="b-old" title="${esc(r.old)}">${esc(r.old)}</div>
            <div class="b-new" title="${esc(r.note || r.new)}">${esc(r.ok ? r.new : (r.note || '—'))}</div>
          </div>`;
        }).join('') || '<div style="padding:14px;color:var(--muted);text-align:center">No candidates</div>';
        const st = preview.stats || {};
        const bits = [];
        if (st.ok) bits.push(`<span><b>${st.ok}</b> ready</span>`);
        if (st.same) bits.push(`<span><b>${st.same}</b> already match</span>`);
        if (st.exists) bits.push(`<span><b>${st.exists}</b> target exists</span>`);
        if (st.official) bits.push(`<span><b>${st.official}</b> official skipped</span>`);
        if (st.missing) bits.push(`<span><b>${st.missing}</b> missing</span>`);
        if (st.empty) bits.push(`<span><b>${st.empty}</b> empty name</span>`);
        statsEl.innerHTML = bits.join('');
        const active = preview.rows.filter(r => r.ok && !excluded.has(r.path)).length;
        goBtn.disabled = active === 0;
        goBtn.textContent = '';
        goBtn.innerHTML = `${ICON.edit} Rename ${active || ''} selected`;
      };
      const runPreview = async () => {
        const r = await call('batch_preview', paths, pattern, parts);
        preview = r || { rows: [], stats: {}, total: 0 };
        // prune excluded paths that are no longer valid
        for (const p of [...excluded]) {
          const row = preview.rows.find(x => x.path === p);
          if (!row || !row.ok) excluded.delete(p);
        }
        draw();
      };
      const deb = debounce(runPreview, 260);
      const pat = $('#bt-pattern', el);
      pat.addEventListener('input', () => { pattern = pat.value; deb(); });
      el.querySelectorAll('#bt-parts .toggle-chip').forEach(c => c.addEventListener('click', () => {
        c.classList.toggle('on');
        const p = {}; el.querySelectorAll('#bt-parts .toggle-chip').forEach(x => { p[x.dataset.part] = x.classList.contains('on'); });
        Object.assign(parts, p); runPreview();
      }));
      rowsEl.addEventListener('click', e => {
        const row = e.target.closest('.btable-row'); if (!row) return;
        const r = preview.rows[Number(row.dataset.i)]; if (!r || !r.ok) return;
        if (excluded.has(r.path)) excluded.delete(r.path); else excluded.add(r.path);
        draw();
      });
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      goBtn.addEventListener('click', async () => {
        const chosen = preview.rows.filter(r => r.ok && !excluded.has(r.path)).map(r => r.path);
        if (!chosen.length) return;
        S.settings.name_pattern = pattern;
        call('save_settings', { name_pattern: pattern }).catch(() => {});
        const r = await withBusy('Renaming…', `${chosen.length} item(s)`, () => call('batch_apply', chosen, pattern, parts));
        close();
        if (!r || !r.renamed) { toast((r && r.msg) || 'Nothing renamed', 'warn'); return; }
        await afterPathChanges(r.moves || []);
        toast(r.msg || `Batch renamed ${r.renamed}`, 'ok', 5200);
        setStatus(r.msg || 'Batch rename done', 'ok');
      });
      runPreview();
    }
  });
}

async function openFixOfficialModal() {
  const cands = toolCandidates();
  if (!cands.items.length) { toast('Nothing to check — scan a library first.', 'warn'); return; }
  const paths = cands.items.map(i => i.path);
  const r = await call('official_preview', paths);
  const pairs = (r && r.pairs) || [];
  const notes = (r && r.notes) || [];
  if (!pairs.length) {
    toast('Official names OK' + (notes.length ? ` — ${notes.length} unfixable note(s)` : ''), 'ok');
    setStatus('Official names OK' + (notes.length ? ` (${notes.length} unfixable)` : ''), 'ok');
    return;
  }
  const shown = pairs.slice(0, 40);
  const body = `
    <div class="note-box warn">Found <b>${pairs.length}</b> renamed part${pairs.length === 1 ? '' : 's'} in official split set${pairs.length === 1 ? '' : 's'}. Restore the original names? Any part can be repaired (not only <b>_0</b>) — every repair is proven from the folder and, where a header exists, the file's own retail signature. Renames are logged and reversible.</div>
    <div class="kv-preview" style="margin-top:12px">
      ${shown.map(([a, b]) => `<div class="kv-row"><div class="kv-old" title="${esc(a)}">${esc(baseName(a))}</div><div class="kv-arrow">→</div><div class="kv-new" title="${esc(b)}">${esc(baseName(b))}</div></div>`).join('')}
    </div>
    ${pairs.length > shown.length ? `<div class="hint">…and ${pairs.length - shown.length} more</div>` : ''}
    ${notes.length ? `<div class="hint">${notes.length} other item(s) cannot be proven safe and will be left untouched.</div>` : ''}`;
  const foot = `<button class="btn ghost" data-close>Cancel</button>
    <button class="btn primary" id="fx-go">${ICON.shield} Restore ${pairs.length} name${pairs.length === 1 ? '' : 's'}</button>`;
  openModal({
    title: 'Fix official names', width: 640, body, foot,
    onMount(el, close) {
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      $('#fx-go', el).addEventListener('click', async () => {
        close();
        const res = await withBusy('Restoring official names…', '', () => call('official_apply', pairs));
        if (!res || !res.fixed) { toast((res && res.msg) || 'Nothing fixed', 'warn'); return; }
        await afterPathChanges(res.moves || []);
        toast(res.msg || `Fixed ${res.fixed}`, 'ok', 5000);
        setStatus(res.msg || 'Official names fixed', 'ok');
      });
    }
  });
}

function organizePathsFor(path) {
  if (path && S.picked.has(path) && S.picked.size > 1) return { paths: orderedPicked().map(i => i.path), picked: true };
  if (path) return { paths: [path], picked: false };
  const pick = orderedPicked();
  if (pick.length) return { paths: pick.map(i => i.path), picked: true };
  const sel = selectedItem();
  if (sel) return { paths: [sel.path], picked: false };
  return { paths: [], picked: false };
}

const ORG_PRESETS = [
  { id: 'per_game', title: 'Per Game', tag: 'Recommended',
    desc: 'One folder per game. Official PKG and FPKG stay separate inside, each with Updates/ and DLC/.',
    tree: 'PS4/Ghost of Tsushima - CUSA13323/\n  Official PKG/   base files\n    Updates/\n    DLC/\n  FPKG/          base files\n    Updates/\n    DLC/' },
  { id: 'by_kind', title: 'By Kind',
    desc: 'Official PKG, FPKG and every image format first, then one folder per game.',
    tree: 'PS4/\n  Official PKG/<Game>/\n    Updates/  DLC/\n  FPKG/<Game>/\n    Updates/  DLC/\n  ISO/  exFAT/  FFPFSC/  FFPKG/  App Folder/' },
  { id: 'by_type', title: 'By Type',
    desc: 'Games, Updates and DLC first, separated by kind. DLC stays grouped under its game folder.',
    tree: 'PS4/\n  Games/Official PKG/   flat\n  Games/FPKG/           flat\n  Updates/Official PKG/   Updates/FPKG/\n  DLC/Official PKG/<Game>/\n  DLC/FPKG/<Game>/' },
  { id: 'shelf', title: 'A-Z Shelf',
    desc: 'Letter folders between console and game. Handy for very large libraries.',
    tree: 'PS4/G/Ghost of Tsushima - CUSA13323/\n  Official PKG/   base files\n    Updates/  DLC/\n  FPKG/          base files\n    Updates/  DLC/' },
  { id: 'flat', title: 'Flat by Console',
    desc: 'Only Console and Kind folders; every file sits flat in its bucket. Official is still separate from FPKG.',
    tree: 'PS4/\n  Official PKG/   all files flat\n  FPKG/           all files flat\n  ISO/  exFAT/  FFPSC/  FFPKG/  App Folder/' },
  { id: 'custom', title: 'Custom Pattern',
    desc: 'Write your own folder pattern with tokens; {kind} is required so Official PKG can never mix with FPKG.',
    tree: 'Any pattern containing {kind}:\n{console}/{game}/{kind}\n{console}/{kind}/{game}\n{console}/{type}/{kind}\n{console}/{letter}/{game}/{type}/{kind}' },
];
const ORG_TOKENS = [
  ['console', 'PS5 / PS4 / PS3'],
  ['kind', 'Official PKG / FPKG / ISO / exFAT / FFPFSC / FFPKG / App Folder — required'],
  ['format', 'PKG / ISO / exFAT / FFPFSC / FFPKG / App Folder'],
  ['type', 'Games / Updates / DLC'],
  ['game', 'Game folder: Title - TID'],
  ['letter', 'A-Z or #'],
  ['region', 'US / EU / JP / AS / Other'],
  ['title', 'Game title'],
  ['tid', 'Title ID'],
];
const ORG_EXAMPLES = [
  '{console}/{game}/{kind}',
  '{console}/{kind}/{game}',
  '{console}/{type}/{kind}',
  '{console}/{letter}/{game}/{type}/{kind}',
  '{console}/{region}/{kind}/{game}',
];

function normalizeOrgPreset(v) {
  const s = String(v || '').toLowerCase().trim().replace(/[-\s]+/g, '_');
  if (ORG_PRESETS.some(p => p.id === s)) return s;
  // legacy personal modes (split / per_game) migrate to the new default
  return 'per_game';
}

async function openOrganizeModal(target) {
  const t = target || organizePathsFor(null);
  if (!t || !t.paths || !t.paths.length) {
    toast('Pick or select the titles you want to organize first — or right-click a game → Organize.', 'warn', 5200);
    return;
  }
  const paths = t.paths.slice();
  const state = {
    mode: normalizeOrgPreset(S.settings.organize_preset || S.settings.organize_mode),
    pattern: String(S.settings.organize_pattern || '{console}/{game}/{kind}'),
    folder: String(S.settings.organize_folder || 'Game Library'),
    plan: null,
    showFiles: false,
  };
  const cards = ORG_PRESETS.map(p => `
    <label class="choice-card org-preset${state.mode === p.id ? ' on' : ''}" data-val="${p.id}">
      <input type="radio" name="org-preset" value="${p.id}"${state.mode === p.id ? ' checked' : ''}>
      <div class="cc-title"><span class="cc-radio"></span>${esc(p.title)}${p.tag ? `<span class="org-badge">${esc(p.tag)}</span>` : ''}</div>
      <div class="cc-desc">${esc(p.desc)}</div>
      <pre class="org-mini">${esc(p.tree)}</pre>
    </label>`).join('');
  const body = `
    <div class="note-box"><b>Dry run first.</b> Nothing on disk changes until you click Organize. ${t.picked ? 'Organizing the <b>picked</b> titles.' : 'Organizing the <b>selected</b> title.'} Every file is checked before and after the move.</div>
    <div class="field-label">Layout preset</div>
    <div class="choice-grid org-presets" id="org-mode">${cards}</div>
    <div class="org-opts">
      <div>
        <div class="field-label" style="margin-top:0">Library folder</div>
        <input id="org-folder" class="input" style="width:240px" value="${esc(state.folder)}" placeholder="Game Library" spellcheck="false" autocomplete="off">
        <span class="hint org-folder-hint">created in each source drive root</span>
      </div>
      <div class="org-kind-note">${ICON.shield}<span><b>Official PKG</b> and <b>FPKG</b> are always kept in separate folders, in every preset and custom pattern.</span></div>
    </div>
    <div id="org-custom" class="${state.mode === 'custom' ? '' : 'hidden'}">
      <div class="field-label">Custom folder pattern</div>
      <input id="org-pattern" class="input mono" value="${esc(state.pattern)}" placeholder="{console}/{game}/{kind}" spellcheck="false" autocomplete="off">
      <div class="org-tokens">${ORG_TOKENS.map(([tok, tip]) => `<button type="button" class="org-tok" data-tok="{${tok}}" title="${esc(tip)}">{${tok}}</button>`).join('')}</div>
      <div class="org-examples"><span class="hint">Examples:</span>${ORG_EXAMPLES.map(p => `<button type="button" class="org-ex" data-pat="${esc(p)}">${esc(p)}</button>`).join('')}</div>
      <div class="hint" style="margin-top:6px"><b>{kind}</b> is required (Official PKG / FPKG / image formats). Without <b>{type}</b>, base files land in the leaf folder, updates go to <b>Updates/</b> and DLC to <b>DLC/</b> — grouped under the game folder when <b>{game}</b> is absent. With <b>{type}</b>, <b>Games/Updates/DLC</b> folders appear at that position.</div>
    </div>
    <div id="org-plan"><div class="hint" style="margin-top:12px">Building the plan…</div></div>`;
  const foot = `<span class="left-note" id="org-note">Dry run — nothing moved yet</span>
    <button class="btn ghost" data-close>Cancel</button>
    <button class="btn primary" id="org-go" disabled>${ICON.organize} Organize…</button>`;
  openModal({
    title: 'Organize into folders', sub: 'Choose a layout · preview every file move · safe executor · write-ahead log · rollback', width: 840, body, foot,
    onMount(el, close) {
      const planEl = $('#org-plan', el), goBtn = $('#org-go', el), noteEl = $('#org-note', el);
      const customEl = $('#org-custom', el), folderEl = $('#org-folder', el), patEl = $('#org-pattern', el);
      // openModal focuses the first input (the folder field) — keep the preset cards in view
      setTimeout(() => { const mb = el.querySelector('.modal-body'); if (mb) mb.scrollTop = 0; }, 90);
      let busy = false, reqSeq = 0, debounce = null;
      const draw = () => {
        const p = state.plan;
        if (!p) { planEl.innerHTML = '<div class="hint" style="margin-top:12px">Building the plan…</div>'; return; }
        if (!p.ok) {
          planEl.innerHTML = `<div class="note-box warn" style="margin-top:10px">${esc(p.error || 'Plan failed')}</div>`;
          goBtn.disabled = true;
          goBtn.innerHTML = `${ICON.organize} Nothing to organize`;
          noteEl.textContent = 'Fix the highlighted problem to continue';
          return;
        }
        const sm = p.summary;
        const chips = [];
        if (sm.ready) chips.push(`<span class="os-chip ready">✓ ${sm.ready} ready</span>`);
        if (sm.same) chips.push(`<span class="os-chip same">${sm.same} already organized</span>`);
        if (sm.conflict) chips.push(`<span class="os-chip conflict">${sm.conflict} conflict${sm.conflict === 1 ? '' : 's'}</span>`);
        if (sm.missing) chips.push(`<span class="os-chip missing">${sm.missing} missing</span>`);
        if (sm.files) chips.push(`<span class="os-chip files">${sm.files} file${sm.files === 1 ? '' : 's'} · ${esc(sm.bytes_str)}</span>`);
        let tree = '';
        for (const r of p.roots) {
          tree += `<div class="org-root">Drive <b>${esc(r.root)}</b> → <code>${esc(r.base)}\\</code></div>`;
          for (const g of r.groups) {
            const rel = g.rel || '';
            tree += `<div class="org-group"><div class="org-ghead">${ICON.folder}<span>${esc(rel)}${rel ? '\\' : ''}</span><span class="gcount">${g.count} title${g.count === 1 ? '' : 's'}${g.files ? ` · ${g.files} file${g.files === 1 ? '' : 's'} to move` : ''}</span></div><div class="org-items">`;
            for (const x of g.items) {
              const fm = fmtMeta(x);
              const st = x.status;
              const tags = [`<span class="oi-tag pt ${esc(x.ptype || '')}">${esc(TYPE_NAME[x.ptype] || '?')}</span>`];
              const kind = x.kind || '';
              if (kind) tags.push(`<span class="oi-tag kind${kind === 'Official PKG' ? ' official' : kind === 'FPKG' ? ' fpkg' : ''}">${esc(kind)}</span>`);
              if (x.files > 1) tags.push(`<span class="oi-tag split">${x.files} PARTS</span>`);
              if (st === 'same') tags.push('<span class="oi-tag same">already organized</span>');
              else if (st === 'conflict') tags.push(`<span class="oi-tag conflict" title="${esc(x.reason || '')}">conflict</span>`);
              else if (st === 'missing') tags.push(`<span class="oi-tag missing" title="${esc(x.reason || '')}">missing</span>`);
              else tags.push(`<span class="oi-tag moves">move${(x.moves || []).length > 1 ? ' ' + x.moves.length + ' files' : ''}</span>`);
              const filesHtml = (state.showFiles && x.moves && x.moves.length)
                ? `<div class="org-files">${x.moves.map(m => `<div class="org-file"><span title="${esc(m[0])}">${esc(baseName(m[0]))}</span><span class="arrow">→</span><span title="${esc(m[1])}">${esc(rel ? rel + '\\' : '')}${esc(baseName(m[1]))}</span></div>`).join('')}</div>`
                : '';
              tree += `<div class="org-item-wrap"><div class="org-item">${fm.icon ? `<img class="fmt-ic sm" src="${fm.icon}" alt="">` : ''}<span class="oi-title" title="${esc(x.title)}">${esc(x.title)}${x.title_id && x.title_id !== '-' ? ` <span style="color:var(--dim)">· ${esc(x.title_id)}</span>` : ''}</span><span class="oi-size">${esc(x.size_str || '')}</span>${tags.join('')}</div>${filesHtml}</div>`;
            }
            tree += '</div></div>';
          }
        }
        const bad = p.items.filter(x => x.status === 'conflict' || x.status === 'missing');
        const issues = bad.length
          ? `<div class="org-issues">${bad.map(x => `<div class="org-issue">${ICON.warn}<div><b>${esc(x.title || baseName(x.path))}</b> — ${esc(x.reason || x.status)}</div></div>`).join('')}</div>`
          : '';
        planEl.innerHTML = `
          <div class="org-summary">${chips.join('')}<button class="btn ghost small" id="org-toggle-files" style="margin-left:auto">${state.showFiles ? 'Hide file list' : 'Show every file move'}</button></div>
          ${sm.total ? `<div class="org-tree">${tree}</div>` : ''}
          ${issues}
          <div class="org-safety">
            <div>${ICON.ok}<span><b>Dry run</b> — the plan above was computed without touching the disk.</span></div>
            <div>${ICON.ok}<span><b>Same-drive rename</b> — instant and space-free; existing files are never overwritten.</span></div>
            <div>${ICON.ok}<span><b>Write-ahead log</b> — the revert log is saved before the first move, so even a crash can be undone.</span></div>
            <div>${ICON.ok}<span><b>Atomic per title</b> — split parts move together; if any file fails verification, that title is rolled back.</span></div>
          </div>`;
        const tg = $('#org-toggle-files', el);
        if (tg) tg.addEventListener('click', () => { state.showFiles = !state.showFiles; draw(); });
        goBtn.disabled = busy || sm.ready === 0;
        goBtn.innerHTML = sm.ready ? `${ICON.organize} Organize ${sm.ready} title${sm.ready === 1 ? '' : 's'}` : `${ICON.organize} Nothing to organize`;
        noteEl.textContent = sm.ready
          ? `${sm.files} file${sm.files === 1 ? '' : 's'} · ${sm.bytes_str} will be moved`
          : (sm.same && !sm.conflict && !sm.missing ? 'Already organized — nothing to do' : 'Nothing ready to move');
      };
      const reload = async () => {
        const seq = ++reqSeq;
        planEl.innerHTML = '<div class="hint" style="margin-top:12px">Building the plan…</div>';
        goBtn.disabled = true;
        let p;
        try {
          p = await call('organize_preview', paths, state.mode, { pattern: state.pattern, folder_name: state.folder });
        } catch (err) { p = { ok: false, error: String((err && err.message) || err) }; }
        if (seq !== reqSeq) return;
        state.plan = p; draw();
      };
      const scheduleReload = (ms = 320) => {
        clearTimeout(debounce);
        reqSeq++;                 // ignore any in-flight preview
        goBtn.disabled = true;    // never organize with a stale preview
        debounce = setTimeout(reload, ms);
      };
      const syncPresetUI = () => {
        $$('#org-mode .choice-card', el).forEach(x => {
          const on = x.dataset.val === state.mode;
          x.classList.toggle('on', on);
          const r = x.querySelector('input'); if (r) r.checked = on;
        });
        customEl.classList.toggle('hidden', state.mode !== 'custom');
      };
      const pickPreset = val => {
        if (busy || !val || val === state.mode) return;
        state.mode = val;
        syncPresetUI();
        reload();
      };
      $('#org-mode', el).addEventListener('click', e => {
        const c = e.target.closest('.choice-card'); if (c) pickPreset(c.dataset.val);
      });
      $('#org-mode', el).addEventListener('change', e => {
        if (e.target && e.target.name === 'org-preset') pickPreset(e.target.value);
      });
      folderEl.addEventListener('input', () => { state.folder = folderEl.value; scheduleReload(); });
      patEl.addEventListener('input', () => { state.pattern = patEl.value; scheduleReload(); });
      customEl.addEventListener('click', e => {
        const tb = e.target.closest('[data-tok]');
        if (tb) {
          const ins = tb.dataset.tok;
          const a = patEl.selectionStart ?? patEl.value.length, b = patEl.selectionEnd ?? a;
          patEl.value = patEl.value.slice(0, a) + ins + patEl.value.slice(b);
          const pos = a + ins.length;
          patEl.focus(); try { patEl.setSelectionRange(pos, pos); } catch (err) {}
          state.pattern = patEl.value; scheduleReload(80);
          return;
        }
        const ex = e.target.closest('[data-pat]');
        if (ex) {
          patEl.value = ex.dataset.pat;
          state.pattern = patEl.value;
          patEl.focus();
          reload();
        }
      });
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      goBtn.addEventListener('click', async () => {
        if (busy || !state.plan || !state.plan.summary || !state.plan.summary.ready) return;
        busy = true; goBtn.disabled = true;
        S.settings.organize_preset = state.mode;
        S.settings.organize_pattern = state.pattern;
        S.settings.organize_folder = state.folder;
        call('save_settings', { organize_preset: state.mode, organize_pattern: state.pattern, organize_folder: state.folder }).catch(() => {});
        const folderLabel = state.plan.folder_name || state.folder || 'Game Library';
        close();
        const r = await withBusy('Organizing…', `${paths.length} title(s) → ${folderLabel}/`, () => call('organize_apply', paths, state.mode, { pattern: state.pattern, folder_name: state.folder }));
        busy = false;
        if (!r) return;
        if (!r.ok && r.error) { toast(r.error, 'err'); return; }
        if (r.moves && r.moves.length) await afterPathChanges(r.moves);
        else refreshAll();
        toast(r.msg || (r.ok ? 'Organized' : 'Nothing moved'), r.ok ? 'ok' : 'warn', 5600);
        setStatus(r.msg || '', r.ok ? 'ok' : 'idle');
        if ((r.failed && r.failed.length) || (r.skipped && r.skipped.length) || !r.ok) showOrganizeResult(r);
      });
      reload();
    }
  });
}

function showOrganizeResult(r) {
  const skipped = (r.skipped || []).slice(0, 40);
  const failed = (r.failed || []).slice(0, 20);
  const body = `
    <div class="note-box${failed.length ? ' warn' : ''}">${esc(r.msg || 'Organize finished')}</div>
    <div class="org-summary">
      <span class="os-chip ready">${r.moved_items || 0} organized</span>
      <span class="os-chip files">${r.moved_files || 0} files moved</span>
      ${(r.skipped_count || skipped.length) ? `<span class="os-chip same">${r.skipped_count || skipped.length} skipped</span>` : ''}
      ${failed.length ? `<span class="os-chip conflict">${r.failed_count || failed.length} failed · rolled back</span>` : ''}
    </div>
    ${(failed.length || skipped.length) ? `<div class="org-issues" style="max-height:240px;margin-top:10px">${failed.map(f => `<div class="org-issue">${ICON.warn}<div><b>${esc(f.title || baseName(f.path) || 'Title')}</b> — ${esc(f.reason || 'failed')}</div></div>`).join('')}${skipped.map(s => `<div class="org-issue" style="background:rgba(255,255,255,.04);border-color:var(--line);color:#cdd6e8">${ICON.info}<div><b>${esc(s.title || baseName(s.path) || 'Title')}</b> — ${esc(s.reason || s.status || 'skipped')}</div></div>`).join('')}</div>` : ''}
    ${r.log ? `<div class="hint">Revert log saved: <code>${esc(baseName(r.log))}</code> — use <b>Tools ▾ → Revert last organize</b> (or “Un-organize now”) to undo.</div>` : ''}`;
  const foot = `<button class="btn ghost" data-close>Close</button>${r.ok && r.log ? `<button class="btn ghost accent-line" id="res-undo">${ICON.revert} Un-organize now</button>` : ''}`;
  openModal({
    title: failed.length ? 'Organize finished with issues' : 'Organize result', width: 580, body, foot,
    onMount(el, close) {
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      const ub = $('#res-undo', el);
      if (ub) ub.addEventListener('click', async () => { close(); await revertAction('organize', r.log); });
    }
  });
}

async function openRevertModal(kind) {
  const isOrg = kind === 'organize';
  const logs = await call('list_revert_logs', kind).catch(() => []);
  const rows = (logs || []).map(l => {
    const dt = fmtDate(l.mtime, true);
    const extra = [];
    if (l.skipped_note) extra.push(`${l.skipped_note} skipped`);
    if (l.failed_note) extra.push(`${l.failed_note} failed`);
    return `<div class="log-row">
      <div class="log-ico${isOrg ? '' : ' ren'}">${isOrg ? ICON.organize : ICON.edit}</div>
      <div class="log-main">
        <div class="log-name">${esc(l.name)}</div>
        <div class="log-meta">${esc(dt)} · ${l.entries} move${l.entries === 1 ? '' : 's'} · ${l.ready} restorable now${l.will_skip ? ` · ${l.will_skip} will be skipped` : ''}${extra.length ? ' · ' + extra.join(' · ') : ''}</div>
      </div>
      <span class="log-status ${l.status === 'finished' ? '' : l.status === 'running' ? 'running' : 'empty'}">${esc(l.status)}</span>
      <button class="btn ghost small" data-revert="${esc(l.path)}"${l.ready ? '' : ' disabled'}>${ICON.revert} Revert</button>
    </div>`;
  }).join('');
  const body = `<div class="note-box">${isOrg
    ? 'Revert an organize run: every file is moved back to its original folder, deepest first. Existing files are never overwritten; empty organized folders (including the library folder of that run) are cleaned up afterwards.'
    : 'Revert a rename run (single, batch or official-name fix): files go back to their previous names. Existing files are never overwritten.'}</div>
    ${rows ? `<div class="log-list">${rows}</div>` : `<div class="hint" style="margin-top:12px">No ${isOrg ? 'organize' : 'rename'} logs yet. Every rename or organize run writes one — and it stays here after a restart.</div>`}`;
  openModal({
    title: isOrg ? 'Revert organize' : 'Revert renames', sub: 'Pick a saved log to restore — verified, never overwrites', width: 680, body,
    onMount(el, close) {
      el.addEventListener('click', async e => {
        const b = e.target.closest('[data-revert]');
        if (!b || b.disabled) return;
        const lp = b.dataset.revert;
        close();
        await revertAction(kind, lp);
      });
    }
  });
}

async function quickRevertLast(kind) {
  const logs = await call('list_revert_logs', kind).catch(() => []);
  const top = (logs || []).find(l => l.ready > 0) || (logs || [])[0];
  if (!top) { toast(kind === 'organize' ? 'No organize log to revert yet.' : 'No rename log to revert yet.', 'info'); return; }
  if (!top.ready) { toast('Nothing in ' + top.name + ' can be reverted right now (files already restored).', 'info', 4200); return; }
  await revertAction(kind, top.path);
}

function gotoHealthItem(path) {
  if (!path) return;
  $$('#modal-root .modal-backdrop').forEach(b => b.remove());
  S.filter = { console: 'all', type: 'all', fmt: 'all', drive: 'all' };
  S.farsi = false; S.onlyFav = false; S.query = '';
  const sb = $('#search'); if (sb) sb.value = '';
  updateSearchClear();
  if (!S.byPath.has(path)) {
    refreshAll({ scrollTop: true });
    toast('That title is not in the current library view — run Sync or rescan first.', 'warn', 4600);
    return;
  }
  computeFiltered();
  refreshAll({ scrollTop: false });
  selectPath(path, { force: true, scroll: true });
  setStatus('Showing: ' + ((S.byPath.get(path) || {}).title || baseName(path)), 'idle');
}

async function applyHealthFixes(fixes) {
  const pairs = (fixes || []).map(f => [f.from, f.to]).filter(p => p[0] && p[1]);
  if (!pairs.length) { toast('Nothing to fix.', 'info'); return; }
  const r = await withBusy('Fixing official names…', `${pairs.length} file(s) — write-ahead log + verify`, () => call('official_apply', pairs));
  if (!r) return;
  if (r.ok) {
    if (r.moves && r.moves.length) await afterPathChanges(r.moves);
    else await reloadItems();
    toast(r.msg || 'Official names fixed', 'ok', 5200);
    setStatus(r.msg || 'Official names fixed', 'ok');
  } else {
    toast(r.msg || r.error || 'Nothing fixed', 'warn', 5200);
  }
  $$('#modal-root .modal-backdrop').forEach(b => b.remove());
  openHealthModal();
}

async function openHealthModal() {
  if (!S.items.length) { toast('Open or scan a library first.', 'warn'); return; }
  const h = await withBusy('Checking archive health…', '', () => call('health_check'));
  if (!h || !h.ok) { toast((h && h.error) || 'Health check failed', 'err'); return; }
  const miss = (h.missing || []).map(m => `
    <div class="health-row clickable" data-hshow="${esc(m.path || '')}" title="Click to show this title in the library">
      <span class="hr-main">
        <span><b>${esc(m.title)}</b> <span class="hr-dim">${esc(m.title_id || '')}${m.drive ? ' · ' + esc(m.drive) : ''}</span></span>
        <span class="hr-path">${esc(m.path || '—')}</span>
      </span>
      <span class="hr-btns">
        <button class="btn ghost small" data-hopen="${esc(m.folder || '')}"${m.folder_exists ? '' : ' disabled'} title="Open this folder in Explorer">${ICON.folder} Folder</button>
      </span>
    </div>`).join('');
  const inc = (h.incomplete || []).map(m => {
    const fx = m.fixes || [];
    return `
    <div class="health-row clickable" data-hshow="${esc(m.path || '')}" title="Click to show this title in the library">
      <span class="hr-main">
        <span><b>${esc(m.title)}</b> <span class="hr-dim">${m.missing_count} missing · ${m.parts} of ${m.expected_parts || m.parts} part(s) present${m.gap_missing ? ' · numbering gap' : ''}</span></span>
        ${(m.missing_paths || []).map(p => `<span class="hr-path">${esc(p)}</span>`).join('')}
        ${fx.map(f => `<span class="hr-fix">repair: ${esc(f.old)} <span class="arrow">→</span> ${esc(f.new)}</span>`).join('')}
      </span>
      <span class="hr-btns">
        ${fx.length ? `<button class="btn primary small" data-hfix="${esc(m.path || '')}" title="Restore the original official name(s) — logged and reversible">${ICON.shield} Fix name${fx.length > 1 ? 's' : ''}</button>` : ''}
        <button class="btn ghost small" data-hopen="${esc(m.folder || '')}"${m.folder_exists ? '' : ' disabled'} title="Open this folder in Explorer">${ICON.folder} Folder</button>
      </span>
    </div>`;
  }).join('');
  const dups = (h.duplicates || []).map(d => {
    const first = (d.items || []).find(x => x.exists) || (d.items || [])[0] || {};
    return `
    <div class="health-row clickable" data-hshow="${esc(first.path || '')}" title="Click to show the first copy in the library">
      <span class="hr-main">
        <span><b>${esc(d.title)}</b> <span class="hr-dim">${esc(d.key[0])} · ${esc(String(d.key[1]).toUpperCase())} · v${esc(d.key[2])} · ${d.count} copies · ${esc(d.size_str)} each</span></span>
        ${(d.items || []).map(x => `<span class="hr-path">${esc(x.path || '')}${x.exists ? '' : '  (missing)'}</span>`).join('')}
      </span>
      <span class="hr-btns">
        <button class="btn ghost small" data-hopen="${esc(first.folder || '')}"${first.folder ? '' : ' disabled'} title="Open this folder in Explorer">${ICON.folder} Folder</button>
      </span>
    </div>`;
  }).join('');
  const clean = !h.missing_count && !h.incomplete_count && !h.duplicates_count;
  const body = `
    <div class="health-cards">
      <div class="hcard ${h.present === h.count ? 'ok' : ''}"><div class="hn">${h.present}</div><div class="hl">present &amp; complete</div></div>
      <div class="hcard ${h.missing_count ? 'bad' : 'ok'}"><div class="hn">${h.missing_count}</div><div class="hl">missing files</div></div>
      <div class="hcard ${h.incomplete_count ? 'bad' : 'ok'}"><div class="hn">${h.incomplete_count}</div><div class="hl">broken split sets</div></div>
      <div class="hcard ${h.duplicates_count ? 'warn' : 'ok'}"><div class="hn">${h.duplicates_count}</div><div class="hl">duplicate groups</div></div>
    </div>
    ${h.missing_count ? `<div class="health-sec"><h4>Missing files (${h.missing_count})</h4><div class="health-list">${miss}</div></div>` : ''}
    ${h.incomplete_count ? `<div class="health-sec"><h4>Incomplete split sets (${h.incomplete_count})${h.fixes_count ? ` — ${h.fixes_count} name${h.fixes_count === 1 ? '' : 's'} can be restored` : ''}</h4><div class="health-list">${inc}</div></div>` : ''}
    ${h.duplicates_count ? `<div class="health-sec"><h4>Duplicates — same Title ID, type, version, size &amp; Content ID (${h.duplicates_count})</h4><div class="health-list">${dups}</div></div>` : ''}
    ${clean ? `<div class="note-box" style="margin-top:12px">Everything checks out — all ${h.count} titles are on disk, split sets are complete and there are no duplicates.</div>` : `<div class="hint">Click any row to jump to that title in the library; <b>Folder</b> reveals it in Explorer. Broken split sets with a renamed part can be repaired right here with <b>Fix name</b> (reversible — logged under Tools ▾ → Revert renames). Missing files usually mean a drive is not connected or files were moved outside Game Library — use <b>Sync</b> to pick up files moved on disk.</div>`}`;
  const foot = `<button class="btn ghost" data-close>Close</button>
    <button class="btn ghost" id="hc-refresh">${ICON.sync} Re-check</button>
    ${h.fixes_count ? `<button class="btn primary" id="hc-fixall">${ICON.shield} Fix all names (${h.fixes_count})</button>` : ''}`;
  openModal({
    title: 'Archive health', sub: 'Missing files · broken split sets · duplicate titles — click a row to go there', width: 700, body, foot,
    onMount(el, close) {
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      $('#hc-refresh', el).addEventListener('click', () => { close(); openHealthModal(); });
      const fixAll = $('#hc-fixall', el);
      if (fixAll) fixAll.addEventListener('click', () => { close(); applyHealthFixes(h.fixes || []); });
      el.addEventListener('click', e => {
        const fixBtn = e.target.closest('[data-hfix]');
        if (fixBtn) {
          e.stopPropagation();
          const item = (h.incomplete || []).find(x => x.path === fixBtn.dataset.hfix);
          close();
          if (item && item.fixes && item.fixes.length) applyHealthFixes(item.fixes);
          return;
        }
        const openBtn = e.target.closest('[data-hopen]');
        if (openBtn) {
          e.stopPropagation();
          if (!openBtn.disabled && openBtn.dataset.hopen) openFolder(openBtn.dataset.hopen);
          return;
        }
        const row = e.target.closest('[data-hshow]');
        if (row) gotoHealthItem(row.dataset.hshow);
      });
    }
  });
}

async function syncLibraryUI() {
  if (S.scanning) { toast('A scan is already running.', 'warn'); return; }
  if (!S.lastRoots.length) { toast('No saved source yet — scan drives or a folder first.', 'info'); return; }
  const r = await withBusy('Syncing with disk…', S.lastRoots.join('  ·  '), () => call('sync_library'));
  if (!r || !r.ok) { toast((r && r.error) || 'Sync failed', 'err'); return; }
  if (r.moved && r.moved.length) {
    let changed = false;
    for (const m of r.moved) {
      if (S.fav.delete(m.from)) { S.fav.add(m.to); changed = true; }
      if (S.picked.delete(m.from)) { S.picked.add(m.to); S.pickOrder = S.pickOrder.map(p => p === m.from ? m.to : p); }
    }
    if (changed) call('save_settings', { favorites: [...S.fav] }).catch(() => {});
  }
  await reloadItems();
  S.selected = S.items.length ? S.items[0].path : null;
  S.picked.clear(); S.pickOrder = [];
  refreshAll({ scrollTop: true });
  const msg = r.msg || 'Synced';
  setStatus(msg, 'ok'); toast(msg, 'ok', 5200);
  const details = [];
  if (r.added) details.push(`<b>Added (${r.added})</b>: ${esc((r.added_titles || []).join(', '))}${r.added > (r.added_titles || []).length ? '…' : ''}`);
  if (r.removed) details.push(`<b>Removed (${r.removed})</b>: ${esc((r.removed_titles || []).join(', '))}${r.removed > (r.removed_titles || []).length ? '…' : ''}`);
  if (r.moved && r.moved.length) details.push(`<b>Moved on disk (${r.moved.length})</b>: ${r.moved.slice(0, 6).map(m => `${esc(m.title)} → ${esc(baseName(m.to))}`).join(' · ')}${r.moved.length > 6 ? ' …' : ''}`);
  if (r.changed_count) details.push(`<b>Changed (${r.changed_count})</b>: ${(r.changed || []).slice(0, 5).map(c => esc(c.title)).join(', ')}`);
  if (details.length) {
    openModal({
      title: 'Sync report', sub: 'What changed on disk since the last scan', width: 580,
      body: `<div class="org-summary"><span class="os-chip ready">${r.count} titles in sync</span><span class="os-chip files">${esc(r.total_size_str || '')}</span><span class="os-chip">${(r.elapsed || 0).toFixed(1)}s</span></div><div class="org-safety" style="background:rgba(79,142,247,.06);border-color:rgba(79,142,247,.2);color:#c9dbff">${details.map(d => `<div>${ICON.info}<span>${d}</span></div>`).join('')}</div>`,
      foot: '<button class="btn primary" data-close>Done</button>',
      onMount(el, close) { el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close)); }
    });
  }
}

/* ------------------------------ tools modal ------------------------------ */
async function openToolsModal() {
  const ts = await call('tool_status').catch(() => ({ can_undo: false, undo_count: 0, rename_logs: 0, organize_logs: 0 }));
  const hasItems = S.items.length > 0;
  const hasSel = !!selectedItem();
  const nRen = ts.rename_logs || 0, nOrg = ts.organize_logs || 0;
  const orgPaths = organizePathsFor(null);
  const card = (tool, icon, cls, name, desc, disabled, badge = '') =>
    `<button class="tool-card${disabled ? ' disabled' : ''}" data-tool="${tool}">
      <span class="tool-ico ${cls}">${icon}</span>
      <span><span class="tool-name">${name}${badge ? ` <span class="tool-badge">${badge}</span>` : ''}</span><span class="tool-desc" style="display:block">${desc}</span></span>
    </button>`;
  const body = `
    <div class="tool-sec-title">Organize &amp; rename</div>
    <div class="tool-grid">
      ${card('organize', ICON.organize, 'warn', 'Organize into folders…', orgPaths.paths.length ? (orgPaths.picked ? `Dry-run preview → organize ${orgPaths.paths.length} picked title(s) with a layout preset (Per Game, By Kind, By Type, A-Z Shelf, Flat or Custom).` : 'Dry-run preview → organize the selected title with a layout preset (Per Game, By Kind, By Type, A-Z Shelf, Flat or Custom).') : 'Pick or select a title first — Organize moves only what you choose.', !orgPaths.paths.length)}
      ${card('rename', ICON.edit, '', 'Rename selected…', hasSel ? 'Clean name for the selected title (split parts stay together, official PKGs are never renamed).' : 'Select a game in the library first.', !hasSel)}
      ${card('batch', ICON.layers2, '', 'Batch rename…', 'Pattern-based live preview for picked / selected / visible titles. Official PKGs are skipped.', !hasItems)}
      ${card('official', ICON.shield, 'ok', 'Fix official names…', 'Restore the original names of any renamed part in broken official split sets (not only _0).', !hasItems)}
    </div>
    <div class="tool-sec-title">Undo &amp; restore</div>
    <div class="tool-grid">
      ${card('undo', ICON.undo, '', 'Undo last rename', ts.can_undo ? 'Step back the most recent rename made in this session.' : 'Nothing renamed yet in this session.', !ts.can_undo, ts.can_undo ? `${ts.undo_count} step${ts.undo_count === 1 ? '' : 's'}` : '')}
      ${card('revert-org', ICON.revert, '', 'Revert organize…', nOrg ? `${nOrg} organize log${nOrg === 1 ? '' : 's'} saved — pick one and move the files back.` : 'No organize logs yet — nothing to revert.', !nOrg, nOrg ? String(nOrg) : '')}
      ${card('revert-ren', ICON.revert, '', 'Revert renames…', nRen ? `${nRen} rename log${nRen === 1 ? '' : 's'} saved — restore previous names.` : 'No saved rename logs yet.', !nRen, nRen ? String(nRen) : '')}
      ${card('health', ICON.pulse, 'ok', 'Archive health…', 'Check for missing files, broken split sets and duplicate titles.', !hasItems)}
    </div>
    <div class="hint">Organize and rename run dry first, write a revert log <b>before</b> touching files, verify every move and roll back anything that fails. Logs live in <code>${esc(S.logsDir || '%LOCALAPPDATA%\\Loopayeh\\GameLibrary\\logs')}</code> and survive restarts.</div>`;
  openModal({
    title: 'Library tools', sub: 'Organize, rename, restore and verify — everything logged and reversible.', width: 700, body,
    onMount(el, close) {
      el.addEventListener('click', e => {
        const b = e.target.closest('[data-tool]'); if (!b || b.classList.contains('disabled')) return;
        const t = b.dataset.tool;
        close();
        setTimeout(() => {
          if (t === 'rename') { const it = selectedItem(); if (it) openRenameModal(it.path); else toast('Select a game first.', 'warn'); }
          else if (t === 'batch') openBatchModal();
          else if (t === 'official') openFixOfficialModal();
          else if (t === 'undo') undoRename();
          else if (t === 'organize') openOrganizeModal(organizePathsFor(null));
          else if (t === 'revert-org') openRevertModal('organize');
          else if (t === 'revert-ren') openRevertModal('rename');
          else if (t === 'health') openHealthModal();
        }, 30);
      });
    }
  });
}

/* ------------------------------ context menu ------------------------------ */
let ctxEl = null;
function closeContextMenu() { if (ctxEl) { try { ctxEl.remove(); } catch (e) {} ctxEl = null; } }
function openContextMenu(x, y, path) {
  closeContextMenu();
  const it = S.byPath.get(path);
  if (!it) return;
  const picked = S.picked.has(path);
  const fav = S.fav.has(path);
  const multi = picked && S.picked.size > 1;
  const sep = '<div class="ctx-sep"></div>';
  const item = (act, icon, label, hint = '', disabled = false) =>
    `<button class="ctx-item${disabled ? ' disabled' : ''}" data-act="${act}">${icon}<span>${label}</span>${hint ? `<span class="ctx-hint">${hint}</span>` : ''}</button>`;
  ctxEl = document.createElement('div');
  ctxEl.className = 'ctx-menu';
  ctxEl.innerHTML = [
    `<div class="ctx-item ctx-title">${esc(it.title)}</div>`,
    item('pick', ICON.check, picked ? 'Unpick' : 'Pick for export', 'Space'),
    item('fav', ICON.star, fav ? 'Remove from favorites' : 'Add to favorites'),
    sep,
    item('organize', ICON.organize, multi ? `Organize ${S.picked.size} picked titles…` : 'Organize into folders…', 'dry run'),
    item('rename', ICON.edit, 'Rename…', it.sig === 'official' ? 'official — locked' : ''),
    item('batch', ICON.layers2, multi ? `Batch rename ${S.picked.size} picked…` : 'Batch rename…'),
    item('official', ICON.shield, 'Fix official names…'),
    sep,
    item('open', ICON.folder, 'Open folder', 'Enter'),
    item('copyfolder', ICON.copy, 'Copy folder path'),
    item('copyinfo', ICON.copy, 'Copy title info'),
    sep,
    item('selectall', ICON.layers, 'Select all visible', '', !S.filtered.length),
  ].join('');
  document.body.appendChild(ctxEl);
  const r = ctxEl.getBoundingClientRect();
  let px = x, py = y;
  if (px + r.width > window.innerWidth - 8) px = Math.max(8, window.innerWidth - r.width - 8);
  if (py + r.height > window.innerHeight - 8) py = Math.max(8, window.innerHeight - r.height - 8);
  ctxEl.style.left = px + 'px'; ctxEl.style.top = py + 'px';
  ctxEl.addEventListener('click', async e => {
    const b = e.target.closest('[data-act]'); if (!b || b.classList.contains('disabled')) return;
    const act = b.dataset.act;
    closeContextMenu();
    if (act === 'pick') togglePick(path);
    else if (act === 'fav') toggleFav(path);
    else if (act === 'organize') openOrganizeModal(organizePathsFor(path));
    else if (act === 'rename') openRenameModal(path);
    else if (act === 'batch') openBatchModal();
    else if (act === 'official') openFixOfficialModal();
    else if (act === 'open') openFolder(path);
    else if (act === 'copyfolder') { if (await copyAny(dirName(path))) toast('Folder path copied', 'ok', 1800); }
    else if (act === 'copyinfo') {
      const lines = [it.title, `Title ID: ${it.title_id}`, `Version: ${it.version}`, `Region: ${it.region}`, `Format: ${fmtMeta(it).label}`, `Size: ${it.size_str}`, `Path: ${it.path}`];
      if (it.content_id) lines.splice(2, 0, `Content ID: ${it.content_id}`);
      if (await copyAny(lines.join('\n'))) toast('Title info copied', 'ok', 1800);
    }
    else if (act === 'selectall') $('#btn-select-all').click();
  });
}

/* ============================== about / updates ============================== */
async function openAboutModal() {
  const a = await call('get_about');
  const body = `<div class="about-box">
    <div class="about-logo"><img src="../assets/logo.png" alt=""></div>
    <div class="about-title">Game Library</div>
    <div class="about-ver">${esc(a.version || S.version)}  ·  by Loopayeh</div>
    <div class="about-desc">Browse your PS3 / PS4 / PS5 game archive.<br>Scan drives or folders, see cover art, Title ID, format, version and size, pick titles and export a clean PDF.</div>
    <div class="about-support">
      If you enjoy what I build and want to support my work, you can donate.<br>Every bit of support means a lot. 💙
      <div><button class="about-addr" id="about-addr" title="Click to copy">${esc(a.addr || '')}</button></div>
      <div style="font-size:10px;margin-top:5px">USDT (BEP-20) — click to copy</div>
    </div>
    <div class="about-links">
      ${(a.links || []).map(([label, url], i) => `<button class="btn ${i === 0 ? 'primary' : 'ghost'} small" data-url="${esc(url)}">${esc(label)} ↗</button>`).join('')}
    </div>
    <label class="about-check" title="Check GitHub Releases when Game Library starts">
      <input type="checkbox" id="about-update-check" ${S.settings.update_check !== false ? 'checked' : ''}>
      <span>Check for updates on startup</span>
    </label>
    <label class="about-check" style="margin-top:6px" title="Include GitHub pre-release versions when checking for updates">
      <input type="checkbox" id="about-update-prerelease" ${S.settings.update_prerelease === true ? 'checked' : ''}>
      <span>Show pre-release updates</span>
    </label>
  </div>`;
  const foot = `<button class="btn ghost" data-close>Close</button>`;
  openModal({
    title: 'About Game Library', sub: 'Local collection manager for your game archive.', width: 470, body, foot,
    onMount(el, close) {
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      el.querySelectorAll('[data-url]').forEach(b => b.addEventListener('click', () => call('open_url', b.dataset.url)));
      const addr = $('#about-addr', el);
      addr.addEventListener('click', async () => {
        if (await copyAny(addr.textContent.trim())) toast('USDT address copied', 'ok', 1800);
      });
      const updChk = $('#about-update-check', el);
      updChk.addEventListener('change', () => {
        S.settings.update_check = updChk.checked;
        call('save_settings', { update_check: updChk.checked }).catch(() => {});
      });
      const preChk = $('#about-update-prerelease', el);
      preChk.addEventListener('change', () => {
        S.settings.update_prerelease = preChk.checked;
        call('save_settings', { update_prerelease: preChk.checked }).catch(() => {});
      });
    }
  });
}
function openUpdateModal(r) {
  const info = r.info || {};
  const relName = info.name || info.tag || 'New release';
  const relTag = info.tag || '';
  const relLabel = (relTag && !relName.toLowerCase().includes(relTag.toLowerCase())) ? `${relName} (${relTag})` : relName;
  const body = `
    <div class="note-box">A newer version is available — you have <b>${esc(r.current)}</b>${relTag ? `, the latest is <b>${esc(relTag)}</b>` : ''}.</div>
    <div class="field-label">${esc(relLabel)}</div>
    <div class="notes-box">${esc((info.body || '').trim() || 'No release notes.')}</div>`;
  const foot = `<button class="btn ghost" data-close>Later</button>
    <button class="btn primary" id="up-go">Download + Restart</button>`;
  openModal({
    title: 'Update available', width: 560, body, foot,
    onMount(el, close) {
      el.querySelectorAll('[data-close]').forEach(b => b.addEventListener('click', close));
      $('#up-go', el).addEventListener('click', async () => {
        close();
        const res = await withBusy('Downloading update…', 'The app will restart automatically.', () => call('download_update'));
        if (!res) return;
        if (!res.ok) { toast(res.error || 'Update failed', 'err', 5200); return; }
        if (res.restart) { toast('Update ready — restarting…', 'ok'); setStatus('Restarting with the new version…', 'ok'); }
        else toast('Update saved to ' + (res.path || ''), 'ok', 5200);
      });
    }
  });
}
async function checkUpdatesUI() {
  const r = await withBusy('Checking for updates…', '', () => call('check_updates'));
  if (!r) return;
  if (!r.ok) { toast(r.error || 'Update check failed', 'err'); return; }
  if (!r.newer) { toast(`You have the latest version (${r.current}).`, 'ok'); setStatus(`Up to date (${r.current})`, 'ok'); return; }
  openUpdateModal(r);
}
async function autoCheckUpdates() {
  try {
    const r = await call('check_updates');
    if (r && r.ok && r.newer) openUpdateModal(r);
  } catch (e) { /* offline or no releases — stay quiet */ }
}

/* ============================== keyboard ============================== */
function navigateSelection(delta) {
  if (!S.filtered.length) return;
  let idx = S.filtered.findIndex(i => i.path === S.selected);
  if (idx < 0) idx = 0;
  if (S.view === 'covers') {
    const cards = $$('#cover-view .card');
    let cols = 4;
    if (cards.length) {
      const top = cards[0].offsetTop;
      let n = 0; for (const c of cards) { if (c.offsetTop === top) n++; else break; }
      if (n > 0) cols = n;
    }
    if (delta === -1 || delta === 1) delta = delta; // same row step
  }
  const next = Math.max(0, Math.min(S.filtered.length - 1, idx + delta));
  if (next === idx) return;
  selectPath(S.filtered[next].path, { scroll: true });
}
function bindKeyboard() {
  window.addEventListener('keydown', e => {
    const tag = (e.target && e.target.tagName || '').toLowerCase();
    const typing = tag === 'input' || tag === 'textarea' || tag === 'select';
    if (e.key === 'Escape') {
      if (ctxEl) { closeContextMenu(); e.preventDefault(); return; }
      if (closeTopModal()) { e.preventDefault(); return; }
      if (document.activeElement === $('#search')) { $('#search').blur(); }
      else if (S.query) { $('#search').value = ''; S.query = ''; updateSearchClear(); refreshAll({ scrollTop: true }); }
      else { toggleLibraryMenu(false); toggleToolsMenu(false); }
      return;
    }
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') { e.preventDefault(); $('#search').focus(); $('#search').select(); return; }
    if (typing) return;
    if ($$('#modal-root .modal-backdrop').length) return;
    if (ctxEl) closeContextMenu();
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'f') return;
    if (e.key === 'F2' && S.selected) { e.preventDefault(); openRenameModal(S.selected); return; }
    if (e.key === 'Delete') return;
    if (e.key === ' ' || e.code === 'Space') {
      if (S.selected) { e.preventDefault(); togglePick(S.selected); }
      return;
    }
    if (e.key === 'Enter') { if (S.selected && !e.ctrlKey) { e.preventDefault(); openFolder(S.selected); } return; }
    if (['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) {
      e.preventDefault();
      if (S.view === 'covers') {
        if (e.key === 'ArrowLeft') navigateSelection(-1);
        else if (e.key === 'ArrowRight') navigateSelection(1);
        else {
          const cards = $$('#cover-view .card');
          let cols = 4;
          if (cards.length) { const top = cards[0].offsetTop; let n = 0; for (const c of cards) { if (c.offsetTop === top) n++; else break; } if (n > 0) cols = n; }
          navigateSelection(e.key === 'ArrowUp' ? -cols : cols);
        }
      } else navigateSelection(e.key === 'ArrowUp' ? -1 : e.key === 'ArrowDown' ? 1 : 0);
    }
  });
}

/* ============================== global binding ============================== */
function bindGlobal() {
  // search
  const sb = $('#search');
  const applySearch = debounce(() => {
    const q = sb.value.trim().toLowerCase();
    if (q === S.query) return;
    S.query = q; updateSearchClear(); refreshAll({ scrollTop: true });
  }, 150);
  sb.addEventListener('input', () => { updateSearchClear(); applySearch(); });
  $('#search-clear').addEventListener('click', () => { sb.value = ''; S.query = ''; updateSearchClear(); refreshAll({ scrollTop: true }); sb.focus(); });

  // view switch
  $('#view-seg').addEventListener('click', e => {
    const b = e.target.closest('.seg-btn'); if (b) setView(b.dataset.view);
  });
  // sort
  $('#sort').value = S.sort;
  $('#sort').addEventListener('change', e => {
    S.sort = e.target.value; call('save_settings', { sort: S.sort }).catch(() => {});
    refreshAll({ scrollTop: true });
  });
  // scan buttons
  $('#btn-drives').addEventListener('click', () => openDrivesModal());
  $('#btn-folder').addEventListener('click', () => pickFolder());
  $('#btn-cancel-scan').addEventListener('click', () => cancelScan());
  $('#btn-select-all').addEventListener('click', () => {
    if (!S.filtered.length) return;
    const all = S.filtered.every(i => S.picked.has(i.path));
    if (all) {
      S.filtered.forEach(i => { S.picked.delete(i.path); });
      S.pickOrder = S.pickOrder.filter(p => S.picked.has(p));
      toast('Cleared picks for visible titles', 'info', 2200);
    } else {
      let n = 0;
      S.filtered.forEach(i => { if (!S.picked.has(i.path)) { S.picked.add(i.path); S.pickOrder.push(i.path); n++; } });
      toast(`Picked ${n} visible title${n === 1 ? '' : 's'}`, 'ok', 2200);
    }
    refreshAll();
  });

  // menus (Library ▾ and Tools ▾ close each other)
  const closeMenus = () => { toggleLibraryMenu(false); toggleToolsMenu(false); };
  $('#btn-library').addEventListener('click', e => {
    e.stopPropagation();
    const willShow = $('#library-menu').classList.contains('hidden');
    closeMenus(); toggleLibraryMenu(willShow);
  });
  $('#btn-tools').addEventListener('click', e => {
    e.stopPropagation();
    const willShow = $('#tools-menu').classList.contains('hidden');
    closeMenus(); toggleToolsMenu(willShow);
    if (willShow) refreshToolBadges();
  });
  document.addEventListener('click', e => {
    if (!e.target.closest('.menu-wrap')) closeMenus();
    if (!e.target.closest('.ctx-menu')) closeContextMenu();
  });
  $('#library-menu').addEventListener('click', e => {
    const b = e.target.closest('.menu-item'); if (!b) return;
    toggleLibraryMenu(false);
    const act = b.dataset.act;
    if (act === 'save-lib') saveLibrary();
    else if (act === 'open-lib') openLibrary();
    else if (act === 'sync') syncLibraryUI();
    else if (act === 'rescan') rescanFresh();
    else if (act === 'folder-scan') pickFolder();
    else if (act === 'drives-scan') openDrivesModal();
    else if (act === 'tools') openToolsModal();
    else if (act === 'updates') checkUpdatesUI();
    else if (act === 'about') openAboutModal();
  });
  $('#tools-menu').addEventListener('click', e => {
    const b = e.target.closest('.menu-item'); if (!b) return;
    toggleToolsMenu(false);
    const act = b.dataset.act;
    if (act === 'organize') openOrganizeModal(organizePathsFor(null));
    else if (act === 'batch') openBatchModal();
    else if (act === 'official') openFixOfficialModal();
    else if (act === 'rename') { const it = selectedItem(); if (it) openRenameModal(it.path); else toast('Select a game first.', 'warn'); }
    else if (act === 'revert-organize') quickRevertLast('organize');
    else if (act === 'revert-rename') quickRevertLast('rename');
    else if (act === 'health') openHealthModal();
    else if (act === 'tools') openToolsModal();
  });
  $('#btn-sync').addEventListener('click', () => syncLibraryUI());
  $('#btn-health').addEventListener('click', () => openHealthModal());
  window.addEventListener('resize', () => closeContextMenu());

  // export bar
  $('#btn-pdf').addEventListener('click', () => exportPdfUI());
  $('#btn-txt').addEventListener('click', () => exportTxtUI());
  $('#btn-copy').addEventListener('click', () => copyTextUI());
  $('#btn-clear-picks').addEventListener('click', () => {
    if (!S.picked.size) return;
    S.picked.clear(); S.pickOrder = [];
    refreshAll();
    setStatus('Picks cleared', 'idle');
  });

  bindCenterEvents();
  bindKeyboard();
}

/* ============================== boot ============================== */
async function init() {
  S.api = window.pywebview.api;
  let boot;
  try {
    boot = await call('get_boot');
  } catch (e) {
    document.body.innerHTML = '<div style="padding:40px;font-family:Segoe UI;color:#fff">Could not connect to the Game Library backend.<br>' + esc(String(e)) + '</div>';
    return;
  }
  S.version = boot.version || '';
  S.logsDir = boot.logs_dir || '';
  S.settings = boot.settings || {};
  S.fav = new Set(Array.isArray(S.settings.favorites) ? S.settings.favorites : []);
  S.lastRoots = Array.isArray(boot.last_roots) ? boot.last_roots.slice() : [];
  S.restored = !!boot.restored;
  S.restoredMtime = boot.restored_mtime || 0;
  if (['covers', 'list'].includes(S.settings.view)) S.view = S.settings.view;
  if (['title', 'size', 'added', 'modified'].includes(S.settings.sort)) S.sort = S.settings.sort;
  applyViewUI();
  $('#sort').value = S.sort;
  bindGlobal();
  if (boot.has_items) {
    await reloadItems();
    S.selected = S.items.length ? S.items[0].path : null;
  }
  refreshAll();
  updateSearchClear();
  if (boot.has_items) {
    if (boot.restored) {
      const when = S.restoredMtime ? ` · saved ${fmtDate(S.restoredMtime, true)}` : '';
      setStatus(`Last library restored — ${S.items.length} title${S.items.length === 1 ? '' : 's'}${when}${S.lastRoots.length ? ' · press Sync to refresh from disk' : ''}`, 'ok');
    } else {
      setStatus(`Library restored — ${S.items.length} titles in memory.`, 'ok');
    }
  } else {
    setStatus('Ready — press “Scan drives” or “Folder…” to build your library.', 'idle');
  }
  if (S.settings.update_check !== false) setTimeout(autoCheckUpdates, 2500);
}

function bootFailed(msg) {
  if (document.getElementById('boot-fail')) return;
  const d = document.createElement('div');
  d.id = 'boot-fail';
  d.style.cssText = 'position:fixed;left:50%;top:50%;transform:translate(-50%,-50%);z-index:9999;max-width:560px;background:#3a1a1a;border:1px solid #7a3030;color:#fff;padding:16px 20px;border-radius:12px;font:13px/1.6 Segoe UI,sans-serif;text-align:center';
  d.textContent = 'Game Library could not start its interface' + (msg ? ' — ' + msg : '.') + '  Restart the app, or run it with --classic for the classic window.';
  document.body.appendChild(d);
}

let booted = false;
function tryBoot() {
  if (booted) return;
  if (window.pywebview && window.pywebview.api) {
    booted = true;
    init().catch(err => {
      console.error(err);
      bootFailed((err && (err.message || err)) || '');
    });
  }
}
window.addEventListener('pywebviewready', tryBoot);
tryBoot();
setTimeout(() => { if (!booted) bootFailed('the backend bridge did not answer'); }, 6000);
