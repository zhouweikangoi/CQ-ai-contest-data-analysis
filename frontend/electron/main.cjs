/**
 * Electron 桌面悬浮球 — 主进程
 *
 * - 无边框透明置顶窗口，默认屏幕右侧中间（可拖动，位置记忆）
 * - 全局快捷键 Ctrl+Alt+Space 呼出/隐藏
 * - IPC：窗口移动（拖动球）/ 放大还原（对话内全屏）
 * - 生产模式：加载打包的前端 dist，/api 请求代理到本地后端；后端未启动时自动拉起
 */
const { app, BrowserWindow, screen, globalShortcut, ipcMain, protocol, net, shell, Tray, Menu, nativeImage } = require("electron");
const { spawn, execSync } = require("child_process");
const path = require("path");
const fs = require("fs");
const { pathToFileURL } = require("url");

// 托盘图标（32x32 紫色渐变圆，与悬浮球视觉一致，base64 内嵌免外部资源）
const TRAY_ICON_B64 = [
  "iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAYAAABzenr0AAABCElEQVR4nOVXUQrCMAxN0v56RpWB",
  "v+Kv6BFEPICHlPkfqTDnapuutV3RBQIrTfLekpC22GxuUFM0MfwkARb2MI4AZAH12WGuDPBIcJef",
  "SEKrMsCuGE4imhiD4OfrYusy2DXtJZLIBxiZHnAod98+8I6Yxx9CcV9KDODTkwDeibGRYoRUqwx1",
  "D/SRWAqyGPH7er8O19jYJPx5j0OMIOlhdfeSMHsh/5Dicdna6ZlK0B5EU58Kz17QkQ30j6ch4Mwz",
  "oOriQ/0MUP+NleYAwrxLoIbrqcqAUgawMAlMvRUXEe1pwlJZwJhBhJlJ+G7FMMbpGyLyu4DGB0kh",
  "ke1lBFawfG9DlXYcZxufDyOYhNiVxuvnAAAAAElFTkSuQmCC",
].join("");

// 窗口尺寸：双形态设计
// - 球形态 BALL_H：仅悬浮球（球垂直居中），小窗口 → 垂直拖动空间大
// - 面板形态 PANEL_H：点击球打开的面板占满窗口
// 球固定在窗口垂直中间（top: 50%）：120 高窗口球在 y=60，700 高窗口球在
// y=350 → 形态切换时窗口 y 偏移 (PANEL_H-BALL_H)/2 = 290 保持球屏幕位置不变
const WIN_W = 440;
const BALL_H = 120;
const PANEL_H = 700;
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

// 边界保护：窗口至少 60px 留在主屏幕工作区内，防止飞出屏幕后无法找回
// winH 参数化：球形态（120）与面板形态（700）的可达 y 范围不同
function clampToScreen(x, y, winH = PANEL_H) {
  const { workArea } = screen.getPrimaryDisplay();
  return {
    x: Math.max(workArea.x - WIN_W + 60, Math.min(workArea.x + workArea.width - 60, x)),
    y: Math.max(workArea.y, Math.min(workArea.y + workArea.height - winH, y)),
  };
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

/** 单次探测后端健康接口。 */
async function backendAlive(timeoutMs = 2500) {
  try {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), timeoutMs);
    const res = await net.fetch("http://127.0.0.1:8000/api/health", { signal: ctrl.signal });
    clearTimeout(timer);
    return res.ok;
  } catch {
    return false;
  }
}

/**
 * 等待后端可用；超时后不再让界面空转，改为显示明确的启动指引页。
 * 后端由 ensureBackend() 拉起时需要数秒才监听端口，因此这里轮询而不是只探一次。
 */
async function waitBackendOrHint(win, maxMs = 25000, stepMs = 1500) {
  const deadline = Date.now() + maxMs;
  while (Date.now() < deadline) {
    if (await backendAlive()) return true;
    if (win.isDestroyed()) return false;
    await new Promise((r) => setTimeout(r, stepMs));
  }
  if (!win.isDestroyed()) {
    console.warn("[backend] 25 秒内未就绪，显示启动指引页");
    win.loadURL("app://backend-offline.html").catch(() => {});
  }
  return false;
}

function createWindow() {
  const { workArea } = screen.getPrimaryDisplay();
  const saved = loadPos();
  // 越界修正：旧版本 bug 可能把窗口位置保存到屏幕外（球不可见），强制拉回
  // 启动为球形态（BALL_H 高）
  const { x, y } = clampToScreen(
    saved ? saved.x : workArea.x + workArea.width - WIN_W - 8,
    saved ? saved.y : workArea.y + Math.round((workArea.height - BALL_H) / 2),
    BALL_H
  );

  win = new BrowserWindow({
    width: WIN_W,
    height: BALL_H,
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
      // app:// 是标准协议，app://xxx.html 会把 xxx.html 解析成 host、pathname 变成 ""，
      // 这里统一还原为路径，否则 app://backend-offline.html 会被映射到 index.html
      let pathname = url.pathname;
      if (url.hostname && (pathname === "/" || pathname === "")) pathname = "/" + url.hostname;
      // API 转发
      if (pathname.startsWith("/api/")) {
        const target = "http://127.0.0.1:8000" + pathname + url.search;
        return net.fetch(target, {
          method: req.method,
          headers: req.headers,
          body: ["POST", "PUT", "PATCH"].includes(req.method) ? await req.arrayBuffer() : undefined,
        });
      }
      // 静态文件（路径穿越防护）
      let filePath = path.join(distDir, decodeURIComponent(pathname));
      if (pathname === "/" || pathname === "") filePath = path.join(distDir, "index.html");
      if (!filePath.startsWith(distDir)) return new Response("forbidden", { status: 403 });
      return net.fetch(pathToFileURL(filePath).toString());
    });
    win.loadURL("app://index.html?desktop=1");
    // 后端若始终起不来，界面会一直空转 —— 改为显示明确的启动指引页
    waitBackendOrHint(win);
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
  // 边界保护：防止拖动把窗口带出屏幕后无法找回（悬浮球消失）
  const { x, y } = clampToScreen(wx + Math.round(dx), wy + Math.round(dy), BALL_H);
  // 用 setBounds 而非 setPosition：非整数 DPI（如 140% 缩放）下 setPosition
  // 会让透明无边框窗口尺寸逐次漂移（高度每步 +1px），setBounds 同时校准尺寸
  win.setBounds({ x, y, width: WIN_W, height: BALL_H });
});

// ── IPC：主进程拖动（drag-start/drag-end） ──
// 渲染层 pointerdown 通知开始，主进程每 16ms 轮询全局光标位置增量移动窗口。
// 相比渲染层事件驱动（pointermove + rAF + sendSync）：
// - 不依赖 pointermove 事件流 → 高频移动时事件被 Chromium 合并/丢弃也不丢步
// - 不依赖渲染进程 rAF（透明/穿透窗口可能被节流）与 sendSync（阻塞渲染线程）
// - 坐标全程主进程（getCursorScreenPoint 与 setPosition 同单位），无换算竞态
let dragState = null; // { timer, lastX, lastY }
ipcMain.on("drag-start", (_e, startX, startY) => {
  if (!win) return;
  if (dragState) clearInterval(dragState.timer);
  dragState = {
    lastX: startX, lastY: startY,
    timer: setInterval(() => {
      if (!dragState || !win) return;
      const p = screen.getCursorScreenPoint();
      const dx = p.x - dragState.lastX;
      const dy = p.y - dragState.lastY;
      dragState.lastX = p.x;
      dragState.lastY = p.y;
      if (dx === 0 && dy === 0) return;
      const [wx, wy] = win.getPosition();
      const { x, y } = clampToScreen(wx + Math.round(dx), wy + Math.round(dy), BALL_H);
      // setBounds（含尺寸）：防非整数 DPI 下 setPosition 的窗口尺寸漂移
      win.setBounds({ x, y, width: WIN_W, height: BALL_H });
    }, 16),
  };
});
ipcMain.on("drag-end", () => {
  if (dragState) {
    clearInterval(dragState.timer);
    dragState = null;
  }
});

// ── IPC：在系统浏览器打开网页版（后端 8000 托管前端产物） ──
ipcMain.on("open-web", () => {
  shell.openExternal("http://127.0.0.1:8000").catch(() => {});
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
// 注：getCursorScreenPoint() 返回 CSS 像素（与 window.screenX 同单位），
// 渲染层直接相减即为窗口内坐标，无需按 devicePixelRatio 换算
ipcMain.on("get-cursor-pos", (e) => {
  try {
    const p = screen.getCursorScreenPoint();
    e.returnValue = { x: p.x, y: p.y };
  } catch {
    e.returnValue = null;
  }
});

// ── IPC：面板形态切换（球形态 440×120 ↔ 面板形态 440×700） ──
// 球固定在窗口垂直中间（top: 50%）：120 高窗口球在 y=60，700 高窗口球在
// y=350 → 切换时窗口 y 偏移 (PANEL_H-BALL_H)/2 = 290，保持球屏幕位置基本
// 不变（面板形态 clamp 到屏幕内，极端位置会有 ≤6px 修正）。
// 幂等：先按当前高度判断形态，同形态直接返回（防重复调用导致 y 反复偏移）
const panelMode = () => {
  if (!win) return "ball";
  return win.getBounds().height >= 500 ? "panel" : "ball";
};
ipcMain.on("window-panel-open", () => {
  if (!win || panelMode() === "panel") return;
  const [wx, wy] = win.getPosition();
  const { x, y } = clampToScreen(wx, wy - (PANEL_H - BALL_H) / 2, PANEL_H);
  win.setBounds({ x, y, width: WIN_W, height: PANEL_H });
});
ipcMain.on("window-panel-close", () => {
  if (!win || panelMode() === "ball") return;
  const [wx, wy] = win.getPosition();
  const { x, y } = clampToScreen(wx, wy + (PANEL_H - BALL_H) / 2, BALL_H);
  win.setBounds({ x, y, width: WIN_W, height: BALL_H });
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
// 全屏查看还原 → 面板形态（440×700）
ipcMain.on("window-restore", () => {
  if (!win) return;
  const { workArea } = screen.getPrimaryDisplay();
  const saved = loadPos();
  const { x, y } = clampToScreen(
    saved ? saved.x : workArea.x + workArea.width - WIN_W - 8,
    saved ? saved.y : workArea.y + Math.round((workArea.height - PANEL_H) / 2),
    PANEL_H
  );
  win.setBounds({ x, y, width: WIN_W, height: PANEL_H });
  windowExpanded = false;
});

// ── 全局快捷键：Ctrl+Alt+Space 呼出/隐藏（复用托盘切换逻辑） ──
function registerShortcut() {
  globalShortcut.register("Control+Alt+Space", showHideWindow);
}

// ── 系统托盘：项目启停的统一入口（悬浮球不占任务栏） ──
let tray = null;

function showHideWindow() {
  if (!win) return;
  if (win.isVisible()) win.hide();
  else {
    if (windowExpanded) {
      const { workArea } = screen.getPrimaryDisplay();
      const saved = loadPos();
      const { x, y } = clampToScreen(
        saved ? saved.x : workArea.x + workArea.width - WIN_W - 8,
        saved ? saved.y : workArea.y + Math.round((workArea.height - PANEL_H) / 2),
        PANEL_H
      );
      win.setBounds({ x, y, width: WIN_W, height: PANEL_H });
      windowExpanded = false;
    }
    win.show();
    win.focus();
  }
}

function createTray() {
  try {
    const icon = nativeImage.createFromDataURL(
      "data:image/png;base64," + TRAY_ICON_B64
    );
    tray = new Tray(icon.resize({ width: 16, height: 16 }));
    tray.setToolTip("智能数据分析助手");
    tray.setContextMenu(
      Menu.buildFromTemplate([
        { label: "显示 / 隐藏悬浮球", click: showHideWindow },
        { type: "separator" },
        {
          label: "在浏览器打开网页版",
          click: () => {
            // 后端(8000)托管前端产物 → 浏览器打开即完整网页版（与 exe 共用后端数据）
            shell.openExternal("http://127.0.0.1:8000").catch(() => {});
          },
        },
        { type: "separator" },
        {
          label: "退出项目（关闭后端与前端）",
          click: () => app.quit(),
        },
      ])
    );
    // 双击托盘 = 显示/隐藏
    tray.on("double-click", showHideWindow);
    console.log("[tray] 托盘已创建");
  } catch (err) {
    console.warn("[tray] 创建失败:", err.message);
  }
}

// ── 退出全项目：Electron + 后端(8000) + 前端(5173) 全部关闭 ──
// 覆盖两种启动方式：打包模式（Electron spawn 的后端，含 uvicorn --reload
// 孙进程）与开发模式（bat 独立 cmd 窗口起的后端/vite）
function killPortProcess(port) {
  try {
    const out = execSync(`netstat -ano | findstr :${port} | findstr LISTENING`, {
      encoding: "utf8",
      windowsHide: true,
    });
    const pids = new Set(
      out
        .split(/\r?\n/)
        .map((l) => l.trim().split(/\s+/).pop())
        .filter(Boolean)
    );
    for (const pid of pids) {
      try {
        execSync(`taskkill /T /F /PID ${pid}`, { stdio: "ignore", windowsHide: true });
      } catch { /* 进程可能已退出 */ }
    }
  } catch { /* 端口无监听 */ }
}

function quitAll() {
  // 1) 打包模式自己 spawn 的后端
  if (backendProc) {
    try { backendProc.kill(); } catch { /* ignore */ }
    backendProc = null;
  }
  // 2) 按端口杀干净（覆盖 reload 孙进程 / bat 独立窗口起的后端与 vite）
  killPortProcess(8000);
  killPortProcess(5173);
  // 3) 快捷键清理
  globalShortcut.unregisterAll();
  // 4) 托盘销毁
  if (tray) {
    try { tray.destroy(); } catch { /* ignore */ }
    tray = null;
  }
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
  createTray();
});

app.on("will-quit", () => {
  // 退出 = 关闭整个项目（后端 8000 / 前端 5173 端口进程全部结束）
  quitAll();
});
app.on("window-all-closed", () => app.quit());
