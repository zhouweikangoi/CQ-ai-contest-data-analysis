/**
 * Electron preload：向渲染进程暴露桌面桥接 API
 * - moveBy: 移动窗口（旧方案保留）
 * - dragStart / dragEnd: 主进程拖动（渲染层只发开始/结束，主进程轮询光标移窗）
 * - expand / restore: 对话内全屏（窗口放大/还原）
 * - panelOpen / panelClose: 面板形态切换（球形态 440×120 ↔ 面板形态 440×700）
 * - setIgnoreMouseEvents: 透明区域鼠标穿透（交互元素外点击直达桌面）
 * - getCursorPos: 查询全局光标位置（Windows 穿透恢复轮询）
 */
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("desktopAPI", {
  moveBy: (dx, dy) => ipcRenderer.send("window-move-by", dx, dy),
  dragStart: (x, y) => ipcRenderer.send("drag-start", x, y),
  dragEnd: () => ipcRenderer.send("drag-end"),
  expand: () => ipcRenderer.send("window-expand"),
  restore: () => ipcRenderer.send("window-restore"),
  panelOpen: () => ipcRenderer.send("window-panel-open"),
  panelClose: () => ipcRenderer.send("window-panel-close"),
  openWeb: () => ipcRenderer.send("open-web"),
  setIgnoreMouseEvents: (ignore) => ipcRenderer.send("set-ignore-mouse", ignore),
  getCursorPos: () => {
    const p = ipcRenderer.sendSync("get-cursor-pos");
    return p && typeof p.x === "number" && typeof p.y === "number" ? p : null;
  },
});
