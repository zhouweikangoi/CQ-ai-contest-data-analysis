// 为展示 PPT 截取当前版本界面（需先启动后端：启动项目.bat，走 8000 端口）。
// @playwright/test 装在 frontend/node_modules，因此必须复制到 frontend/ 下再运行：
//   cp scripts/shots_for_ppt.mjs frontend/_shots.mjs
//   cd frontend && node _shots.mjs http://127.0.0.1:8000 ../ppt_assets
// 用系统 Edge（channel: 'msedge'），无需下载 playwright 浏览器。
import { chromium } from '@playwright/test';
import fs from 'node:fs';

const BASE = process.argv[2] || 'http://127.0.0.1:8000';
const OUT = process.argv[3] || 'ppt_assets';
fs.mkdirSync(OUT, { recursive: true });

const browser = await chromium.launch({ channel: 'msedge' });
const ctx = await browser.newContext({ viewport: { width: 1600, height: 950 }, deviceScaleFactor: 2 });
const page = await ctx.newPage();

const shot = async (name) => {
  await page.screenshot({ path: `${OUT}/${name}` });
  console.log('saved', name);
};

// ── 1. 首页 ──
await page.goto(BASE, { waitUntil: 'networkidle', timeout: 60000 });
await page.waitForTimeout(2500);
await shot('01-home.png');

// ── 2. 提问结果 ──
try {
  const input = page.locator('input.input-field').first();
  await input.waitFor({ timeout: 10000 });
  await input.fill('统计不同类型的客户数量');
  await page.waitForTimeout(300);
  await input.press('Enter');
  for (let i = 0; i < 20; i++) {
    await page.waitForTimeout(3000);
    const loading = await page.locator('.loading, .skeleton, [class*=loading]').count();
    if (!loading && i >= 2) break;
  }
  await page.waitForTimeout(2500);
  await page.evaluate(() => window.scrollTo(0, 0));
  await shot('02-ask.png');
} catch (e) {
  console.log('ask shot failed:', e.message);
}

// ── 3. 表格题库：任务卡 → 题目列表 → 答案详情 ──
try {
  await page.getByText('表格题库', { exact: false }).first().click({ timeout: 5000 });
  await page.waitForTimeout(2500);
  const card = page.locator('.tqa3-task-card').first();
  await card.waitFor({ timeout: 10000 });
  await card.click();
  await page.waitForTimeout(3000);
  await shot('03-tableqa-list.png');

  const q = page.locator('.tqa3-group-item, .tqa3-q-item, .tqa3-groups li, button[class*=q-]').first();
  if (await q.count()) {
    await q.click({ timeout: 5000 });
    await page.waitForTimeout(4000);
    await shot('04-tableqa-answer.png');
  } else {
    console.log('no question item selector matched');
  }
} catch (e) {
  console.log('tableqa shot failed:', e.message);
}

await browser.close();
