// 截取桌面悬浮球界面（?desktop=1 是 Electron 与网页共用的桌面模式开关，
// 浏览器里 window.desktopAPI 自动降级为无操作，因此渲染结果与 Electron 一致）。
// 用法（需先启动后端，并复制到 frontend/ 下执行）：
//   cp scripts/shots_for_ppt_desktop.mjs frontend/_shots_desktop.mjs
//   cd frontend && node _shots_desktop.mjs http://127.0.0.1:8000 ../ppt_assets
import { chromium } from '@playwright/test';
import fs from 'node:fs';

const BASE = process.argv[2] || 'http://127.0.0.1:8000';
const OUT = process.argv[3] || 'ppt_assets';
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge' });

// ── 1. 球形态：Electron 球窗口是 440×120 ──
{
  const ctx = await browser.newContext({ viewport: { width: 440, height: 120 }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/?desktop=1`, { waitUntil: 'networkidle', timeout: 60000 });
  await page.waitForTimeout(3000);
  const ball = await page.locator('.floating-ball').count();
  console.log('球元素数量:', ball);
  await page.screenshot({ path: `${OUT}/desktop-ball.png` });
  const bg = await page.evaluate(() => {
    const el = document.querySelector('.floating-root');
    return {
      rootBg: el ? getComputedStyle(el).backgroundColor : null,
      bodyBg: getComputedStyle(document.body).backgroundColor,
      ballRect: (() => { const b = document.querySelector('.floating-ball'); if (!b) return null;
        const r = b.getBoundingClientRect(); return { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }; })(),
    };
  });
  console.log('球态背景/位置:', JSON.stringify(bg));
  await ctx.close();
}

// ── 2. 面板形态：Electron 面板窗口是 440×700 ──
{
  const ctx = await browser.newContext({ viewport: { width: 440, height: 700 }, deviceScaleFactor: 2 });
  const page = await ctx.newPage();
  await page.goto(`${BASE}/?desktop=1`, { waitUntil: 'networkidle', timeout: 60000 });
  await page.waitForTimeout(2500);

  // 点球展开面板
  await page.locator('.floating-ball').first().click();
  await page.waitForTimeout(2000);
  console.log('面板已展开:', await page.locator('.floating-panel').count());

  // 优先点内置的快速提问；没有就手动输入
  const quick = page.locator('.fp-quick-btn').first();
  if (await quick.count()) {
    const label = (await quick.innerText()).trim();
    console.log('使用快速提问:', label);
    await quick.click();
  } else {
    console.log('未找到快速提问，改用输入框');
    await page.locator('.floating-panel input, .floating-panel textarea').first().fill('统计不同类型的客户数量');
    await page.keyboard.press('Enter');
  }
  // 等结果渲染（大模型生成 + 执行）
  await page.waitForTimeout(35000);
  await page.screenshot({ path: `${OUT}/desktop-panel.png` });
  const info = await page.evaluate(() => {
    const p = document.querySelector('.floating-panel');
    return { hasPanel: !!p, text: p ? p.innerText.slice(0, 400) : null };
  });
  console.log('面板内容片段:', JSON.stringify(info.text));
  await ctx.close();
}

await browser.close();
console.log('完成');
