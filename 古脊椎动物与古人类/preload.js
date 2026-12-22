const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('api', {
  openExternal: (url) => ipcRenderer.send('open-external', url),
  syncNow: () => ipcRenderer.invoke('sync-now'),
  getLiveData: () => ipcRenderer.invoke('get-live-data'),
  clearLiveData: () => ipcRenderer.invoke('clear-live-data'),
  getAutoConfig: () => ipcRenderer.invoke('get-auto-config'),
  onAutoSyncDone: (cb) => ipcRenderer.on('auto-sync-done', (_e, payload) => cb(payload))
});
