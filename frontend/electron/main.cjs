/**
 * Electron 桌面悬浮球 — 主进程
 *
 * 无边框透明置顶窗口，固定屏幕右侧中间（alwaysOnTop，盖在所有窗口上）
 * 加载前端 desktop 模式：http://localhost:5173/?desktop=1
 * （需先启动后端 uvicorn 与前端 vite dev，或使用 vite preview）
 */
const { app, BrowserWindow, screen } = require("electron");

// 窗口尺寸（小球形态时透明区域不可见，球垂直居中于窗口右侧）
const WIN_W = 440;
const WIN_H = 700;

function createWindow() {
  const { workArea } = screen.getPrimaryDisplay();
  const x = workArea.x + workArea.width - WIN_W - 8;
  const y = workArea.y + Math.round((workArea.height - WIN_H) / 2);

  const win = new BrowserWindow({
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
    },
  });

  // 最高层级置顶（盖过全屏/其他置顶窗口）
  win.setAlwaysOnTop(true, "screen-saver");

  win.loadURL("http://localhost:5173/?desktop=1").catch(() => {
    // 服务未启动时显示提示
    win.loadURL(
      "data:text/html;charset=utf-8," +
        encodeURIComponent(
          "<body style='font-family:Microsoft YaHei;display:flex;align-items:center;justify-content:center;height:100vh;margin:0;color:#334155;font-size:14px'>" +
            "请先启动服务后再打开桌面助手：<br>1. 后端: cd backend && python main.py<br>2. 前端: cd frontend && npm run dev" +
            "</body>"
        )
    );
  });

  win.on("closed", () => app.quit());
}

app.whenReady().then(createWindow);
app.on("window-all-closed", () => app.quit());
