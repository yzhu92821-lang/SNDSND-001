const { app, BrowserWindow, shell, Menu, ipcMain } = require('electron');
const path = require('path');
const fs = require('fs');
const fetcher = require('./fetcher');

// 纯文本检索界面无需硬件加速；禁用 GPU 以提升兼容性（远程桌面/虚拟机/无 GPU 环境）
app.disableHardwareAcceleration();
app.commandLine.appendSwitch('disable-gpu');
app.commandLine.appendSwitch('disable-gpu-compositing');
app.commandLine.appendSwitch('no-sandbox');
app.commandLine.appendSwitch('disable-dev-shm-usage');

let mainWindow;

// 自动定时同步配置：写入用户数据目录，便携版同样适用
const AUTO_CONFIG_FILE = path.join(fetcher.DATA_DIR, 'sync-config.json');
const DEFAULT_AUTO_CONFIG = { enabled: true, intervalHours: 6, runOnStart: true, startDelaySeconds: 15 };
let syncInProgress = false;
let autoTimer = null;

function readAutoConfig() {
  try {
    if (fs.existsSync(AUTO_CONFIG_FILE)) {
      return Object.assign({}, DEFAULT_AUTO_CONFIG, JSON.parse(fs.readFileSync(AUTO_CONFIG_FILE, 'utf8')));
    }
    fs.mkdirSync(path.dirname(AUTO_CONFIG_FILE), { recursive: true });
    fs.writeFileSync(AUTO_CONFIG_FILE, JSON.stringify(DEFAULT_AUTO_CONFIG, null, 2), 'utf8');
  } catch (e) {}
  return Object.assign({}, DEFAULT_AUTO_CONFIG);
}

async function runSync(reason) {
  if (syncInProgress) return { ok: false, error: '同步正在进行中' };
  syncInProgress = true;
  try {
    const result = await fetcher.sync();
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send('auto-sync-done', { reason, total: result.total, added: result.added });
    }
    return { ok: true, ...result };
  } catch (e) {
    return { ok: false, error: e.message || String(e) };
  } finally {
    syncInProgress = false;
  }
}

function startAutoSync() {
  const cfg = readAutoConfig();
  if (autoTimer) { clearInterval(autoTimer); autoTimer = null; }
  if (!cfg.enabled) return;
  if (cfg.runOnStart) setTimeout(() => runSync('startup'), Math.max(0, cfg.startDelaySeconds) * 1000);
  autoTimer = setInterval(() => runSync('interval'), Math.max(1, cfg.intervalHours) * 3600 * 1000);
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1240,
    height: 820,
    minWidth: 900,
    minHeight: 600,
    title: '古生物资料库 · 检索中心',
    icon: path.join(__dirname, 'assets', 'icon.ico'),
    backgroundColor: '#0f1419',
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      preload: path.join(__dirname, 'preload.js')
    }
  });

  mainWindow.loadFile(path.join(__dirname, 'index.html'));

  // 外部链接一律用系统默认浏览器打开，不在应用内导航
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    if (url.startsWith('http://') || url.startsWith('https://')) {
      shell.openExternal(url);
    }
    return { action: 'deny' };
  });

  mainWindow.on('closed', () => { mainWindow = null; });
}

// 精简应用菜单
const template = [
  {
    label: '文件',
    submenu: [
      { label: '重新载入', accelerator: 'CmdOrCtrl+R', click: () => mainWindow && mainWindow.reload() },
      { label: '打开自动同步配置', click: () => { readAutoConfig(); shell.openPath(AUTO_CONFIG_FILE); } },
      { type: 'separator' },
      { label: '退出', accelerator: 'CmdOrCtrl+Q', click: () => app.quit() }
    ]
  },
  {
    label: '视图',
    submenu: [
      { label: '放大', accelerator: 'CmdOrCtrl+Plus', role: 'zoomIn' },
      { label: '缩小', accelerator: 'CmdOrCtrl+-', role: 'zoomOut' },
      { label: '实际大小', accelerator: 'CmdOrCtrl+0', role: 'resetZoom' },
      { type: 'separator' },
      { label: '开发者工具', role: 'toggleDevTools' }
    ]
  },
  {
    label: '帮助',
    submenu: [
      { label: '关于', click: () => {
        const { dialog } = require('electron');
        dialog.showMessageBox(mainWindow, {
          type: 'info',
          title: '关于',
          message: '古生物资料库 · 本地桌面检索程序',
          detail: `版本 1.0.0\n数据快照：2026-12-18\n101 条资料 · 20 份文档 · 20 个权威站点\n同步数据目录：${fetcher.DATA_DIR}`
        });
      }}
    ]
  }
];

app.whenReady().then(() => {
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
  createWindow();
  startAutoSync();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});

// 允许渲染进程请求打开外部链接
ipcMain.on('open-external', (event, url) => {
  if (url && (url.startsWith('http://') || url.startsWith('https://'))) {
    shell.openExternal(url);
  }
});

// 联网同步：手动按钮与自动定时共用同一个入口，避免并发写文件
ipcMain.handle('sync-now', () => runSync('manual'));

// 渲染层读取自动同步配置，用于状态栏展示
ipcMain.handle('get-auto-config', () => readAutoConfig());

// 读取本地联网数据（含上次同步时间与来源状态）
ipcMain.handle('get-live-data', () => {
  return fetcher.readLive();
});

// 清空联网数据，回到内置快照
ipcMain.handle('clear-live-data', () => {
  fetcher.writeLive({ records: [], lastSync: null, sources: {} });
  return { ok: true };
});
