/**
 * Electron preload：向渲染进程暴露桌面桥接 API
 * - moveBy: 拖动小球时移动窗口
 * - expand / restore: 对话内全屏（窗口放大/还原）
 * - setIgnoreMouseEvents: 透明区域鼠标穿透（交互元素外点击直达桌面）
 */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktopAPI", {
  moveBy: (dx, dy) => ipcRenderer.send("window-move-by", dx, dy),
  expand: () => ipcRenderer.send("window-expand"),
  restore: () => ipcRenderer.send("window-restore"),
  setIgnoreMouseEvents: (ignore) => ipcRenderer.send("set-ignore-mouse", ignore),
});
