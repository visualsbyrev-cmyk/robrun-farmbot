// Narrow bridge between the UI and the main process. No token, no Node APIs.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('wp', {
  get: (p) => ipcRenderer.invoke('api', 'GET', p),
  post: (p, body) => ipcRenderer.invoke('api', 'POST', p, body || {}),
  frame: (mode, index, max, pilot) => ipcRenderer.invoke('frame', mode, index, max, pilot || ''),
  icon: (exe) => ipcRenderer.invoke('icon', exe),
  engine: () => ipcRenderer.invoke('engine:get'),
  restartEngine: () => ipcRenderer.invoke('engine:restart'),
  openLog: () => ipcRenderer.invoke('engine:log'),
  appSettings: () => ipcRenderer.invoke('app:get'),
  setAppSettings: (patch) => ipcRenderer.invoke('app:set', patch),
  claudeStatus: () => ipcRenderer.invoke('claude:status'),
  registerClaude: () => ipcRenderer.invoke('claude:register'),
  onEngine: (fn) => ipcRenderer.on('engine', (_e, s) => fn(s)),
  onPaused: (fn) => ipcRenderer.on('paused', (_e, p) => fn(p)),
});
