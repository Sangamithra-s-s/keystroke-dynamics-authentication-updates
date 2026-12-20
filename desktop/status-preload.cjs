'use strict';

const { contextBridge, ipcRenderer } = require('electron');

// Narrow, read-only status bridge plus one explicit user-initiated launch action.
contextBridge.exposeInMainWorld('kdDesktop', Object.freeze({
  getAgentStatus: () => ipcRenderer.invoke('kd:get-agent-status'),
  openAgent: () => ipcRenderer.invoke('kd:open-agent')
}));
