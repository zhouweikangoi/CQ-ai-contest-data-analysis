/**
 * Electron 桌面悬浮球 — 主进程
 *
 * - 无边框透明置顶窗口，默认屏幕右侧中间（可拖动，位置记忆）
 * - 全局快捷键 Ctrl+Alt+Space 呼出/隐藏
 * - IPC：窗口移动（拖动球）/ 放大还原（对话内全屏）
 * - 生产模式：加载打包的前端 dist，/api 请求代理到本地后端；后端未启动时自动拉起
 */
const { app, BrowserWindow, screen, globalShortcut, ipcMain, protocol, net } = require("electron");
const { spawn } = require("child_process");
const path = require("path");
const fs = require("fs");
const { pathToFileURL } = require("url");

// 窗口尺寸（小球形态时透明区域不可见，球垂直居中于窗口右侧）
const WIN_W = 440;
const WIN_H = 700;
// 全屏展开尺寸（对话内全屏查看）
const EXPAND_W = 1440;
const EXPAND_H = 900;

// 打包版（app.isPackaged=true）加载内置 dist；开发模式加载 vite dev
const isDev = !app.isPackaged;

let win = null;
// 窗口位置记忆（用户拖动后持久化）
function configPath() {
  return path.join(app.getPath("userData"), "window-config.json");
}
function loadPos() {
  try {
    const cfg = JSON.parse(fs.readFileSync(configPath(), "utf-8"));
    if (typeof cfg.x === "number" && typeof cfg.y === "number") return cfg;
  } catch { /* ignore */ }
  return null;
}
function savePos(x, y) {
  try {
    fs.writeFileSync(configPath(), JSON.stringify({ x, y }));
  } catch { /* ignore */ }
}

// 后端进程（打包后自动拉起）
let backendProc = null;

/**
 * 定位后端入口 backend/main.py
 * 打包版 asar 内不含 backend（files 仅 electron/dist/package.json），
 * 需从 app 根向上逐级查找（覆盖 win-unpacked 位于仓库内的场景），
 * 或用环境变量 SMART_QA_BACKEND 显式指定。
 */
function findBackendMain() {
  if (process.env.SMART_QA_BACKEND) {
    const p = path.join(process.env.SMART_QA_BACKEND, "main.py");
    if (fs.existsSync(p)) return p;
  }
  let dir = path.dirname(app.getAppPath()); // <app>/resources
  for (let i = 0; i < 8; i++) {
    const cand = path.join(dir, "backend", "main.py");
    if (fs.existsSync(cand)) return cand;
    const parent = path.dirname(dir);
    if (parent === dir) break;
    dir = parent;
  }
  return null;
}

function ensureBackend() {
  if (isDev) return; // 开发模式由外部启动
  // 检测 8000 端口
  const net = require("net");
  const sock = net.connect({ port: 8000, host: "127.0.0.1" });
  sock.on("connect", () => sock.destroy());
  sock.on("error", () => {
    // 未启动 → spawn 后端（要求系统装有 python + 依赖）
    const mainPy = findBackendMain();
    if (!mainPy) {
      console.warn("[backend] 未找到 backend/main.py，请手动启动后端或设置 SMART_QA_BACKEND");
      return;
    }
    backendProc = spawn("python", [mainPy], {
      cwd: path.dirname(mainPy),
      stdio: "ignore",
      detached: true,
    });
    backendProc.on("error", (err) => console.warn("[backend] spawn 失败:", err.message));
    backendProc.unref();
  });
}

function createWindow() {
  const { workArea } = screen.getPrimaryDisplay();
  const saved = loadPos();
  const x = saved ? saved.x : workArea.x + workArea.width - WIN_W - 8;
  const y = saved ? saved.y : workArea.y + Math.round((workArea.height - WIN_H) / 2);

  win = new BrowserWindow({
    width: WIN_W,
    height: WIN_H,
    x,
    y,
    frame: false, // 无边框
    transparent: true, // 透明背景（球形态只显示小球）
    alwaysOnTop: true, // 置顶
    resizable: false,
    skipTaskbar: true,
    hasShadow: false,
    webPreferences: {
      contextIsolation: true,
      nodeIntegration: false,
      preload: path.join(__dirname, "preload.cjs"),
    },
  });

  // 最高层级置顶（盖过全屏/其他置顶窗口）
  win.setAlwaysOnTop(true, "screen-saver");

  if (isDev) {
    win.loadURL("http://localhost:5173/?desktop=1").catch(() => {
      win.loadURL(
        "data:text/html;charset=utf-8," +
          encodeURIComponent(
            "<body style='font-family:Microsoft YaHei;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;color:#334155;font-size:14px'>" +
              "请先启动服务后再打开桌面助手：<br>1. 后端: cd backend && python main.py<br>2. 前端: cd frontend && npm run dev" +
              "</body>"
          )
      );
    });
  } else {
    // 生产：自定义 app:// 协议——静态文件来自 dist，/api/* 转发到本地后端
    ensureBackend();
    const distDir = path.join(__dirname, "..", "dist");
    protocol.handle("app", async (req) => {
      const url = new URL(req.url);
      // API 转发
      if (url.pathname.startsWith("/api/")) {
        const target = "http://127.0.0.1:8000" + url.pathname + url.search;
        return net.fetch(target, {
          method: req.method,
          headers: req.headers,
          body: ["POST", "PUT", "PATCH"].includes(req.method) ? await req.arrayBuffer() : undefined,
        });
      }
      // 静态文件（路径穿越防护）
      let filePath = path.join(distDir, decodeURIComponent(url.pathname));
      if (url.pathname === "/" || url.pathname === "") filePath = path.join(distDir, "index.html");
      if (!filePath.startsWith(distDir)) return new Response("forbidden", { status: 403 });
      return net.fetch(pathToFileURL(filePath).toString());
    });
    win.loadURL("app://index.html?desktop=1");
  }

  win.on("moved", () => {
    const [wx, wy] = win.getPosition();
    savePos(wx, wy);
  });
  win.on("closed", () => { win = null; app.quit(); });
}

// ── IPC：拖动移动窗口 ──
ipcMain.on("window-move-by", (_e, dx, dy) => {
  if (!win) return;
  const [wx, wy] = win.getPosition();
  win.setPosition(wx + Math.round(dx), wy + Math.round(dy));
});

// ── IPC：透明区域鼠标穿透 ──
// 渲染层检测鼠标是否在交互元素（球/面板/遮罩）上，
// 其余透明区域点击直达桌面（transparent 窗口矩形默认拦截鼠标）
// 注意：forward: true 仅 macOS 生效，Windows 穿透后窗口收不到任何
// 鼠标事件，渲染层需轮询 get-cursor-pos 判断光标是否移回交互元素
ipcMain.on("set-ignore-mouse", (_e, ignore) => {
  if (!win) return;
  win.setIgnoreMouseEvents(Boolean(ignore), { forward: true });
});

// ── IPC：查询全局光标位置（同步，供渲染层穿透恢复轮询） ──
// Windows 上穿透期间 mousemove 不转发，渲染层以固定间隔查询光标；
// 光标进入窗口矩形且命中交互元素 → 渲染层调 set-ignore-mouse(false)
ipcMain.on("get-cursor-pos", (e) => {
  try {
    const p = screen.getCursorScreenPoint();
    e.returnValue = { x: p.x, y: p.y };
  } catch {
    e.returnValue = null;
  }
});

// ── IPC：对话内全屏（放大/还原窗口） ──
// 窗口是否处于"全屏查看"放大状态（restore 后清除；呼出时兜底恢复）
let windowExpanded = false;

ipcMain.on("window-expand", () => {
  if (!win) return;
  const { workArea } = screen.getPrimaryDisplay();
  win.setBounds({
    x: workArea.x,
    y: workArea.y,
    width: workArea.width,
    height: workArea.height,
  });
  windowExpanded = true;
});
ipcMain.on("window-restore", () => {
  if (!win) return;
  const { workArea } = screen.getPrimaryDisplay();
  const saved = loadPos();
  const x = saved ? saved.x : workArea.x + workArea.width - WIN_W - 8;
  const y = saved ? saved.y : workArea.y + Math.round((workArea.height - WIN_H) / 2);
  win.setBounds({ x, y, width: WIN_W, height: WIN_H });
  windowExpanded = false;
});

// ── 全局快捷键：Ctrl+Alt+Space 呼出/隐藏 ──
function registerShortcut() {
  globalShortcut.register("Control+Alt+Space", () => {
    if (!win) return;
    if (win.isVisible()) win.hide();
    else {
      // 兜底：若残留放大状态（如渲染层 Esc 未同步），呼出时恢复小窗
      if (windowExpanded) {
        const { workArea } = screen.getPrimaryDisplay();
        const saved = loadPos();
        const x = saved ? saved.x : workArea.x + workArea.width - WIN_W - 8;
        const y = saved ? saved.y : workArea.y + Math.round((workArea.height - WIN_H) / 2);
        win.setBounds({ x, y, width: WIN_W, height: WIN_H });
        windowExpanded = false;
      }
      win.show();
      win.focus();
    }
  });
}

// 单实例锁：防止多开（多个实例并发写同一 userData 的 localStorage，
// 会导致游客会话记录互相污染/重复）
const gotLock = app.requestSingleInstanceLock();
if (!gotLock) {
  app.quit();
} else {
  app.on("second-instance", () => {
    // 已有实例运行 → 聚焦其窗口
    if (win) {
      if (!win.isVisible()) win.show();
      win.focus();
    }
  });
}

// 注册 app:// 为特权协议（支持 fetch，须在 ready 之前）
protocol.registerSchemesAsPrivileged([
  { scheme: "app", privileges: { standard: true, secure: true, supportFetchAPI: true, corsEnabled: true } },
]);

app.whenReady().then(() => {
  createWindow();
  registerShortcut();
});

app.on("will-quit", () => {
  globalShortcut.unregisterAll();
  if (backendProc) backendProc.kill();
});
app.on("window-all-closed", () => app.quit());
