/**
 * 悬浮球几何 — 纯 Node 单测，不需要 Electron
 * 运行：npm run test:desktop
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const {
  WIN_W, BALL_H, PANEL_H, KEEP_VISIBLE,
  clampToScreen, defaultPos, panelShift, isPanelMode, roundDelta,
} = require("../lib/geometry.cjs");

// 1920×1080，任务栏 40px
const WA = { x: 0, y: 0, width: 1920, height: 1040 };

test("默认位置贴右侧、垂直居中", () => {
  const p = defaultPos(WA, BALL_H);
  assert.equal(p.x, 1920 - WIN_W - 8);
  assert.equal(p.y, Math.round((1040 - BALL_H) / 2)); // 460
});

test("副屏工作区偏移时默认位置跟着偏", () => {
  const wa = { x: 1920, y: 0, width: 1280, height: 1024 };
  const p = defaultPos(wa, BALL_H);
  assert.equal(p.x, 1920 + 1280 - WIN_W - 8);
  assert.ok(p.x > 1920);
});

test("拖出左边界会被拉回，仍保留 60px 可见", () => {
  const { x } = clampToScreen(-9999, 300, BALL_H, WA);
  assert.equal(x, WA.x - WIN_W + KEEP_VISIBLE); // -380
  // 窗口右侧 = x + WIN_W = 60，正好露 60px
  assert.equal(x + WIN_W, KEEP_VISIBLE);
});

test("拖出右边界会被拉回，仍保留 60px 可见", () => {
  const { x } = clampToScreen(99999, 300, BALL_H, WA);
  assert.equal(x, WA.x + WA.width - KEEP_VISIBLE);
  assert.equal(WA.x + WA.width - x, KEEP_VISIBLE);
});

test("y 方向完全限制在工作区内（垂直溢出没有可点区域）", () => {
  assert.equal(clampToScreen(0, -500, BALL_H, WA).y, WA.y);
  const bottom = clampToScreen(0, 99999, BALL_H, WA).y;
  assert.equal(bottom, WA.y + WA.height - BALL_H);
  assert.ok(bottom + BALL_H <= WA.y + WA.height);
});

test("球形态与面板形态的可达 y 范围不同", () => {
  const yBall = clampToScreen(0, 99999, BALL_H, WA).y;
  const yPanel = clampToScreen(0, 99999, PANEL_H, WA).y;
  assert.ok(yBall > yPanel, "面板更高，底部可达 y 应该更靠上");
  assert.equal(yBall - yPanel, PANEL_H - BALL_H);
});

test("窗口比屏幕还高时贴顶，不抛异常", () => {
  const tiny = { x: 0, y: 0, width: 800, height: 400 };
  const { y } = clampToScreen(0, 100, PANEL_H, tiny);
  assert.equal(y, 0);
});

test("屏幕比窗口还窄时不会算出 NaN，仍保留 60px 可见", () => {
  const narrow = { x: 0, y: 0, width: 200, height: 800 };
  const { x, y } = clampToScreen(9999, 9999, BALL_H, narrow);
  assert.ok(Number.isFinite(x) && Number.isFinite(y));
  // 左界 -380（窗口右缘在 60）、右界 140（窗口左缘在 140）。
  // Math.min 先夹到右界，两边都能留 60px 可见，取右界即可。
  assert.equal(x, 140);
  assert.equal(narrow.x + narrow.width - x, KEEP_VISIBLE);
});

test("面板开合偏移对称，合计为 0", () => {
  assert.equal(panelShift("open"), -290);
  assert.equal(panelShift("close"), 290);
  assert.equal(panelShift("open") + panelShift("close"), 0);
  assert.equal(panelShift("open"), -(PANEL_H - BALL_H) / 2);
});

test("开面板后窗口完整落在工作区内", () => {
  // 这是比"球不动"更硬的不变量：面板 700 高，任何情况下都不能超出屏幕，
  // 否则面板底部的内容点不到。
  for (const startY of [0, 120, 460, 900, 1040 - BALL_H]) {
    const ballY = clampToScreen(0, startY, BALL_H, WA).y;
    const opened = clampToScreen(0, ballY + panelShift("open"), PANEL_H, WA).y;
    assert.ok(opened >= WA.y, `startY=${startY} 面板顶部越界`);
    assert.ok(opened + PANEL_H <= WA.y + WA.height, `startY=${startY} 面板底部越界`);
  }
});

test("中部区域开合面板，球的屏幕位置严格不变", () => {
  // 只有面板不撞上下边界时该不变量才成立（中部区域）
  const startY = 460;
  const ballCenter = startY + BALL_H / 2; // 520
  const opened = clampToScreen(0, startY + panelShift("open"), PANEL_H, WA).y;
  assert.equal(opened, 170);
  assert.equal(opened + PANEL_H / 2, ballCenter);
});

test("球贴底时开面板会被推高，位移上限就是面板与球的高度差", () => {
  // 设计约束而非 bug：700 高的面板放不进屏幕下半部分，只能贴边。
  // 这里把上限锁死，避免以后改尺寸时漂移悄悄变大。
  const startY = 1040 - BALL_H; // 920，球贴底
  const opened = clampToScreen(0, startY + panelShift("open"), PANEL_H, WA).y;
  const drift = (startY + BALL_H / 2) - (opened + PANEL_H / 2);
  assert.ok(drift > 0, "贴底时球应被推高");
  assert.ok(drift <= PANEL_H - BALL_H, `漂移 ${drift}px 超过理论上限`);
});

test("形态判定用高度而非标记", () => {
  assert.equal(isPanelMode(BALL_H), false);
  assert.equal(isPanelMode(PANEL_H), true);
  assert.equal(isPanelMode(500), true);
  assert.equal(isPanelMode(499), false);
});

test("拖动增量取整，避免非整数 DPI 下累积抖动", () => {
  assert.equal(roundDelta(0.4), 0);
  assert.equal(roundDelta(0.5), 1);
  assert.equal(roundDelta(-1.6), -2);
});
