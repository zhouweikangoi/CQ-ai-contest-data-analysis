/**
 * Electron preload：向渲染进程暴露桌面桥接 API
 * - moveBy: 拖动小球时移动窗口
 * - expand / restore: 对话内全屏（窗口放大/还原）
 */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktopAPI", {
  moveBy: (dx, dy) => ipcRenderer.send("window-move-by", dx, dy),
  expand: () => ipcRenderer.send("window-expand"),
  restore: () => ipcRenderer.send("window-restore"),
});
