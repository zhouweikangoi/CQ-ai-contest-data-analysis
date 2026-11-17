/**
 * 「跑在移动自己的模型上」的真实截图
 *
 * 前提：后端已用 LLM_PROVIDER=platform（九天平台 / mindie 风格）启动。
 * 截两张：整页问答结果（含顶栏模型标识）、顶栏模型标识特写。
 *
 *   node scripts/capture-mobile-model.mjs
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://127.0.0.1:8000";
const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.slice(1)), "../..");
const OUT = path.join(ROOT, "ppt_assets/_capture/model");
fs.mkdirSync(OUT, { recursive: true });

const VIEW = { width: 1600, height: 900 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const DOMAIN = "成绩";
const QUESTION = "统计四级考试的平均成绩";

async function main() {
  const browser = await chromium.launch({
    channel: "msedge",
    headless: true,
    args: ["--force-color-profile=srgb"],
  });
  const ctx = await browser.newContext({
    viewport: VIEW,
    deviceScaleFactor: 2,
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: "light",
  });
  const page = await ctx.newPage();

  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => localStorage.clear());
  await page.reload({ waitUntil: "networkidle" });
  await wait(2000);

  // 顶栏模型标识（先确认后端给的确实是九天）
  const chip = page.locator(".model-chip");
  await chip.waitFor({ timeout: 20000 });
  const chipText = (await chip.innerText()).replace(/\s+/g, " ").trim();
  console.log("顶栏模型标识:", chipText);
  await chip.screenshot({ path: path.join(OUT, "model-chip.png") });
  console.log("✓ model-chip.png");

  // 切数据域（成绩域表少、prompt 短，能落在九天 8192 上下文内）
  await page.locator(".app-domain-trigger").click();
  await wait(900);
  // 域项是 .app-domain-item，可点击的域名叫 .app-domain-name（span，不是 button）
  const item = page.locator(".app-domain-item .app-domain-name").filter({ hasText: DOMAIN });
  if (await item.count()) {
    await item.first().click();
    await wait(1500);
  } else {
    console.log(`⚠ 域下拉里没找到「${DOMAIN}」，沿用当前域`);
    await page.locator(".app-domain-mask").click({ position: { x: 30, y: 30 } });
  }
  const domLabel = await page.locator(".app-domain-trigger-label").innerText();
  console.log("当前数据域:", domLabel);

  // 提问（走真实九天模型，响应较慢，超时给足）
  await page.locator(".input-field").fill(QUESTION);
  await wait(400);
  await page.locator(".input-field").press("Enter");

  // 等表格真正出现（"正在生成 SQL..." 消失不算完成）
  await page.locator(".result-table").first().waitFor({ timeout: 300000 });
  await wait(3500);

  await page.screenshot({ path: path.join(OUT, "mobile-model-answer.png") });
  console.log("✓ mobile-model-answer.png");

  const body = await page.locator("body").innerText();
  const sqlLine = body.split("\n").find((l) => /SELECT|select/i.test(l)) || "(未抓到 SQL 行)";
  console.log("页面上抓到的 SQL:", sqlLine.trim().slice(0, 160));

  await browser.close();
}

main().catch((e) => {
  console.error("截图失败:", e);
  process.exit(1);
});
