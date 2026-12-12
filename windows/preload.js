// Geeft de webinterface van de Pi door dat hij in de Windows-app draait.
"use strict";
const { contextBridge, ipcRenderer } = require("electron");

const info = ipcRenderer.sendSync("info");
contextBridge.exposeInMainWorld("IPTVDesktop", {
  id: info.id,
  name: info.name,
  version: info.version,
  setServer: (addr) => ipcRenderer.invoke("set-server", addr),
  changeServer: () => ipcRenderer.send("change-server"),
});
