'use strict';

const { contextBridge, ipcRenderer } = require('electron');

contextBridge.exposeInMainWorld('voyanSetup', {
  init: () => ipcRenderer.invoke('setup:init-state'),
  test: (storage) => ipcRenderer.invoke('setup:test', storage),
  connect: (storage) => ipcRenderer.invoke('setup:connect', storage),
  quit: () => ipcRenderer.invoke('setup:quit'),
});
