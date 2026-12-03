const {contextBridge,ipcRenderer} = require('electron');
contextBridge.exposeInMainWorld('grader',Object.fromEntries(['save','state','login','logout','key','run'].map(
  method => [method, data=>ipcRenderer.invoke(method,data)]
)));
