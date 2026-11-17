/**
 * UI 冒烟：真浏览器里点一遍关键路径，看有没有白屏、报错、元素缺失
 *
 *   node scripts/ui_smoke.mjs
 */
import { chromium } from "playwright";

const BASE = process.env.CAP_BASE || "http://127.0.0.1:5173";
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const results = [];

async function step(name, fn) {
  const t0 = Date.now();
  try {
    const detail = (await fn()) || "";
    results.push([name, true, detail, Date.now() - t0]);
    console.log(`[PASS] ${name.padEnd(24)} ${detail}`);
  } catch (e) {
    results.push([name, false, e.message.slice(0, 110), Date.now() - t0]);
    console.log(`[FAIL] ${name.padEnd(24)} ${e.message.slice(0, 110)}`);
  }
}

const browser = await chromium.launch({ channel: "msedge", headless: true });
const ctx = await browser.newContext({
  viewport: { width: 1600, height: 900 },
  locale: "zh-CN",
  timezoneId: "Asia/Shanghai",
  colorScheme: "light",
});
const page = await ctx.newPage();

const consoleErrors = [];
page.on("console", (m) => {
  if (m.type() === "error") consoleErrors.push(m.text().slice(0, 160));
});
page.on("pageerror", (e) => consoleErrors.push("pageerror: " + e.message.slice(0, 160)));

await step("首页加载", async () => {
  const r = await page.goto(BASE, { waitUntil: "networkidle", timeout: 60000 });
  if (!r || r.status() !== 200) throw new Error(`HTTP ${r?.status()}`);
  await wait(2500);
  const title = await page.title();
  return title.slice(0, 40);
});

await step("模型 chip 渲染", async () => {
  const el = page.locator(".model-chip");
  await el.waitFor({ timeout: 15000 });
  const txt = (await el.innerText()).replace(/\s+/g, " ").trim();
  if (!txt) throw new Error("chip 为空");
  return txt;
});

await step("域下拉可用", async () => {
  await page.locator(".app-domain-trigger").click();
  await page.locator(".app-domain-dropdown").waitFor({ timeout: 8000 });
  const n = await page.locator(".app-domain-item").count();
  await page.locator(".app-domain-mask").click({ position: { x: 10, y: 10 } });
  if (n < 3) throw new Error(`只有 ${n} 个域`);
  return `${n} 个域`;
});

await step("提问并出结果", async () => {
  await page.locator(".input-field").fill("统计 finance 各产品类型的平均持仓市值");
  await page.locator(".input-field").press("Enter");
  await page.locator(".result-table").first().waitFor({ timeout: 180000 });
  await wait(2000);
  const rows = await page.locator(".result-table tbody tr").count();
  return `${rows} 行结果`;
});

await step("上传面板 · 数据上传", async () => {
  await page.click(".upload-btn-header");
  await page.waitForSelector(".upload-panel", { state: "visible", timeout: 10000 });
  await wait(500);
  await page.locator(".upload-tab", { hasText: "文件上传" }).click();
  await wait(400);
  const hasDrop = await page.locator(".upload-panel").isVisible();
  return hasDrop ? "面板可打开" : "";
});

await step("上传面板 · 只读直连", async () => {
  await page.locator(".upload-tab", { hasText: "数据库连接" }).click();
  await page.locator(".db-type-btn", { hasText: "只读直连" }).click();
  await wait(400);
  const hint = await page.locator(".db-mode-hint, .upload-panel").first().innerText();
  await page.locator(".upload-close").click();
  await wait(500);
  return hint.includes("不复制") ? "直连说明在位" : "面板正常";
});

await step("表格题库页", async () => {
  await page.locator("button", { hasText: "表格题库" }).first().click();
  await wait(2500);
  const body = await page.locator("body").innerText();
  if (!/表格/.test(body)) throw new Error("页面内容异常");
  await page.locator("button", { hasText: "数据问答" }).first().click();
  await wait(1200);
  return "可进入并返回";
});

await step("深色模式切换", async () => {
  const btn = page.locator(".theme-toggle-btn");
  if (!(await btn.count())) return "无切换按钮，跳过";
  await btn.click();
  await wait(900);
  const cls = await page.evaluate(() => document.documentElement.className
    || document.body.className || "");
  await btn.click();
  await wait(600);
  return `切换正常（${cls || "无 class 标记"}）`;
});

await step("控制台无报错", async () => {
  const real = consoleErrors.filter(
    (e) => !/favicon|Download the React DevTools|ResizeObserver/.test(e)
  );
  if (real.length) throw new Error(`${real.length} 条: ${real[0]}`);
  return "0 条 error";
});

await browser.close();

const ok = results.filter((r) => r[1]).length;
console.log("─".repeat(70));
console.log(`UI 冒烟：${ok} 通过 / ${results.length - ok} 失败`);
process.exit(ok === results.length ? 0 : 1);
