'use strict';
// Download page helpers and the live demos. Without JavaScript every download link still works (they point
// at releases/latest/download/<fixed name>) and the demos show their first frame.
// From the GitHub API: the version, size and download count. Anything from the API goes in as textContent or
// a checked https://github.com/... URL, never as HTML. Any failure (offline, rate limit) hides the numbers.
// The demos are made up and sped up: the hero app replays what the real app shows while the bot farms.
(() => {
  const $ = id => document.getElementById(id);
  const REDUCE = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

  // =========================================================== GitHub release info
  const REPO = 'visualsbyrev-cmyk/robrun-farmbot';
  const API = 'https://api.github.com/repos/' + REPO;
  const DL_PREFIX = 'https://github.com/' + REPO + '/releases/download/';
  const SETUP_RE = /^RobRunFarmBot-Setup\.exe$/;
  const ZIP_RE = /^robrun-farmbot\.zip$/;
  const CACHE_KEY = 'rrfb-site-v1';
  const CACHE_MS = 15 * 60 * 1000; // GitHub allows 60 API calls an hour per visitor: don't spend them on reloads
  const show = (el, text) => { if (el) { el.textContent = text; el.hidden = false; } };

  async function getJSON(url) {
    const ctl = new AbortController();
    const t = setTimeout(() => ctl.abort(), 8000);
    try {
      const r = await fetch(url, { headers: { Accept: 'application/vnd.github+json' }, signal: ctl.signal, credentials: 'omit', referrerPolicy: 'no-referrer' });
      if (!r.ok) throw new Error('HTTP ' + r.status);
      return await r.json();
    } finally { clearTimeout(t); }
  }
  const dlUrl = u => (typeof u === 'string' && u.startsWith(DL_PREFIX) && !/[\s"'<>]/.test(u) ? u : null);
  const asset = (rel, re) => {
    const a = Array.isArray(rel && rel.assets) ? rel.assets.find(x => x && typeof x.name === 'string' && re.test(x.name) && dlUrl(x.browser_download_url)) : null;
    return a ? { name: a.name.slice(0, 120), url: a.browser_download_url, size: Number(a.size) || 0 } : null;
  };
  function readLatest(rel) {
    const setup = asset(rel, SETUP_RE);
    if (!setup) return null;
    const tag = typeof rel.tag_name === 'string' ? rel.tag_name.trim().slice(0, 32) : '';
    return { tag, setup, zip: asset(rel, ZIP_RE) };
  }
  function countDownloads(list) {
    if (!Array.isArray(list)) return null;
    let n = 0;
    for (const rel of list) {
      for (const a of (rel && Array.isArray(rel.assets) ? rel.assets : [])) {
        if (a && typeof a.name === 'string' && /\.(exe|zip)$/i.test(a.name) && Number.isFinite(a.download_count)) n += a.download_count;
      }
    }
    return n;
  }
  function cacheGet() {
    try {
      const c = JSON.parse(localStorage.getItem(CACHE_KEY) || 'null');
      return c && Date.now() - c.t < CACHE_MS && Date.now() >= c.t ? c : null;
    } catch { return null; }
  }
  function cachePut(c) {
    try { localStorage.setItem(CACHE_KEY, JSON.stringify({ ...c, t: Date.now() })); } catch { /* private mode: fine */ }
  }
  const mb = bytes => {
    const m = bytes / 1048576;
    return (m >= 10 ? Math.round(m) : Math.round(m * 10) / 10) + ' MB';
  };
  function applyLatest(L) {
    if (!L || !L.setup || !dlUrl(L.setup.url)) return;
    for (const id of ['dl', 'dl2']) { const b = $(id); if (b) b.href = L.setup.url; }
    if (L.tag) show($('fp-ver'), L.tag);
    if (L.setup.size) show($('fp-size'), mb(L.setup.size));
    show($('setup-name'), L.setup.name);
    const z = $('dl-zip');
    if (z && L.zip && dlUrl(L.zip.url)) {
      z.href = L.zip.url;
      if (L.zip.size) show($('dl-zip-size'), '(' + mb(L.zip.size) + ', then run install.bat)');
    }
  }
  function applyCount(n) {
    if (!Number.isFinite(n) || n < 1) return;
    show($('fp-count'), n.toLocaleString('en-US') + (n === 1 ? ' download' : ' downloads'));
  }
  async function release() {
    const c = cacheGet();
    if (c) { applyLatest(c.latest); applyCount(c.count); return; }
    const [latest, list] = await Promise.allSettled([getJSON(API + '/releases/latest'), getJSON(API + '/releases?per_page=100')]);
    const L = latest.status === 'fulfilled' ? readLatest(latest.value) : null;
    const n = list.status === 'fulfilled' ? countDownloads(list.value) : null;
    applyLatest(L);
    applyCount(n);
    if (L && n != null) cachePut({ latest: L, count: n });
  }

  // =========================================================== shared demo helpers
  const SVG = 'http://www.w3.org/2000/svg';
  const el = (tag, cls, parent) => { const e = document.createElement(tag); if (cls) e.className = cls; if (parent) parent.appendChild(e); return e; };
  const sv = (tag, attrs, parent) => { const e = document.createElementNS(SVG, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const pad = n => String(n).padStart(2, '0');
  const fmtTime = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, x = s % 60; return h ? `${h}h ${pad(m)}m` : `${m}:${pad(x)}`; };
  const clock = s => { const d = Math.floor(s / 60) % 1440; return pad(Math.floor(d / 60)) + ':' + pad(d % 60); };
  const money = v => '$' + Math.round(v).toLocaleString('en-US');
  const rand = (a, b) => a + Math.random() * (b - a);

  // One animation loop for every demo; each runs only while it's on screen and the tab is visible.
  const demos = [];
  function addDemo(root, step) {
    const d = { root, step, on: false };
    demos.push(d);
    if ('IntersectionObserver' in window) {
      new IntersectionObserver(es => { for (const e of es) d.on = e.isIntersecting; }, { threshold: 0.05 }).observe(root);
    } else d.on = true;
    return d;
  }
  let last = 0;
  function frame(now) {
    const dt = last ? Math.min(0.1, (now - last) / 1000) : 0;
    last = now;
    if (!document.hidden) for (const d of demos) if (d.on) d.step(dt);
    requestAnimationFrame(frame);
  }

  // =========================================================== the app (hero)
  function appDemo() {
    const root = $('app');
    if (!root) return;
    const SPEED = 72;             // demo seconds -> game seconds: 25 s here = 30 min in the game
    const GROW = 25;              // regrow, demo seconds
    const BAG = 27, MIN_FREE = 3, VALUE = 50000;
    const T0 = 23 * 3600 + 40 * 60; // the demo clock starts at 23:40
    const TABLES = [[70, 95], [155, 95], [240, 95], [70, 240], [155, 240], [240, 240]];
    const DOORWAY = [292, 165], SAFE_SPOT = [322, 166], MID = [155, 168];

    // ---- the drawn grow room
    const g = $('mapTables'), bot = $('bot'), trail = $('trail');
    const C = 2 * Math.PI * 10;
    const tables = TABLES.map(([x, y], i) => {
      const t = sv('g', { transform: `translate(${x} ${y})` }, g);
      sv('circle', { r: 36, class: 'uvglow' }, t);
      sv('rect', { x: -24, y: -15, width: 48, height: 30, rx: 5, class: 'tbl' }, t);
      sv('rect', { x: -19, y: -10, width: 38, height: 20, rx: 3, class: 'soil' }, t);
      const b = sv('g', { transform: `translate(0 ${y < 150 ? -32 : 32})` }, t);
      sv('circle', { r: 10, class: 'ring-bg' }, b);
      const ring = sv('circle', { r: 10, class: 'ring', transform: 'rotate(-90)', 'stroke-dasharray': C.toFixed(2) }, b);
      sv('circle', { r: 7, class: 'badge' }, b);
      sv('path', { d: 'M-3.2 0.2 -0.9 2.5 3.4-2.4', class: 'tick' }, b);
      sv('path', { d: 'M0-3.6V0L2.4 1.6', class: 'clock' }, b);
      return { i, x, y, node: t, ring, readyAt: 0, busy: false, stand: [x, y < 150 ? y + 34 : y - 34] };
    });

    // ---- state
    let s;
    function reset() {
      s = {
        mode: 'stopped', T: 0, startIn: 0, pos: [...MID], head: 0, path: [], act: null, timer: 0, waitMsg: false,
        harvests: 0, deposits: 0, free: 20, pending: 0, safe: 612400, earned: 0, lastH: null, safeSeen: null, feed: [], trail: [],
      };
      tables.forEach((t, k) => { t.readyAt = [2, 9, 15, 4, 21, 12][k] * GROW / 25; t.busy = false; });
    }
    const gameNow = () => T0 + s.T * SPEED;
    function log(text, kind) {
      if (s.feed[0] && s.feed[0].text === text) return;
      s.feed.unshift({ t: clock(gameNow()), text, kind: kind || '' });
      s.feed.length = Math.min(s.feed.length, 12);
      feedDirty = true;
    }
    function go(points, then) { s.path = points.map(p => [...p]); s.act = then; s.mode = 'farming'; }
    function nextReady() { return tables.filter(t => !t.busy && t.readyAt <= s.T); }
    function decide() {
      if (s.free < MIN_FREE || (!nextReady().length && s.pending >= 3 && s.pos[0] < 280)) { // banks while waiting
        log('Going to the safe', 'info');
        go([DOORWAY, SAFE_SPOT], 'deposit');
        return;
      }
      const ready = nextReady();
      const back = s.pos[0] > 280 ? [DOORWAY] : [];
      if (ready.length) {
        const from = back.length ? DOORWAY : s.pos;
        ready.sort((a, b) => Math.hypot(a.stand[0] - from[0], a.stand[1] - from[1]) - Math.hypot(b.stand[0] - from[0], b.stand[1] - from[1]));
        const t = ready[0];
        t.busy = true;
        log('Walking to a ready table', 'info');
        go([...back, t.stand], { harvest: t });
        return;
      }
      if (!s.waitMsg) {
        const next = Math.min(...tables.map(t => t.readyAt)) - s.T;
        log(`Nothing ready, waiting ${Math.max(1, Math.round(next * SPEED / 60))} min`, 'idle');
        s.waitMsg = true;
        go([...back, MID], 'wait');
      }
    }
    function arrive(act) {
      if (act === 'deposit') { s.act = { depositing: 1.6 }; return; }
      if (act === 'wait') { s.act = 'waiting'; return; }
      if (act && act.harvest) { s.act = { harvesting: act.harvest, left: 1.4 }; const t = act.harvest; s.head = Math.atan2(t.y - s.pos[1], t.x - s.pos[0]); }
    }
    function step(dt) {
      if (s.mode === 'stopped' || s.mode === 'paused') return;
      if (s.mode === 'starting') {
        s.startIn -= dt;
        if (s.startIn <= 0) { s.mode = 'farming'; log('Found the ROB RUN window', 'good'); }
        render();
        return;
      }
      s.T += dt;
      // walking
      if (s.path.length) {
        const [tx, ty] = s.path[0];
        const dx = tx - s.pos[0], dy = ty - s.pos[1], d = Math.hypot(dx, dy), v = 150 * dt;
        if (d > 0.5) s.head = Math.atan2(dy, dx);
        if (d <= v) { s.pos = [tx, ty]; s.path.shift(); if (!s.path.length) arrive(s.act); }
        else { s.pos[0] += dx / d * v; s.pos[1] += dy / d * v; }
        s.trail.push([s.pos[0], s.pos[1]]);
        if (s.trail.length > 90) s.trail.shift();
      } else if (s.act && s.act.harvesting) {
        s.act.left -= dt;
        if (s.act.left <= 0) {
          const t = s.act.harvesting;
          t.busy = false;
          t.readyAt = s.T + GROW * rand(0.98, 1.03);
          s.harvests++; s.free--; s.pending++; s.earned += VALUE; s.lastH = clock(gameNow()); s.waitMsg = false;
          popTile('aTH');
          log(`Harvested a table  (${s.harvests} so far)`, 'good');
          if (s.harvests % 5 === 0) log(`Bag checked: ${s.free} slots free`, 'info');
          s.act = null;
          decide();
        }
      } else if (s.act && s.act.depositing) {
        s.act.depositing -= dt;
        if (s.act.depositing <= 0) {
          s.safe += s.pending * VALUE; s.pending = 0; s.free = BAG; s.deposits++; s.safeSeen = clock(gameNow());
          popTile('aTD');
          log('Deposited the weed into the safe', 'good');
          s.act = null; s.waitMsg = false;
          decide();
        }
      } else if (s.act === 'waiting') {
        if (nextReady().length) { s.act = null; decide(); }
      } else decide();
      render();
    }

    // ---- drawing
    let feedDirty = true;
    const popTile = id => { const t = $(id); t.classList.remove('pop'); void t.offsetWidth; t.classList.add('pop'); };
    const ST = {
      stopped: { word: 'Stopped', chip: ['dim', 'Stopped'], mini: 'stopped', dot: '' },
      starting: { word: 'Starting', chip: ['or', 'Starting'], mini: 'starting', dot: 'wait' },
      farming: { word: 'Farming', chip: ['', 'Running'], mini: 'farming', dot: 'on' },
      paused: { word: 'Paused', chip: ['or', 'Paused'], mini: 'paused', dot: 'wait' },
    };
    function render() {
      const st = s.mode, i = ST[st], running = st !== 'stopped';
      $('aState').textContent = i.word;
      $('aState').className = 'a-tbig ' + (st === 'farming' || st === 'starting' ? 'run' : st === 'paused' ? 'pause' : '');
      $('aBar').className = 'a-hbar ' + (st === 'farming' || st === 'starting' ? 'run' : st === 'paused' ? 'pause' : '');
      $('aChip').className = 'a-chip ' + i.chip[0]; $('aChip').textContent = i.chip[1];
      $('aDot').className = 'a-dot ' + i.dot;
      $('aMini').textContent = 'Farm bot · ' + i.mini + (running ? ` · ${s.harvests} harvests` : '');
      $('aDoing').textContent = st === 'stopped' ? (s.harvests ? `Last session: ${s.harvests} harvests, ${s.deposits} deposits.` : 'Ready when you are.')
        : st === 'starting' ? 'Connecting to the game…' : st === 'paused' ? 'Paused. Press Resume to carry on.'
          : (s.feed[0] ? s.feed[0].text : 'Getting going…');
      const bits = [];
      if (s.lastH) bits.push(`Last harvest at ${s.lastH}`);
      if (running && st !== 'starting') {
        const next = Math.min(...tables.map(t => (t.busy ? Infinity : t.readyAt))) - s.T;
        if (Number.isFinite(next)) bits.push(next <= 0 ? 'a table is due now' : `next table due in ${fmtTime(next * SPEED)}`);
      }
      if (s.T * SPEED > 900) bits.push(`${(s.harvests / (s.T * SPEED / 3600)).toFixed(1)} harvests/hour`);
      $('aLastH').textContent = bits.join(' · ') || ' ';
      $('aVH').textContent = s.harvests;
      $('aVD').textContent = s.deposits;
      $('aVB').textContent = '';
      $('aVB').append(String(s.free));
      const sm = el('small'); sm.textContent = ' / ' + BAG; $('aVB').append(sm);
      $('aVT').textContent = fmtTime(s.T * SPEED);
      $('aSafe').textContent = money(s.safe);
      $('aSafeSeen').textContent = s.safeSeen ? `seen ${s.safeSeen}` : 'not opened yet';
      $('aEarned').textContent = money(s.earned);
      $('aStart').disabled = running;
      $('aPause').disabled = !running || st === 'starting';
      $('aStop').disabled = !running;
      $('aPause').textContent = st === 'paused' ? 'Resume' : 'Pause';
      $('aPause').className = 'a-btn' + (st === 'paused' ? ' lime' : '');
      $('aLive').classList.toggle('show', st === 'farming');
      if (feedDirty) {
        feedDirty = false;
        const f = $('aFeed');
        f.textContent = '';
        if (!s.feed.length) { const li = el('li', 'none', f); li.textContent = 'Nothing yet.'; }
        for (const e of s.feed) {
          const li = el('li', e.kind, f);
          const t = el('span', 't', li); t.textContent = e.t;
          const x = el('span', '', li); x.textContent = e.text;
        }
      }
      // the room
      for (const t of tables) {
        const p = t.busy && s.act && s.act.harvesting === t ? 1 : Math.max(0, Math.min(1, 1 - (t.readyAt - s.T) / GROW));
        t.ring.setAttribute('stroke-dashoffset', (C * (1 - p)).toFixed(2));
        t.node.setAttribute('class', s.act && s.act.harvesting === t ? 'busy' : t.readyAt <= s.T ? 'ready' : '');
      }
      bot.setAttribute('transform', `translate(${s.pos[0].toFixed(1)} ${s.pos[1].toFixed(1)}) rotate(${(s.head * 180 / Math.PI).toFixed(1)})`);
      bot.setAttribute('class', s.act && s.act.harvesting ? 'harvesting' : '');
      trail.setAttribute('d', s.trail.length > 1 ? 'M' + s.trail.map(p => p[0].toFixed(1) + ' ' + p[1].toFixed(1)).join('L') : '');
    }

    // ---- its buttons and tabs work
    $('aStart').onclick = () => { reset(); s.mode = 'starting'; s.startIn = 1.2; feedDirty = true; render(); };
    $('aPause').onclick = () => { if (s.mode === 'paused') { s.mode = 'farming'; } else if (s.mode === 'farming') { s.mode = 'paused'; } render(); };
    $('aStop').onclick = () => { s.mode = 'stopped'; s.path = []; s.act = null; tables.forEach(t => { t.busy = false; }); render(); };
    root.querySelectorAll('[data-atab]').forEach(b => b.onclick = () => {
      root.querySelectorAll('[data-atab]').forEach(x => x.setAttribute('aria-selected', String(x === b)));
      root.querySelectorAll('[data-apane]').forEach(p => { p.hidden = p.dataset.apane !== b.dataset.atab; });
    });

    reset();
    if (REDUCE) { // a still picture of it mid-run
      s.mode = 'farming';
      for (let k = 0; k < 900; k++) step(1 / 15);
      render();
      return;
    }
    s.mode = 'starting'; s.startIn = 0.8;
    render();
    addDemo(root, step);
  }

  // =========================================================== timetable widget
  function timetableDemo() {
    const ul = $('tt');
    if (!ul) return;
    const SPEED = 90, GROW = 20;
    const rows = [0, 1, 2, 3, 4, 5].map(i => {
      const li = el('li', '', ul);
      const nm = el('span', 'nm', li); nm.textContent = 'Table ' + (i + 1);
      const gb = el('span', 'gb', li); const bar = el('i', '', gb);
      const tm = el('span', 'tm', li);
      return { li, bar, tm, readyAt: [3, 7, 11, 14.5, 17, 19.5][i] * GROW / 20 - 1, busy: 0 };
    });
    let T = 0, walking = null, walkLeft = 0;
    const note = $('ttNote');
    function step(dt) {
      T += dt;
      if (walking) {
        walkLeft -= dt;
        if (walkLeft <= 0) {
          if (!walking.busy) { walking.busy = 1.6; walkLeft = 1.6; }
          else { walking.busy = 0; walking.readyAt = T + GROW; walking = null; }
        }
      } else {
        const ready = rows.filter(r => r.readyAt <= T).sort((a, b) => a.readyAt - b.readyAt)[0];
        if (ready) { walking = ready; walkLeft = 1.0; }
      }
      for (const [k, r] of rows.entries()) {
        const left = r.readyAt - T;
        const p = r.busy ? 1 : Math.max(0, Math.min(1, 1 - left / GROW));
        r.bar.style.width = (p * 100).toFixed(1) + '%';
        r.li.className = r.busy ? 'busy' : left <= 0 ? 'ready' : '';
        r.tm.textContent = r.busy ? 'Harvest' : left <= 0 ? 'Ready' : fmtTime(left * SPEED);
        if (walking === r) note.textContent = r.busy ? `Harvesting table ${k + 1}` : `Table ${k + 1} is ready: walking straight there`;
      }
      if (!walking) {
        const nx = rows.reduce((a, b) => (b.readyAt < a.readyAt ? b : a));
        note.textContent = `Next: table ${rows.indexOf(nx) + 1} in ${fmtTime((nx.readyAt - T) * SPEED)}`;
      }
    }
    step(0);
    if (REDUCE) { for (let k = 0; k < 60; k++) step(0.1); return; }
    addDemo(ul.closest('.wid'), step);
  }

  // =========================================================== door route widget
  function routeDemo() {
    const route = $('route');
    if (!route) return;
    const botEl = $('rBot'), fill = $('rFill'), note = $('rNote'), pr = $('prompt'), pBtn = $('pBtn');
    const doors = [...route.querySelectorAll('.r-door')];
    const xOf = node => { const a = route.getBoundingClientRect(), b = node.getBoundingClientRect(); return b.left + b.width / 2 - a.left; };
    const ends = () => [xOf(route.querySelector('.r-stop.room')), xOf(route.querySelector('.r-stop.safes'))];
    // a script of steps: [seconds, what to do]
    function script() {
      const out = [];
      const say = (t, s, f) => out.push([t, () => { if (s) note.textContent = s; if (f) f(); }]);
      const move = (t, x, s) => out.push([t, () => { setBot(x()); if (s) note.textContent = s; }]);
      const prompt = (on, btn) => { pr.classList.toggle('on', on); pr.classList.toggle('close', btn === 'Close'); pBtn.textContent = btn || 'Open'; };
      const cross = (k, back) => {
        const d = doors[k], dir = back ? -1 : 1;
        move(1.1, () => xOf(d) - 16 * dir, 'At the door. The prompt says Open');
        say(0.5, null, () => prompt(true, 'Open'));
        say(0.8, 'Pressed E: door open', () => { d.className = 'r-door open'; prompt(true, 'Close'); });
        move(0.8, () => xOf(d) + 18 * dir, 'Through. Closing it behind me');
        say(0.7, 'Pressed E: checking it shut…', () => prompt(true, 'Close'));
        say(0.9, 'Shut ✓  The prompt says Open again', () => { d.className = 'r-door shut'; prompt(true, 'Open'); });
        say(0.6, null, () => prompt(false));
      };
      say(0.2, 'Bag full: taking it to the house', () => { doors.forEach(d => { d.className = 'r-door'; }); setBot(ends()[0]); prompt(false); });
      say(1.0);
      cross(0); move(1.1, () => (xOf(doors[0]) + xOf(doors[1])) / 2, 'Across the yard');
      cross(1); cross(2);
      move(1.0, () => ends()[1], 'At the first safe');
      say(1.2, '"Cannot perform action": that safe is full');
      say(1.4, 'Next safe: deposited 14 stacks of weed');
      say(0.8, 'Heading back to farm');
      cross(2, true); cross(1, true); cross(0, true);
      move(1.0, () => ends()[0], 'Back farming. Doors left open: 0');
      say(2.6);
      return out;
    }
    function setBot(x) {
      const b = ends()[1];
      botEl.style.left = x.toFixed(1) + 'px';
      fill.style.width = Math.max(0, Math.min(b, x) - 18).toFixed(1) + 'px'; // the track starts 18px in
    }
    let steps = script(), k = 0, left = 0;
    function step(dt) {
      left -= dt;
      while (left <= 0) {
        if (k >= steps.length) { steps = script(); k = 0; }
        const [t, f] = steps[k++];
        f();
        left += t;
      }
    }
    if (REDUCE) { // a still: the first door just checked shut
      doors[0].className = 'r-door shut';
      setBot(xOf(doors[0]) + 18);
      note.textContent = 'Shut ✓  Every door is checked on screen';
      return;
    }
    setBot(ends()[0]);
    addDemo(route.closest('.wid'), step);
    window.addEventListener('resize', () => { left = 0; });
  }

  // =========================================================== bag -> safe widget
  function depositDemo() {
    const bagEl = $('bag'), vaultEl = $('vault');
    if (!bagEl || !vaultEl) return;
    const vaultName = vaultEl.previousElementSibling, note = $('dNote');
    const N = 12;
    const bagCells = [...Array(N)].map(() => el('span', 'cell', bagEl));
    const vaultCells = [...Array(N)].map(() => el('span', 'cell', vaultEl));
    const put = (cell, item) => {
      cell.textContent = '';
      cell.className = 'cell' + (item === 'weed' ? ' weed' : '');
      if (!item) return;
      const im = el('img', '', cell);
      im.src = 'img/icons/' + (item === 'weed' ? 'bush' : item) + '.webp';
      im.alt = '';
      if (item === 'weed') { const b = el('b', '', cell); b.textContent = '10'; }
    };
    const flash = (cell, cls) => { cell.classList.add(cls); };
    let bag, vault, steps, k, left;
    function setup() {
      bag = ['weed', 'weed', 'cash', 'weed', 'weed', 'weed', 'deposit_box', 'weed', 'weed', 'weed', null, null];
      vault = ['safe', 'cash', 'deposit_box', 'cash', 'safe', 'cash', 'deposit_box', 'cash', null, null, null, null];
      bag.forEach((it, i) => put(bagCells[i], it));
      vault.forEach((it, i) => put(vaultCells[i], it));
      vaultName.textContent = 'Large safe';
      note.textContent = 'Moving the weed, one stack at a time';
      steps = [];
      const say = (t, s, f) => steps.push([t, () => { if (s) note.textContent = s; if (f) f(); }]);
      const moveOne = () => { // which cells: decided when it runs, after the moves before it
        let b = -1, v = -1;
        say(0.45, null, () => { b = bag.indexOf('weed'); v = vault.indexOf(null); if (b >= 0 && v >= 0) flash(bagCells[b], 'hot'); });
        say(0.5, null, () => {
          if (b < 0 || v < 0) return;
          bag[b] = null; vault[v] = 'weed'; put(bagCells[b], null); put(vaultCells[v], 'weed'); flash(vaultCells[v], 'hot');
        });
        say(0.05, null, () => { if (v >= 0) vaultCells[v].classList.remove('hot'); });
      };
      say(0.8);
      for (let n = 0; n < 4; n++) moveOne();
      // safe full: the game swaps one of the safe's items into the bag
      say(0.6, 'Safe full. The game swapped one of its items into your bag!', () => {
        const b = bag.indexOf('weed');
        bag[b] = 'deposit_box'; vault[2] = 'weed';
        put(bagCells[b], 'deposit_box'); flash(bagCells[b], 'bad');
        put(vaultCells[2], 'weed'); flash(vaultCells[2], 'bad');
        steps.swapAt = b;
      });
      say(1.6, null);
      say(1.4, 'Put it back: weed out, their item in', () => {
        const b = steps.swapAt;
        bag[b] = 'weed'; vault[2] = 'deposit_box';
        put(bagCells[b], 'weed'); flash(bagCells[b], 'fix');
        put(vaultCells[2], 'deposit_box'); flash(vaultCells[2], 'fix');
      });
      say(1.3, 'This safe is full: on to the next one');
      say(0.7, null, () => {
        vaultName.textContent = 'Large safe 2';
        vault = [...Array(N)].map((_, i) => (i < 3 ? 'cash' : null));
        vault.forEach((it, i) => put(vaultCells[i], it));
        note.textContent = 'Next safe: moving the rest';
      });
      for (let n = 0; n < 3; n++) moveOne();
      say(2.6, 'Done. Only weed went in, nothing of theirs came out');
      k = 0; left = 0;
    }
    function step(dt) {
      left -= dt;
      while (left <= 0) {
        if (k >= steps.length) setup();
        const [t, f] = steps[k++];
        f();
        left += t;
      }
    }
    setup();
    if (REDUCE) return;
    addDemo(bagEl.closest('.wid'), step);
  }

  const start = () => {
    appDemo(); timetableDemo(); routeDemo(); depositDemo();
    if (!REDUCE) requestAnimationFrame(frame);
    release().catch(() => { /* keep the fallback links */ });
  };
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start); else start();
})();
