// Міст між рендерером (дашборд, sandbox увімкнено) і головним процесом:
// лише вузький API оновлення з GitHub — жодного доступу до Node/fs/процесів.
// Дашборд у звичайному браузері цього API не має (window.svitloUpdate
// відсутній), тому ретро-сповіщення про нову версію там просто не з'являється.
const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('svitloUpdate', {
  // Поточний стан оновлення (main.js тримає його й після перезавантаження
  // сторінки дашборду, тож банер не губиться при навігації/перезапуску вікна).
  getState: () => ipcRenderer.invoke('update:get-state'),
  // Ручна перевірка на GitHub (кнопка/трей): стан прилетить через onState.
  check: () => ipcRenderer.invoke('update:check'),
  // Завантажити інсталятор і встановити (з ретро-екраном прогресу в дашборді).
  install: () => ipcRenderer.invoke('update:install'),
  // Файли оновлення готові: замінити їх і перезавантажити додаток кнопкою на банері.
  restart: () => ipcRenderer.invoke('update:restart'),
  // «Пізніше»: запам'ятати версію, щоб тихо не нагадувати про неї знову.
  dismiss: (version) => ipcRenderer.invoke('update:dismiss', version),
  openReleases: () => ipcRenderer.invoke('update:open-releases'),
  openFolder: () => ipcRenderer.invoke('update:open-folder'),
  onState: (callback) => {
    const handler = (_event, state) => {
      try { callback(state); } catch {}
    };
    ipcRenderer.on('update:state', handler);
    return () => ipcRenderer.removeListener('update:state', handler);
  },
});

// LAN-оновлення файлів (Mac ↔ Windows по локальній мережі): після sync
// серверних файлів дашборд просить головний процес перезапустити Python-
// сервер (і перечитати сторінку), щоб новий код підхопився без ручного
// перезапуску застосунку. Той самий міст є у Swift (window.svitloLan).
contextBridge.exposeInMainWorld('svitloLan', {
  restartServer: () => ipcRenderer.invoke('lan:restart-server'),
  relaunch: () => ipcRenderer.invoke('app:relaunch'),
});
