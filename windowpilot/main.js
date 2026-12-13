// WindowPilot — Electron main process.
// Owns the Python engine (MCP server + control API), the tray, the panic hotkey,
// and Claude Code registration. The renderer never sees the API token.
const { app, BrowserWindow, ipcMain, Tray, Menu, globalShortcut, nativeImage, shell, Notification } = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const crypto = require('crypto');
const { spawn } = require('child_process');

const PORT = 47823;
const BASE = `http://127.0.0.1:${PORT}`;
const HOME = path.join(os.homedir(), '.windowpilot');
const TOKEN_FILE = path.join(HOME, 'token');
const APP_SETTINGS = path.join(HOME, 'app-settings.json');
const ENGINE_LOG = path.join(HOME, 'engine.log');
const PYTHON = path.join(HOME, 'venv', 'Scripts', 'python.exe');
const ENGINE = path.join(__dirname, 'engine', 'server.py');
const CLAUDE_JSON = path.join(os.homedir(), '.claude.json');
const ICON = path.join(__dirname, 'assets', 'icon.png');

if (!app.requestSingleInstanceLock()) {
  app.quit();
  process.exit(0);
}
app.setAppUserModelId('com.windowpilot.app');

let win = null;
let tray = null;
let engine = null;
let quitting = false;
let engineState = 'starting'; // starting | ready | error
let engineError = '';
let paused = false;

// ------------------------------------------------------------------ token
fs.mkdirSync(HOME, { recursive: true });
function loadToken() {
  try {
    const t = fs.readFileSync(TOKEN_FILE, 'utf8').trim();
    if (t.length >= 20) return t;
  } catch {}
  const t = crypto.randomBytes(32).toString('base64url');
  fs.writeFileSync(TOKEN_FILE, t, { mode: 0o600 });
  return t;
}
const TOKEN = loadToken();

// --------------------------------------------------------- app settings
const appDefaults = { alwaysOnTop: false, closeToTray: true, trayTipShown: false };
function readAppSettings() {
  try { return { ...appDefaults, ...JSON.parse(fs.readFileSync(APP_SETTINGS, 'utf8')) }; }
  catch { return { ...appDefaults }; }
}
function writeAppSettings(patch) {
  const s = { ...readAppSettings(), ...patch };
  fs.writeFileSync(APP_SETTINGS, JSON.stringify(s, null, 2));
  return s;
}

// --------------------------------------------------------------- engine
async function api(method, p, body) {
  const res = await fetch(BASE + p, {
    method,
    headers: { Authorization: `Bearer ${TOKEN}`, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status}`;
    try { msg = (await res.json()).error || msg; } catch {}
    throw new Error(msg);
  }
  return res.json();
}

async function healthy() {
  try { await api('GET', '/api/health'); return true; } catch { return false; }
}

function setEngine(state, error = '') {
  engineState = state;
  engineError = error;
  win?.webContents.send('engine', { state, error });
  updateTray();
}

async function startEngine() {
  if (await healthy()) { setEngine('ready'); return; } // already running (e.g. app restarted)
  if (!fs.existsSync(PYTHON)) {
    setEngine('error', `Python environment not found at ${PYTHON}. Run scripts\\install.ps1.`);
    return;
  }
  setEngine('starting');
  const log = fs.createWriteStream(ENGINE_LOG, { flags: 'a' });
  log.write(`\n=== engine start ${new Date().toISOString()} ===\n`);
  engine = spawn(PYTHON, [ENGINE, '--port', String(PORT), '--parent', String(process.pid)], {
    env: { ...process.env, WP_TOKEN: TOKEN, PYTHONUNBUFFERED: '1' },
    windowsHide: true,
  });
  engine.stdout.pipe(log);
  engine.stderr.pipe(log);
  let tail = '';
  engine.stderr.on('data', (d) => { tail = (tail + d.toString()).slice(-2000); });
  engine.on('exit', (code) => {
    engine = null;
    if (quitting) return;
    setEngine('error', `Engine stopped (code ${code}). Restarting…\n${tail.split('\n').slice(-6).join('\n')}`);
    setTimeout(startEngine, 1500);
  });
  for (let i = 0; i < 60; i++) {
    await new Promise((r) => setTimeout(r, 250));
    if (await healthy()) { setEngine('ready'); return; }
    if (!engine) return;
  }
  setEngine('error', 'Engine did not answer within 15 s. See ~/.windowpilot/engine.log');
}

// --------------------------------------------------------------- window
function createWindow() {
  const s = readAppSettings();
  win = new BrowserWindow({
    width: 1320,
    height: 840,
    minWidth: 1000,
    minHeight: 620,
    title: 'WindowPilot',
    icon: ICON,
    backgroundColor: '#0a0b0d',
    show: false,
    alwaysOnTop: s.alwaysOnTop,
    titleBarStyle: 'hidden',
    titleBarOverlay: { color: '#0a0b0d', symbolColor: '#8b93a1', height: 46 },
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      sandbox: true,
      nodeIntegration: false,
    },
  });
  win.removeMenu();
  win.loadFile(path.join(__dirname, 'renderer', 'index.html'));
  win.once('ready-to-show', () => win.show());
  win.webContents.setWindowOpenHandler(() => ({ action: 'deny' }));
  win.webContents.on('will-navigate', (e) => e.preventDefault());
  win.on('close', (e) => {
    if (quitting || !readAppSettings().closeToTray) return;
    e.preventDefault();
    win.hide();
    const st = readAppSettings();
    if (!st.trayTipShown && Notification.isSupported()) {
      new Notification({
        title: 'WindowPilot is still running',
        body: 'Claude can keep using it. Right-click the tray icon to quit.',
        icon: ICON,
      }).show();
      writeAppSettings({ trayTipShown: true });
    }
  });
}

function showWindow() {
  if (!win) return createWindow();
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

// ----------------------------------------------------------------- tray
function updateTray() {
  if (!tray) return;
  tray.setToolTip(`WindowPilot — ${paused ? 'paused' : engineState === 'ready' ? 'ready' : engineState}`);
  tray.setContextMenu(Menu.buildFromTemplate([
    { label: 'Show WindowPilot', click: showWindow },
    { label: paused ? 'Resume Claude' : 'Pause Claude  (Ctrl+Alt+End)', click: () => setPaused(!paused, 'tray') },
    { type: 'separator' },
    { label: 'Quit', click: () => { quitting = true; app.quit(); } },
  ]));
}

async function setPaused(p, source) {
  try {
    const r = await api('POST', '/api/pause', { paused: p, source });
    paused = r.paused;
  } catch {}
  win?.webContents.send('paused', paused);
  updateTray();
}

// ---------------------------------------------------- Claude registration
function claudeStatus() {
  try {
    const cfg = JSON.parse(fs.readFileSync(CLAUDE_JSON, 'utf8'));
    const e = cfg.mcpServers && cfg.mcpServers['window-pilot'];
    if (!e) return { state: 'missing' };
    if (e.type === 'http' && e.url === `${BASE}/mcp` && e.headers?.Authorization === `Bearer ${TOKEN}`) {
      return { state: 'ok' };
    }
    return { state: 'outdated' };
  } catch {
    return { state: 'missing' };
  }
}

function registerClaude() {
  let cfg = {};
  if (fs.existsSync(CLAUDE_JSON)) {
    fs.copyFileSync(CLAUDE_JSON, CLAUDE_JSON + '.bak-windowpilot');
    cfg = JSON.parse(fs.readFileSync(CLAUDE_JSON, 'utf8'));
  }
  cfg.mcpServers = cfg.mcpServers || {};
  cfg.mcpServers['window-pilot'] = {
    type: 'http',
    url: `${BASE}/mcp`,
    headers: { Authorization: `Bearer ${TOKEN}` },
  };
  const tmp = CLAUDE_JSON + '.tmp';
  fs.writeFileSync(tmp, JSON.stringify(cfg, null, 2));
  fs.renameSync(tmp, CLAUDE_JSON);
  return claudeStatus();
}

// Unpackaged, electron.exe needs the app folder as its first argument.
function loginItem(openAtLogin) {
  return app.isPackaged
    ? { openAtLogin, args: ['--hidden'] }
    : { openAtLogin, path: process.execPath, args: [app.getAppPath(), '--hidden'] };
}

// ------------------------------------------------------------------ IPC
const iconCache = new Map();

function registerIpc() {
  ipcMain.handle('api', async (_e, method, p, body) => {
    if (typeof p !== 'string' || !p.startsWith('/api/')) throw new Error('bad path');
    if (!['GET', 'POST'].includes(method)) throw new Error('bad method');
    const r = await api(method, p, body);
    if (p === '/api/state') paused = r.paused;
    if (p === '/api/pause') { paused = r.paused; updateTray(); }
    return r;
  });

  ipcMain.handle('frame', async (_e, mode, index, max, pilot) => {
    const q = new URLSearchParams({ mode, index: String(index | 0), max: String(max | 0), pilot: String(pilot || '').slice(0, 16) });
    const res = await fetch(`${BASE}/api/frame?${q}`, { headers: { Authorization: `Bearer ${TOKEN}` } });
    if (!res.ok) {
      let error = 'unavailable';
      try { error = (await res.json()).error; } catch {}
      return { error };
    }
    return {
      data: new Uint8Array(await res.arrayBuffer()),
      cw: Number(res.headers.get('x-client-w')),
      ch: Number(res.headers.get('x-client-h')),
    };
  });

  ipcMain.handle('icon', async (_e, exe) => {
    if (!exe) return null;
    if (iconCache.has(exe)) return iconCache.get(exe);
    try {
      const img = await app.getFileIcon(exe, { size: 'normal' });
      const url = img.isEmpty() ? null : img.toDataURL();
      iconCache.set(exe, url);
      return url;
    } catch {
      iconCache.set(exe, null);
      return null;
    }
  });

  ipcMain.handle('engine:get', () => ({ state: engineState, error: engineError }));
  ipcMain.handle('engine:restart', async () => {
    if (engine) { engine.removeAllListeners('exit'); engine.kill(); engine = null; }
    await startEngine();
    return { state: engineState, error: engineError };
  });
  ipcMain.handle('engine:log', () => shell.openPath(ENGINE_LOG));

  ipcMain.handle('app:get', () => {
    const s = readAppSettings();
    return { ...s, openAtLogin: app.getLoginItemSettings(loginItem(false)).openAtLogin, port: PORT, version: app.getVersion() };
  });
  ipcMain.handle('app:set', (_e, patch) => {
    const allowed = {};
    if ('alwaysOnTop' in patch) { allowed.alwaysOnTop = !!patch.alwaysOnTop; win?.setAlwaysOnTop(allowed.alwaysOnTop); }
    if ('closeToTray' in patch) allowed.closeToTray = !!patch.closeToTray;
    if ('openAtLogin' in patch) app.setLoginItemSettings(loginItem(!!patch.openAtLogin));
    writeAppSettings(allowed);
    return { ...readAppSettings(), openAtLogin: app.getLoginItemSettings(loginItem(false)).openAtLogin, port: PORT };
  });

  ipcMain.handle('claude:status', () => claudeStatus());
  ipcMain.handle('claude:register', () => registerClaude());
  ipcMain.handle('claude:config', () => JSON.stringify({
    type: 'http', url: `${BASE}/mcp`, headers: { Authorization: 'Bearer <token from ~/.windowpilot/token>' },
  }, null, 2));
}

// ------------------------------------------------------------- lifecycle
app.on('second-instance', showWindow);

app.whenReady().then(async () => {
  registerIpc();
  tray = new Tray(nativeImage.createFromPath(ICON).resize({ width: 16, height: 16 }));
  tray.on('click', showWindow);
  updateTray();

  const ok = globalShortcut.register('Control+Alt+End', () => setPaused(true, 'hotkey'));
  if (!ok) console.warn('Ctrl+Alt+End is taken by another app');

  if (!process.argv.includes('--hidden')) createWindow();
  await startEngine();
});

app.on('window-all-closed', (e) => {
  // keep running in the tray so Claude can keep using the engine
});

app.on('before-quit', () => {
  quitting = true;
  globalShortcut.unregisterAll();
  if (engine) engine.kill();
});
