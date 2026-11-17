/**
 * 截「当前跑在哪个模型上」的界面证据
 *
 * 只截三样：顶栏模型 chip、页脚技术水印、一次真实问答的回答。
 * 换 provider 前后各跑一次，两张图拼起来就是「同一套界面、换了后端」。
 *
 *   node scripts/capture-provider.mjs deepseek
 *   node scripts/capture-provider.mjs platform
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const TAG = process.argv[2] || "deepseek";
const BASE = process.env.CAP_BASE || "http://127.0.0.1:5173";
const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.slice(1)), "../..");
const OUT = path.join(ROOT, "ppt_assets/_capture/provider");
fs.mkdirSync(OUT, { recursive: true });

const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function main() {
  const browser = await chromium.launch({
    channel: "msedge",
    headless: true,
    args: ["--force-color-profile=srgb"],
  });
  const ctx = await browser.newContext({
    viewport: { width: 1600, height: 900 },
    deviceScaleFactor: 3, // chip 本身很小，放大到 3 倍才不会糊
    locale: "zh-CN",
    timezoneId: "Asia/Shanghai",
    colorScheme: "light",
  });
  const page = await ctx.newPage();
  await page.goto(BASE, { waitUntil: "networkidle" });
  await wait(2000);

  // 顶栏右侧：域选择 + 模型 chip + 上传按钮，一起截才有界面上下文
  const chipBox = await page.locator(".model-chip").boundingBox();
  const triggerBox = await page.locator(".app-domain-trigger").boundingBox();
  const userBox = await page.locator(".user-bar").boundingBox();
  const x = Math.min(triggerBox.x, chipBox.x) - 14;
  const right = Math.max(chipBox.x + chipBox.width, userBox.x + userBox.width) + 14;
  const y = chipBox.y - 12;
  const h = chipBox.height + 24;
  await page.screenshot({
    path: path.join(OUT, `chip-${TAG}.png`),
    clip: { x, y, width: right - x, height: h },
  });
  console.log(`✓ chip-${TAG}.png`, JSON.stringify({ x, y, w: right - x, h }));

  // 页脚水印单独一张
  const foot = page.locator(".tech-watermark");
  if (await foot.count()) {
    await foot.screenshot({ path: path.join(OUT, `footer-${TAG}.png`) });
    console.log(`✓ footer-${TAG}.png`);
    console.log("  页脚:", (await foot.innerText()).replace(/\s+/g, " ").trim());
  }

  // 真实问一句，证明换了后端照样出结果（顺带截回答区）
  await page.locator(".input-field").fill("统计 finance 各行业板块的平均市盈率");
  await wait(300);
  await page.locator(".input-field").press("Enter");
  await page.locator(".result-table, .answer-text").first().waitFor({ timeout: 180000 });
  await wait(2500);
  await page.screenshot({ path: path.join(OUT, `qa-${TAG}.png`) });
  console.log(`✓ qa-${TAG}.png`);

  const info = await page.evaluate(async () => (await fetch("/api/model-info")).json());
  console.log("── /api/model-info ──");
  console.log(JSON.stringify(info, null, 2));

  await browser.close();
}

main().catch((e) => {
  console.error("截图失败:", e);
  process.exit(1);
});
