/**
 * 悬浮球窗口几何 — 纯函数，不依赖 Electron 运行时
 *
 * 抽出来的动机：这些计算是悬浮球"能不能被找到"的唯一保障（拖出屏幕、
 * 多显示器、非整数 DPI 缩放），但原来全写在 main.cjs 里，只能靠手工拖窗口验证。
 * 抽成纯函数后可以用 node:test 直接断言，不需要拉起 Electron。
 *
 * 坐标约定：全部是 CSS 像素（Windows 缩放下 Electron 已换算），
 * 与 screen.getPrimaryDisplay().workArea 同单位。
 */

// 双形态尺寸（与渲染层 CSS 保持一致）
const WIN_W = 440;
const BALL_H = 120;
const PANEL_H = 700;
// 全屏展开
const EXPAND_W = 1440;
const EXPAND_H = 900;

// 至少保留这么多像素在屏幕内，否则窗口拖出去就再也点不到
const KEEP_VISIBLE = 60;
// 高度 >= 该值视为面板形态（120 与 700 的中位安全线）
const PANEL_THRESHOLD = 500;
// 默认停靠：右侧留 8px 边距
const EDGE_MARGIN = 8;

/**
 * 把窗口坐标钳制进工作区。
 * @param {number} x 目标 x
 * @param {number} y 目标 y
 * @param {number} winH 当前窗口高度（球 120 / 面板 700，可达 y 范围不同）
 * @param {{x:number,y:number,width:number,height:number}} workArea
 * @returns {{x:number,y:number}}
 *
 * x 方向：允许左右各溢出，但至少留 KEEP_VISIBLE 像素可见
 *   - 左界 workArea.x - WIN_W + 60：窗口最多左移出屏 W-60
 *   - 右界 workArea.x + workArea.width - 60：左侧坐标最大到右边缘-60
 * y 方向：完全限制在工作区内（垂直溢出没有任何可点区域）
 */
function clampToScreen(x, y, winH, workArea) {
  const left = workArea.x - WIN_W + KEEP_VISIBLE;
  const right = workArea.x + workArea.width - KEEP_VISIBLE;
  const top = workArea.y;
  const bottom = workArea.y + workArea.height - winH;
  return {
    // Math.max 包外层：屏幕极窄导致 left > right 时优先保证左界
    x: Math.max(left, Math.min(right, x)),
    // winH > 屏高时 bottom < top，Math.max 取 top，让窗口贴顶（底部溢出）
    y: Math.max(top, Math.min(bottom, y)),
  };
}

/**
 * 默认停靠位置：屏幕右侧、垂直居中。
 * 首次启动、位置记忆缺失、全屏还原后都走这里。
 */
function defaultPos(workArea, winH) {
  return {
    x: workArea.x + workArea.width - WIN_W - EDGE_MARGIN,
    y: workArea.y + Math.round((workArea.height - winH) / 2),
  };
}

/**
 * 球 → 面板 / 面板 → 球 的 y 偏移量。
 *
 * 球固定在窗口垂直中间（渲染层 top:50%）：120 高窗口球在 y=60，
 * 700 高窗口球在 y=350。要保证切换形态时球在屏幕上的位置不变，
 * 窗口 y 必须反向移动 (PANEL_H-BALL_H)/2 = 290。
 *
 * @param {"open"|"close"} dir
 * @returns {number} open 为 -290，close 为 +290
 */
function panelShift(dir) {
  const d = (PANEL_H - BALL_H) / 2;
  return dir === "open" ? -d : d;
}

/** 高度 → 形态。用高度而非布尔标记，避免状态与实际窗口尺寸不同步。 */
function isPanelMode(height) {
  return height >= PANEL_THRESHOLD;
}

/** 拖动增量取整：非整数 DPI 下亚像素增量累积会让窗口抖动 */
function roundDelta(v) {
  return Math.round(v);
}

module.exports = {
  WIN_W,
  BALL_H,
  PANEL_H,
  EXPAND_W,
  EXPAND_H,
  KEEP_VISIBLE,
  PANEL_THRESHOLD,
  EDGE_MARGIN,
  clampToScreen,
  defaultPos,
  panelShift,
  isPanelMode,
  roundDelta,
};
