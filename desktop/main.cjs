'use strict';

const { app, BrowserWindow, Menu, dialog, shell, ipcMain } = require('electron');
const { spawn } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');

const DEFAULT_WEB_APP = 'https://keystroke-dynamics-authentication-one.vercel.app';
const DEFAULT_BACKEND = 'https://keystroke-dynamics-authentication-wfuu.onrender.com';
const WEB_APP_URL = process.env.KD_DESKTOP_WEB_URL || DEFAULT_WEB_APP;
const ALLOWED_ORIGIN = new URL(WEB_APP_URL).origin;
let mainWindow = null;
let agentProcess = null;
let agentStatusWindow = null;
let statusFile = null;

function isAllowedAppUrl(rawUrl) {
  try {
    const candidate = new URL(rawUrl);
    return candidate.origin === ALLOWED_ORIGIN;
  } catch {
    return false;
  }
}

function openExternal(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    if (parsed.protocol === 'https:') shell.openExternal(parsed.href);
  } catch {
    // Ignore malformed or non-web links.
  }
}

function agentPaths() {
  if (app.isPackaged) {
    const folder = path.join(process.resourcesPath, 'agent');
    return {
      gui: path.join(folder, 'KD-Continuous-Authentication.exe'),
      engine: path.join(folder, 'KD-Agent-Engine.exe'),
    };
  }
  const folder = path.resolve(__dirname, '..', 'agent');
  return {
    gui: path.join(folder, 'kd_agent_gui.py'),
    engine: path.join(folder, 'kd_agent.py'),
  };
}

function launchAgent() {
  if (agentProcess && !agentProcess.killed) {
    dialog.showMessageBox(mainWindow, {
      type: 'info',
      title: 'Desktop agent',
      message: 'The desktop agent has already been launched.',
      detail: 'Use its visible control panel to check status, pause monitoring, or stop it.',
    });
    return;
  }

  const paths = agentPaths();
  if (app.isPackaged) {
    if (!fs.existsSync(paths.gui) || !fs.existsSync(paths.engine)) {
      dialog.showErrorBox(
        'Desktop agent files are missing',
        'The installer does not contain both agent executables. Rebuild the Windows package using desktop\\build_windows_desktop.bat.'
      );
      return;
    }
    agentProcess = spawn(paths.gui, [], {
      cwd: path.dirname(paths.gui),
      env: { ...process.env, KD_BACKEND_URL: process.env.KD_BACKEND_URL || DEFAULT_BACKEND, KD_AGENT_STATUS_FILE: statusFile },
      detached: true,
      stdio: 'ignore',
      windowsHide: false,
    });
  } else {
    if (!fs.existsSync(paths.gui) || !fs.existsSync(paths.engine)) {
      dialog.showErrorBox('Agent source not found', 'Expected agent/kd_agent_gui.py and agent/kd_agent.py in the project.');
      return;
    }
    // Source-mode convenience. The Windows Python Launcher must be installed.
    agentProcess = spawn('py', ['-3', paths.gui], {
      cwd: path.dirname(paths.gui),
      env: { ...process.env, KD_BACKEND_URL: process.env.KD_BACKEND_URL || DEFAULT_BACKEND, KD_AGENT_STATUS_FILE: statusFile },
      detached: true,
      stdio: 'ignore',
      windowsHide: false,
    });
  }

  agentProcess.once('exit', () => { agentProcess = null; });
  agentProcess.on('error', (error) => {
    agentProcess = null;
    dialog.showErrorBox(
      'Could not open the desktop agent',
      `${error.message}\n\nIn development mode, install Python 3 and the agent dependencies first. In the installed app, rebuild the installer so it includes both agent executables.`
    );
  });
  agentProcess.unref();
}

const STATUS_STATES = new Set([
  'not_started', 'starting', 'running', 'paused', 'offline', 'stale',
  'reauth_required', 'stopped'
]);

function readAgentStatus() {
  try {
    const raw = fs.readFileSync(statusFile, 'utf8');
    if (raw.length > 16 * 1024) throw new Error('Status file is unexpectedly large');
    const value = JSON.parse(raw);
    if (!value || typeof value !== 'object' || Array.isArray(value)) throw new Error('Invalid status payload');
    const state = STATUS_STATES.has(value.state) ? value.state : 'unknown';
    const updatedAt = Number(value.updated_at);
    const ageSeconds = Number.isFinite(updatedAt) && updatedAt > 0
      ? Math.max(0, (Date.now() / 1000) - updatedAt) : Infinity;
    if (ageSeconds > 65 && !['stopped', 'not_started'].includes(state)) {
      return { state: 'stale', connection: 'unknown', updated_at: Number.isFinite(updatedAt) ? updatedAt : null };
    }
    return {
      state,
      connection: value.connection === 'online' || value.connection === 'offline' ? value.connection : 'unknown',
      risk_level: typeof value.risk_level === 'string' ? value.risk_level.slice(0, 32) : null,
      mode: typeof value.mode === 'string' ? value.mode.slice(0, 32) : null,
      session_id: typeof value.session_id === 'string' ? value.session_id.slice(0, 128) : null,
      windows: Number.isFinite(Number(value.windows)) ? Math.max(0, Math.min(100000000, Number(value.windows))) : 0,
      updated_at: Number.isFinite(updatedAt) ? updatedAt : null
    };
  } catch {
    return { state: 'not_started', connection: 'unknown', risk_level: null, mode: null, session_id: null, windows: 0 };
  }
}

function isTrustedDashboardSender(event) {
  // The hosted dashboard and the app-owned status window are the only IPC callers.
  if (agentStatusWindow && !agentStatusWindow.isDestroyed() && event.sender === agentStatusWindow.webContents) {
    return true;
  }
  if (!mainWindow || mainWindow.isDestroyed() || event.sender !== mainWindow.webContents) {
    return false;
  }
  try {
    return new URL(event.senderFrame.url).origin === ALLOWED_ORIGIN;
  } catch {
    return false;
  }
}
function requireTrustedDashboard(event) {
  if (!isTrustedDashboardSender(event)) throw new Error('Untrusted desktop IPC sender');
}

function openAgentStatus() {
  if (agentStatusWindow && !agentStatusWindow.isDestroyed()) {
    agentStatusWindow.focus();
    return;
  }
  agentStatusWindow = new BrowserWindow({
    width: 520, height: 520, resizable: false, parent: mainWindow || undefined,
    backgroundColor: '#081426', title: 'KD Desktop Agent Status',
    webPreferences: { preload: path.join(__dirname, 'status-preload.cjs'), contextIsolation: true,
      nodeIntegration: false, sandbox: true, webSecurity: true }
  });
  agentStatusWindow.loadFile(path.join(__dirname, 'agent-status.html'));
  agentStatusWindow.on('closed', () => { agentStatusWindow = null; });
}

ipcMain.handle('kd:get-agent-status', (event) => { requireTrustedDashboard(event); return readAgentStatus(); });
ipcMain.handle('kd:open-agent', (event) => { requireTrustedDashboard(event); launchAgent(); return readAgentStatus(); });
ipcMain.handle('kd:open-agent-status', (event) => { requireTrustedDashboard(event); openAgentStatus(); return true; });

function createMenu() {
  const template = [
    {
      label: 'KD Application',
      submenu: [
        { label: 'Reload dashboard', accelerator: 'CmdOrCtrl+R', click: () => mainWindow?.webContents.reload() },
        { type: 'separator' },
        { label: 'Quit', accelerator: 'Alt+F4', click: () => app.quit() },
      ],
    },
    {
      label: 'Desktop Agent',
      submenu: [
        { label: 'Agent status and controls…', accelerator: 'CmdOrCtrl+Shift+K', click: openAgentStatus },
        { label: 'Open system-wide agent…', click: launchAgent },
        { type: 'separator' },
        {
          label: 'Privacy and setup information',
          click: () => dialog.showMessageBox(mainWindow, {
            type: 'info',
            title: 'System-wide monitoring',
            message: 'The desktop agent is separate from the dashboard window.',
            detail: 'Start it only on a computer you own or are authorized to monitor. It requires explicit consent and remains visible. Pause collection before entering passwords or other sensitive information in other applications. The agent cannot identify password fields in third-party apps. Use the agent control panel to pause or stop monitoring.',
          }),
        },
      ],
    },
    {
      label: 'Help',
      submenu: [
        { label: 'Open project website', click: () => openExternal(DEFAULT_WEB_APP) },
        { label: 'About', click: () => dialog.showMessageBox(mainWindow, {
          type: 'info',
          title: 'About KD Continuous Authentication',
          message: 'KD Continuous Authentication',
          detail: `Desktop application ${app.getVersion()}\nThe dashboard is served by the project's deployed web application. System-wide monitoring is provided by the separately controlled Python agent.`,
        }) },
      ],
    },
  ];
  Menu.setApplicationMenu(Menu.buildFromTemplate(template));
}

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1440,
    height: 940,
    minWidth: 980,
    minHeight: 680,
    show: false,
    backgroundColor: '#081426',
    autoHideMenuBar: false,
    webPreferences: {
      preload: path.join(__dirname, 'dashboard-preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: true,
      webSecurity: true,
    },
  });

  mainWindow.once('ready-to-show', () => mainWindow.show());
  mainWindow.webContents.setWindowOpenHandler(({ url }) => {
    openExternal(url);
    return { action: 'deny' };
  });
  mainWindow.webContents.on('will-navigate', (event, url) => {
    if (!isAllowedAppUrl(url)) {
      event.preventDefault();
      openExternal(url);
    }
  });
  mainWindow.on('closed', () => { mainWindow = null; });
  mainWindow.loadURL(WEB_APP_URL);
}

const hasSingleInstance = app.requestSingleInstanceLock();
if (!hasSingleInstance) {
  app.quit();
} else {
  app.on('second-instance', () => {
    if (mainWindow) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });
}

app.whenReady().then(() => {
  if (!hasSingleInstance) return;
  statusFile = path.join(app.getPath('userData'), 'agent-status.json');
  try { fs.mkdirSync(path.dirname(statusFile), { recursive: true }); } catch {}
  createMenu();
  createWindow();
  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') app.quit();
});
