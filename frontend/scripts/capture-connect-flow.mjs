/**
 * 直连域的问答结果截图（横版，供 PPT 主体图）
 *
 * 走真实直连：域「生产库」= PostgreSQL 127.0.0.1:5433/demo
 *   node scripts/capture-connect-flow.mjs
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://127.0.0.1:8000";
const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.slice(1)), "../..");
const OUT = path.join(ROOT, "ppt_assets/_capture/connect");
fs.mkdirSync(OUT, { recursive: true });

const VIEW = { width: 1600, height: 900 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const DOMAIN = "生产库";
const QUESTION = "按支付状态统计 pg_orders 表的订单数量和金额合计";

async function main() {
  const browser = await chromium.launch({
    channel: "msedge",
    headless: true,
    args: ["--force-color-profile=srgb"],
  });
  const ctx = await browser.newContext({
    viewport: VIEW, deviceScaleFactor: 2, locale: "zh-CN",
    timezoneId: "Asia/Shanghai", colorScheme: "light",
  });
  const page = await ctx.newPage();

  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => localStorage.clear());
  await page.reload({ waitUntil: "networkidle" });
  await wait(2000);

  await page.locator(".app-domain-trigger").click();
  await wait(900);
  const item = page.locator(".app-domain-item .app-domain-name").filter({ hasText: DOMAIN });
  if (!(await item.count())) {
    console.log(`⚠ 未找到域「${DOMAIN}」`);
    await browser.close();
    process.exit(1);
  }
  await item.first().click();
  await wait(1500);
  console.log("当前数据域:", await page.locator(".app-domain-trigger-label").innerText());

  await page.locator(".input-field").fill(QUESTION);
  await wait(400);
  await page.locator(".input-field").press("Enter");

  await page.locator(".result-table").first().waitFor({ timeout: 240000 });
  await wait(3500);

  await page.screenshot({ path: path.join(OUT, "connect-live-result.png") });
  console.log("✓ connect-live-result.png");

  const body = await page.locator("body").innerText();
  const sql = body.split("\n").find((l) => /SELECT/i.test(l)) || "(未抓到)";
  console.log("SQL:", sql.trim().slice(0, 180));

  await browser.close();
}

main().catch((e) => { console.error("失败:", e); process.exit(1); });
