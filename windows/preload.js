const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('svitloAPI', {
  openDashboard: () => ipcRenderer.send('open-dashboard'),
  hideWidget: () => ipcRenderer.send('hide-widget'),
  setTrayTitle: (t) => ipcRenderer.send('tray-title', t),
});
