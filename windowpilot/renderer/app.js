// WindowPilot renderer. Talks to the engine only through window.wp (preload).
'use strict';

const $ = (id) => document.getElementById(id);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const S = {
  engine: 'starting',
  pilots: [],           // every Claude session the engine knows: {id, n, label, via, by, last_tool, target}
  next: { hwnd: 0 },    // window the user picked for the next Claude that needs one
  viewing: 'next',      // which Claude the live view + window picker are about ('next' = the next Claude)
  manualView: false,    // the user clicked a card: stop following the most active Claude
  paused: false,
  settings: { allow_foreground: true, lock_target: false },
  lastMcp: 0,
  lastTool: 0,
  skew: 0,              // engine clock - local clock
  seq: 0,
  windows: [],
  view: 'window',
  display: 0,
  cw: 0, ch: 0,         // client size of the frame being shown
  markers: [],
  liveOk: false,
};

// ------------------------------------------------------------------ icons
const SVG = {
  pointer: '<svg viewBox="0 0 16 16" class="i"><path d="M3.5 2.2v10.6l2.9-2.7 1.9 4.2 2-.9-1.9-4.1h4Z"/></svg>',
  keyboard: '<svg viewBox="0 0 16 16" class="i"><rect x="1.5" y="4" width="13" height="8.5" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.3"/><path d="M4 6.8h1M7.5 6.8h1M11 6.8h1M5 9.8h6" stroke="currentColor" stroke-width="1.3" stroke-linecap="round"/></svg>',
  uia: '<svg viewBox="0 0 16 16" class="i"><rect x="1.8" y="1.8" width="5" height="4" rx="1"/><rect x="9.2" y="6" width="5" height="4" rx="1"/><rect x="9.2" y="11.2" width="5" height="3.4" rx="1"/><path d="M4.3 5.8v7.1h4.9M4.3 8h4.9" fill="none" stroke="currentColor" stroke-width="1.2"/></svg>',
  see: '<svg viewBox="0 0 16 16" class="i"><path d="M1.3 8S3.8 3.4 8 3.4 14.7 8 14.7 8 12.2 12.6 8 12.6 1.3 8 1.3 8Z" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="8" cy="8" r="2.1"/></svg>',
  misc: '<svg viewBox="0 0 16 16" class="i"><circle cx="3.5" cy="8" r="1.3"/><circle cx="8" cy="8" r="1.3"/><circle cx="12.5" cy="8" r="1.3"/></svg>',
  target: '<svg viewBox="0 0 16 16" class="i"><circle cx="8" cy="8" r="5.5" fill="none" stroke="currentColor" stroke-width="1.3"/><circle cx="8" cy="8" r="2"/></svg>',
  pause: '<svg viewBox="0 0 16 16" class="i"><rect x="4" y="3" width="3" height="10" rx="1"/><rect x="9" y="3" width="3" height="10" rx="1"/></svg>',
  play: '<svg viewBox="0 0 16 16" class="i"><path d="M5 3.2v9.6L13 8Z"/></svg>',
  gear: '<svg viewBox="0 0 16 16" class="i"><circle cx="8" cy="8" r="2.3" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M8 1.5v2M8 12.5v2M1.5 8h2M12.5 8h2M3.4 3.4l1.4 1.4M11.2 11.2l1.4 1.4M3.4 12.6l1.4-1.4M11.2 4.8l1.4-1.4" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>',
  power: '<svg viewBox="0 0 16 16" class="i"><path d="M8 1.8v5.4" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/><path d="M4.6 4.2a5 5 0 1 0 6.8 0" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
};

const TOOLS = {
  click: ['Click', 'pointer'], move_mouse: ['Hover', 'pointer'], drag: ['Drag', 'pointer'], scroll: ['Scroll', 'pointer'],
  type_text: ['Type text', 'keyboard'], press_key: ['Press key', 'keyboard'],
  read_clipboard: ['Read clipboard', 'misc'], write_clipboard: ['Write clipboard', 'misc'], release_window: ['Release window', 'see'],
  screenshot: ['Screenshot', 'see'], zoom: ['Zoom', 'see'], screenshot_display: ['Display screenshot', 'see'],
  list_displays: ['List displays', 'see'], list_windows: ['List windows', 'see'], get_target: ['Check target', 'see'],
  select_window: ['Select window', 'see'], restore_window: ['Restore window', 'see'],
  get_ui_tree: ['Read UI tree', 'uia'], find_elements: ['Find elements', 'uia'], invoke_element: ['Invoke element', 'uia'],
  set_element_text: ['Set text', 'uia'], get_element_text: ['Read text', 'uia'],
};

// ----------------------------------------------------------- app icons
const iconCache = new Map();
function iconFor(path) {
  if (!path) return Promise.resolve(null);
  if (!iconCache.has(path)) iconCache.set(path, window.wp.icon(path).catch(() => null));
  return iconCache.get(path);
}
function paintIcon(el, path, name) {
  el.textContent = (name || '?').replace(/\.exe$/i, '').slice(0, 1).toUpperCase();
  el.classList.remove('has-img');
  el.style.backgroundImage = '';
  iconFor(path).then((url) => {
    if (url && el.isConnected !== false) {
      el.textContent = '';
      el.classList.add('has-img');
      el.style.backgroundImage = `url("${url}")`;
    }
  });
}

// ------------------------------------------------------------ presence
function renderPresence() {
  const el = $('presence');
  const txt = $('presenceText');
  const now = Date.now() / 1000 + S.skew;
  let state = 'idle', text = 'Waiting for Claude';
  const working = S.pilots.filter((p) => p.last_tool && now - p.last_tool < 4);
  const n = S.pilots.length;
  if (S.engine !== 'ready') { state = 'offline'; text = S.engine === 'starting' ? 'Starting engine…' : 'Engine offline'; }
  else if (S.paused) { state = 'paused'; text = 'Paused'; }
  else if (working.length) {
    state = 'working';
    text = working.length === 1 ? `${working[0].label} is working` : `${working.length} Claudes are working`;
  }
  else if (n || S.lastMcp) {
    state = 'connected';
    const ago = Math.max(0, now - (S.lastTool || S.lastMcp));
    const who = n > 1 ? `${n} Claudes connected` : 'Claude connected';
    text = S.lastTool ? `${who} · last action ${fmtAgo(ago)}` : who;
  }
  el.dataset.state = state;
  txt.textContent = text;
}
function fmtAgo(s) {
  if (s < 60) return `${Math.round(s)}s ago`;
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  return `${Math.round(s / 3600)}h ago`;
}

// --------------------------------------------------------------- pause
function renderPause() {
  document.body.classList.toggle('paused', S.paused);
  const b = $('pauseBtn');
  b.classList.toggle('resume', S.paused);
  b.querySelector('svg').outerHTML = S.paused ? SVG.play : SVG.pause;
  $('pauseLabel').textContent = S.paused ? 'Resume' : 'Pause';
  b.title = S.paused ? 'Let Claude act again' : 'Pause Claude (Ctrl+Alt+End)';
  renderPresence();
}
async function setPaused(p) {
  try {
    const r = await window.wp.post('/api/pause', { paused: p, source: 'app' });
    S.paused = r.paused;
  } catch {}
  renderPause();
}

// -------------------------------------------------------------- Claudes
const colorOf = (p) => (p ? ((p.n - 1) % 6) + 1 : 0);
const VIA = { mcp: 'MCP', script: 'script', header: 'named', session: 'session', shared: 'shared' };
function viewed() { return S.pilots.find((p) => p.id === S.viewing) || null; }
function viewedTarget() { const p = viewed(); return p ? p.target : S.next; }
function holderOf(hwnd) { return hwnd ? S.pilots.find((p) => p.target.hwnd === hwnd) || null : null; }

// Keep the view on something sensible as Claudes come and go.
function settleView() {
  if (S.viewing !== 'next' && !viewed()) { S.viewing = 'next'; S.manualView = false; }
  if (S.manualView || !S.pilots.length) return;
  if (S.viewing === 'next' && S.next.hwnd) return;   // a pick is waiting for the next Claude
  const cur = viewed();
  if (cur && cur.target.hwnd) return;                // stay on a Claude that has a window (no flip-flopping)
  const withWin = S.pilots.filter((p) => p.target.hwnd);
  const pool = withWin.length ? withWin : S.pilots;
  const last = [...pool].sort((a, b) => (b.last_tool || b.created) - (a.last_tool || a.created))[0];
  if (last) S.viewing = last.id;
}

function view(id, manual = true) {
  S.viewing = id;
  if (manual) S.manualView = true;
  setView('window');
  renderPilots();
}

function cardHtml(p) {
  const t = p ? p.target : S.next;
  const color = colorOf(p);
  const head = p
    ? `<div class="pilot-head"><span class="pilot-badge">${esc(p.label)}</span><span class="pilot-via" title="How this Claude reaches WindowPilot">${esc(VIA[p.via] || p.via)}</span>
       <span class="pilot-ago"></span></div>`
    : `<div class="pilot-head"><span class="pilot-badge">Next Claude</span></div>`;
  let body;
  if (t.hwnd) {
    const chips = [];
    if (p && p.by) chips.push(`<span class="chip by">Picked by ${p.by === 'claude' ? esc(p.label) : 'you'}</span>`);
    if (!p) chips.push('<span class="chip by">Waiting for a Claude</span>');
    if (t.minimized) chips.push('<span class="chip warn">Minimized</span>');
    body = `<div class="target-row"><div class="app-icon lg" data-path="${esc(t.path)}" data-proc="${esc(t.process)}"></div>
        <div class="target-text"><div class="target-title">${esc(t.title || '(untitled)')}</div>
        <div class="target-meta">${esc(t.process || '?')} · ${t.width}×${t.height}</div></div></div>
      ${chips.length ? `<div class="target-chips">${chips.join('')}</div>` : ''}
      <div class="target-actions">
        ${t.minimized ? '<button class="btn ghost sm" data-act="restore">Restore without focus</button>' : ''}
        <button class="btn ghost sm" data-act="release">${p ? 'Release' : 'Clear'}</button>
      </div>`;
  } else {
    body = p
      ? '<div class="pilot-none">No window yet. Click one below to give it one, or let it choose.</div>'
      : '<div class="pilot-none">Pick a window below and the next Claude that needs one will use it. Each Claude gets its own window.</div>';
  }
  return `<div class="pilot-card${p ? '' : ' next'}${S.viewing === (p ? p.id : 'next') ? ' viewing' : ''}"
    data-id="${p ? p.id : 'next'}" data-color="${color}">${head}${body}</div>`;
}

let lastCards = '';
function renderPilots() {
  settleView();
  const list = $('pilotList');
  const showNext = !S.pilots.length || S.next.hwnd || S.viewing === 'next';
  const html = S.pilots.map(cardHtml).join('') + (showNext ? cardHtml(null) : '');
  if (html !== lastCards) {
    lastCards = html;
    list.innerHTML = html;
    for (const el of list.querySelectorAll('.app-icon[data-path]')) paintIcon(el, el.dataset.path, el.dataset.proc);
    for (const card of list.querySelectorAll('.pilot-card')) {
      card.addEventListener('click', (e) => {
        const act = e.target.closest('[data-act]')?.dataset.act;
        const id = card.dataset.id;
        const pilot = id === 'next' ? '' : id;
        if (act === 'release') { pick(0, pilot); return; }
        if (act === 'restore') { window.wp.post('/api/restore', { pilot }).then(() => toast('<b>Restored</b>  without taking focus')); return; }
        view(id);
      });
    }
  }
  // time-dependent bits update in place, so the cards aren't rebuilt (and clicks don't miss) every second
  const now = Date.now() / 1000 + S.skew;
  for (const card of list.querySelectorAll('.pilot-card')) {
    const ago = card.querySelector('.pilot-ago');
    const t = (S.pilots.find((x) => x.id === card.dataset.id) || {}).last_tool || 0;
    if (ago) ago.textContent = t ? fmtAgo(Math.max(0, now - t)) : '';
    card.classList.toggle('working', !!t && now - t < 4);
  }
  $('pilotCount').textContent = S.pilots.length ? String(S.pilots.length) : '';
  $('lockToggle').checked = !!S.settings.lock_target;
  const p = viewed();
  const who = $('viewWho');
  who.classList.toggle('hidden', S.view !== 'window' || (!p && !S.next.hwnd));
  who.dataset.color = String(colorOf(p));
  who.textContent = p ? `${p.label}${p.target.hwnd ? ' · ' + (p.target.title || '') : ''}` : 'Next Claude';
  renderWindows();
}

// The user gives a window to the Claude being viewed (or to the next Claude).
async function pick(hwnd, pilot) {
  try {
    await window.wp.post('/api/select', { hwnd, pilot });
    await refreshState();
  } catch (e) {
    toast(`Couldn't select: ${esc(e.message)}`);
  }
}

// ------------------------------------------------------------- windows
function renderWindows() {
  const q = $('search').value.trim().toLowerCase();
  const list = S.windows.filter((w) => !q || w.title.toLowerCase().includes(q) || w.process.toLowerCase().includes(q));
  $('winCount').textContent = S.windows.length ? String(S.windows.length) : '';
  const ul = $('winList');
  const existing = new Map([...ul.children].map((li) => [li.dataset.key, li]));
  const frag = document.createDocumentFragment();
  for (const w of list) {
    const key = `${w.hwnd}|${w.title}|${w.minimized}`;
    let li = existing.get(key);
    if (!li) {
      li = document.createElement('li');
      li.className = 'win-item';
      li.dataset.key = key;
      li.dataset.hwnd = w.hwnd;
      li.title = `${w.title}\n${w.path || w.process}`;
      li.innerHTML = `<div class="app-icon"></div>
        <div class="win-text"><div class="win-title">${esc(w.title)}</div><div class="win-proc">${esc(w.process)}</div></div>
        ${w.minimized ? '<span class="win-tag">min</span>' : ''}<span class="win-claude hidden"></span>`;
      paintIcon(li.querySelector('.app-icon'), w.path, w.process);
      li.addEventListener('click', () => {
        // a window another Claude has: show that Claude. Otherwise give it to the one you're viewing.
        const h = holderOf(w.hwnd);
        if (h) { view(h.id); return; }
        pick(w.hwnd, S.viewing === 'next' ? '' : S.viewing);
      });
    }
    const h = holderOf(w.hwnd);
    const tag = li.querySelector('.win-claude');
    tag.classList.toggle('hidden', !h);
    tag.textContent = h ? h.label : '';
    li.dataset.color = String(h ? colorOf(h) : S.viewing === 'next' ? 1 : colorOf(viewed()));
    li.title = `${w.title}\n${w.path || w.process}${h ? `\nControlled by ${h.label}. Click to watch it.` : ''}`;
    li.classList.toggle('selected', w.hwnd === viewedTarget().hwnd);
    frag.appendChild(li);
  }
  ul.replaceChildren(frag);
}

async function refreshWindows() {
  if (S.engine !== 'ready') return;
  try { S.windows = await window.wp.get('/api/windows'); renderWindows(); } catch {}
}

// -------------------------------------------------------------- polling
async function refreshState() {
  const st = await window.wp.get('/api/state');
  S.skew = st.now - Date.now() / 1000;
  S.pilots = st.pilots || [];
  S.next = st.default_pick || { hwnd: 0 };
  S.lastMcp = st.last_mcp;
  S.lastTool = st.last_tool;
  const pauseChanged = st.paused !== S.paused;
  S.paused = st.paused;
  S.settings = st.settings;
  renderPilots();
  if (pauseChanged) renderPause();
  renderPresence();
}

async function pollState() {
  for (;;) {
    if (S.engine === 'ready') {
      try {
        await refreshState();
      } catch {}
    }
    await sleep(500);
  }
}

async function pollEvents() {
  let first = true;
  for (;;) {
    if (S.engine === 'ready') {
      try {
        const evs = await window.wp.get(`/api/events?since=${S.seq}`);
        if (evs.length && evs[0].seq < S.seq) S.seq = 0; // engine restarted
        for (const ev of evs) {
          S.seq = Math.max(S.seq, ev.seq);
          addEvent(ev, first);
        }
        first = false;
      } catch {}
    }
    await sleep(300);
  }
}

async function pollWindows() {
  for (;;) {
    if (S.engine === 'ready' && !document.hidden) await refreshWindows();
    await sleep(2500);
  }
}

// ------------------------------------------------------------- activity
function addEvent(ev, historic) {
  const feed = $('feed');
  const li = document.createElement('li');
  const time = new Date(ev.ts).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' });

  const color = ev.pn ? String(((ev.pn - 1) % 6) + 1) : '';
  const who = ev.plabel ? `<span class="ev-who">${esc(ev.plabel)}</span>` : '';
  if (color) li.dataset.color = color;
  if (ev.kind === 'tool') {
    const [label, cat] = TOOLS[ev.tool] || [ev.tool, 'misc'];
    li.className = `ev ${ev.status === 'ok' ? '' : ev.status}`;
    li.dataset.cat = cat;
    const summary = (ev.summary || '').replace(/element_id=\d+(, )?/, '').replace(/, $/, '');
    let detail = ev.status === 'ok' ? [ev.label, summary].filter(Boolean).join('  ') : ev.error || '';
    if (ev.status === 'ok' && ev.result) detail += (detail ? '  → ' : '→ ') + ev.result;
    li.innerHTML = `<div class="ev-icon">${SVG[cat]}</div>
      <div class="ev-title">${who}${esc(label)}${ev.status === 'blocked' ? ' · blocked' : ev.status === 'error' ? ' · failed' : ''}</div>
      <div class="ev-time">${time}</div>
      <div class="ev-detail">${esc(detail)}${ev.ms >= 50 ? ` <span class="ev-ms">${ev.ms}ms</span>` : ''}</div>`;
    if (!historic) {
      if (ev.x !== undefined && S.view === 'window' && ev.pilot === S.viewing) S.markers.push({ x: ev.x, y: ev.y, t: performance.now(), tool: ev.tool, color });
      const what = ev.label || ev.summary;
      if (!ev.pilot || ev.pilot === S.viewing || S.pilots.length < 2) {
        toast(`<span data-color="${color || 1}"><span class="who">${esc(ev.plabel || '')}</span></span>${ev.plabel ? '  ' : ''}<b>${esc(label)}</b>${what ? '  ' + esc(what) : ''}`);
      }
    }
  } else {
    let icon = SVG.misc, text = '', cls = 'sys';
    if (ev.kind === 'target') {
      icon = SVG.target; cls += ' target';
      const p = ev.plabel || 'Claude', t = ev.title || '';
      if (ev.pending) text = ev.hwnd ? `You picked “${t}” for the next Claude` : 'Cleared the pick for the next Claude';
      else if (ev.hwnd) text = ev.by === 'claude' ? `${p} took “${t}”` : `You gave ${p} “${t}”`;
      else if (ev.by === 'claude') text = `${p} let go of “${t}”`;
      else if (ev.by === 'user') text = `You took “${t}” from ${p}`;
      else if (ev.by === 'closed') text = `“${t}” closed (${p}'s window)`;
      else text = `${p}'s window “${t}” was freed (its session ended)`;
      if (!historic) refreshState().catch(() => {});
    } else if (ev.kind === 'pilot') {
      icon = SVG.power; cls += ' target';
      text = ev.action === 'joined' ? `${ev.plabel} connected${ev.via && ev.via !== 'mcp' ? ` (${VIA[ev.via] || ev.via})` : ''}`
        : `${ev.plabel} disconnected${ev.title ? `, freed “${ev.title}”` : ''}`;
      if (!historic) refreshState().catch(() => {});
    } else if (ev.kind === 'pause') {
      icon = ev.paused ? SVG.pause : SVG.play; cls += ev.paused ? ' pause' : ' resume';
      text = ev.paused ? `Paused${ev.source === 'hotkey' ? ' with Ctrl+Alt+End' : ''}` : 'Resumed';
    } else if (ev.kind === 'settings') {
      icon = SVG.gear;
      text = Object.entries(ev).filter(([k]) => !['seq', 'ts', 'kind'].includes(k))
        .map(([k, v]) => `${k.replace('_', ' ')} ${v ? 'on' : 'off'}`).join(', ');
      text = `Setting: ${text}`;
    } else if (ev.kind === 'system') {
      icon = SVG.power; text = ev.message;
    } else return;
    li.className = `ev ${cls}`;
    li.innerHTML = `<div class="ev-icon">${icon}</div><div class="ev-title">${esc(text)}</div><div class="ev-time">${time}</div>`;
  }
  feed.prepend(li);
  while (feed.children.length > 300) feed.lastElementChild.remove();
  $('feedEmpty').classList.add('hidden');
  $('actCount').textContent = String(feed.children.length);
}

let toastTimer = 0;
function toast(html) {
  const t = $('toast');
  t.innerHTML = html;
  t.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => t.classList.remove('show'), 2200);
}

// ---------------------------------------------------------- live frames
let frameUrl = '';
function setEmpty(title, sub) {
  $('frameWrap').classList.remove('show');
  $('emptyState').classList.remove('hidden');
  $('emptyTitle').textContent = title;
  $('emptySub').textContent = sub;
  $('liveBadge').classList.remove('on');
  $('liveText').textContent = 'Idle';
  $('sizeStat').textContent = '';
}

async function frameLoop() {
  const img = $('frame');
  for (;;) {
    const t0 = performance.now();
    if (document.hidden || S.engine !== 'ready') { await sleep(400); continue; }
    if (S.view === 'window' && !viewedTarget().hwnd) {
      const p = viewed();
      setEmpty(p ? `${p.label} has no window yet` : 'Pick a window to watch',
        p ? 'Click a window on the left to give it one, or let it choose.'
          : 'Each Claude works on its own window in the background, with no glow and no takeover. You keep using your PC.');
      await sleep(300);
      continue;
    }
    const vp = $('viewport');
    const max = Math.min(2200, Math.round(Math.max(vp.clientWidth, vp.clientHeight) * devicePixelRatio));
    let r;
    const pilot = S.viewing === 'next' ? '' : S.viewing;
    try { r = await window.wp.frame(S.view, S.display, max, pilot); } catch (e) { r = { error: String(e.message || e) }; }
    if (r.error) {
      const min = /minimized/i.test(r.error);
      setEmpty(min ? 'Window is minimized' : 'Can’t capture this window',
        min ? 'Windows doesn’t draw minimized windows. Use “Restore without focus” on the left.' : r.error);
    } else {
      const url = URL.createObjectURL(new Blob([r.data], { type: 'image/jpeg' }));
      await new Promise((res) => { img.onload = res; img.onerror = res; img.src = url; });
      if (frameUrl) URL.revokeObjectURL(frameUrl);
      frameUrl = url;
      S.cw = r.cw; S.ch = r.ch;
      $('frameWrap').classList.add('show');
      $('emptyState').classList.add('hidden');
      $('liveBadge').classList.add('on');
      $('liveText').textContent = 'Live';
      $('sizeStat').textContent = `${r.cw} × ${r.ch}`;
    }
    const dt = performance.now() - t0;
    await sleep(Math.max(40, 125 - dt)); // ~8 fps, never hammering
  }
}

// ---------------------------------------------------- click ripple layer
function drawOverlay() {
  const c = $('overlay');
  const img = $('frame');
  const w = img.clientWidth, h = img.clientHeight;
  const dpr = devicePixelRatio;
  if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) {
    c.width = Math.round(w * dpr);
    c.height = Math.round(h * dpr);
  }
  const g = c.getContext('2d');
  g.clearRect(0, 0, c.width, c.height);
  const now = performance.now();
  S.markers = S.markers.filter((m) => now - m.t < 1400);
  if (S.cw && S.view === 'window') {
    const sx = (w / S.cw) * dpr, sy = (h / S.ch) * dpr;
    const rgb = { 1: '94,234,212', 2: '134,168,255', 3: '183,155,255', 4: '246,185,85', 5: '255,138,216', 6: '181,232,107' };
    for (const m of S.markers) {
      const c = rgb[m.color] || rgb[1];
      const p = (now - m.t) / 1400;
      const x = m.x * sx, y = m.y * sy;
      const ease = 1 - Math.pow(1 - p, 3);
      g.strokeStyle = `rgba(${c},${0.9 * (1 - p)})`;
      g.lineWidth = 2 * dpr;
      g.beginPath(); g.arc(x, y, (6 + 26 * ease) * dpr, 0, Math.PI * 2); g.stroke();
      g.fillStyle = `rgba(${c},${0.95 * (1 - p * p)})`;
      g.beginPath(); g.arc(x, y, 4.5 * dpr, 0, Math.PI * 2); g.fill();
      g.strokeStyle = `rgba(4,32,29,${0.9 * (1 - p)})`;
      g.lineWidth = 1.5 * dpr;
      g.stroke();
    }
  }
  requestAnimationFrame(drawOverlay);
}

// ---------------------------------------------------------------- view
function setView(v) {
  S.view = v;
  for (const b of $('viewSeg').children) b.classList.toggle('on', b.dataset.view === v);
  $('displaySel').classList.toggle('hidden', v !== 'display');
  if (v === 'display') loadDisplays();
  $('viewWho').classList.toggle('hidden', v !== 'window' || (!viewed() && !S.next.hwnd));
}
async function loadDisplays() {
  try {
    const ds = await window.wp.get('/api/displays');
    const sel = $('displaySel');
    sel.innerHTML = ds.map((d) => `<option value="${d.index}">Display ${d.index + 1} · ${d.size[0]}×${d.size[1]}${d.primary ? ' · primary' : ''}</option>`).join('');
    sel.value = String(Math.min(S.display, ds.length - 1));
  } catch {}
}

// -------------------------------------------------------------- engine
function renderEngine(st) {
  S.engine = st.state;
  const b = $('engineBanner');
  if (st.state === 'ready') b.classList.add('hidden');
  else {
    b.classList.remove('hidden');
    b.classList.toggle('error', st.state === 'error');
    $('engineBannerText').textContent = st.state === 'starting' ? 'Starting the engine…' : st.error || 'Engine error';
  }
  $('engineStatus').textContent = st.state === 'ready' ? 'Running on 127.0.0.1' : st.state;
  renderPresence();
}

// ------------------------------------------------------------- settings
async function openSheet() {
  $('sheet').classList.remove('hidden');
  $('sheetBackdrop').classList.remove('hidden');
  const [app, claude] = await Promise.all([window.wp.appSettings(), window.wp.claudeStatus()]);
  $('setTop').checked = app.alwaysOnTop;
  $('setTray').checked = app.closeToTray;
  $('setLogin').checked = app.openAtLogin;
  $('setForeground').checked = !!S.settings.allow_foreground;
  $('setLock').checked = !!S.settings.lock_target;
  $('mcpUrl').textContent = `http://127.0.0.1:${app.port}/mcp`;
  renderClaude(claude);
}
function closeSheet() {
  $('sheet').classList.add('hidden');
  $('sheetBackdrop').classList.add('hidden');
}
function renderClaude(c) {
  $('claudeCard').dataset.state = c.state;
  const map = {
    ok: ['Connected to Claude Code', 'New Claude sessions get WindowPilot’s tools automatically.', 'Reconnect'],
    outdated: ['Needs an update', 'Claude Code points at an older WindowPilot setup.', 'Update connection'],
    missing: ['Not connected', 'Add WindowPilot to Claude Code so every session can use it.', 'Connect to Claude Code'],
  };
  const [title, sub, btn] = map[c.state] || map.missing;
  $('claudeStatusText').textContent = title;
  $('claudeSub').textContent = sub;
  $('registerBtn').textContent = btn;
  $('registerBtn').classList.toggle('primary', c.state !== 'ok');
  $('registerBtn').classList.toggle('ghost', c.state === 'ok');
}
async function setEngineSetting(key, value) {
  try { S.settings = await window.wp.post('/api/settings', { [key]: value }); } catch {}
  $('lockToggle').checked = !!S.settings.lock_target;
  $('setLock').checked = !!S.settings.lock_target;
  $('setForeground').checked = !!S.settings.allow_foreground;
}

// ---------------------------------------------------------------- wire
function wire() {
  $('pauseBtn').addEventListener('click', () => setPaused(!S.paused));
  $('resumeBtn').addEventListener('click', () => setPaused(false));
  $('search').addEventListener('input', renderWindows);
  $('lockToggle').addEventListener('change', (e) => setEngineSetting('lock_target', e.target.checked));
  for (const b of $('viewSeg').children) b.addEventListener('click', () => setView(b.dataset.view));
  $('displaySel').addEventListener('change', (e) => { S.display = Number(e.target.value); });
  $('clearAct').addEventListener('click', () => {
    $('feed').replaceChildren();
    $('actCount').textContent = '';
    $('feedEmpty').classList.remove('hidden');
  });

  $('settingsBtn').addEventListener('click', openSheet);
  $('sheetClose').addEventListener('click', closeSheet);
  $('sheetBackdrop').addEventListener('click', closeSheet);
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') closeSheet();
    if (e.key === 'f' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); $('search').focus(); }
  });
  $('setForeground').addEventListener('change', (e) => setEngineSetting('allow_foreground', e.target.checked));
  $('setLock').addEventListener('change', (e) => setEngineSetting('lock_target', e.target.checked));
  $('setTop').addEventListener('change', (e) => window.wp.setAppSettings({ alwaysOnTop: e.target.checked }));
  $('setTray').addEventListener('change', (e) => window.wp.setAppSettings({ closeToTray: e.target.checked }));
  $('setLogin').addEventListener('change', (e) => window.wp.setAppSettings({ openAtLogin: e.target.checked }));
  $('registerBtn').addEventListener('click', async () => {
    try {
      renderClaude(await window.wp.registerClaude());
      $('claudeSub').textContent = 'Done. Start a new Claude session to pick up the tools.';
    } catch (e) {
      $('claudeSub').textContent = `Couldn’t update ~/.claude.json: ${e.message}`;
    }
  });
  const restart = async () => renderEngine(await window.wp.restartEngine());
  $('engineRestart').addEventListener('click', restart);
  $('sheetRestart').addEventListener('click', restart);
  $('engineLog').addEventListener('click', () => window.wp.openLog());
  $('sheetLog').addEventListener('click', () => window.wp.openLog());

  window.wp.onEngine(renderEngine);
  window.wp.onPaused((p) => { S.paused = p; renderPause(); });
  window.addEventListener('focus', refreshWindows);
}

async function boot() {
  wire();
  renderEngine(await window.wp.engine());
  renderPause();
  renderPilots();
  pollState();
  pollEvents();
  pollWindows();
  frameLoop();
  requestAnimationFrame(drawOverlay);
  setInterval(() => { renderPresence(); renderPilots(); }, 1000);
}

boot();
