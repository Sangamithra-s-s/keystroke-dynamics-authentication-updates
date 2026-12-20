'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Narrow dashboard bridge: read operational status and open the local status panel.
// No filesystem, process, shell, or raw keyboard-event access is exposed to the web UI.
contextBridge.exposeInMainWorld('kdDesktop', Object.freeze({
  getAgentStatus: () => ipcRenderer.invoke('kd:get-agent-status'),
  openAgentStatus: () => ipcRenderer.invoke('kd:open-agent-status')
}));
