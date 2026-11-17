/**
 * 只读直连的真实操作截图（供 PPT 使用）
 *
 * 走真实后端 127.0.0.1:8000 + 真实 PostgreSQL（127.0.0.1:5433/demo），
 * 不 mock、不摆拍：表单填完点「连接并登记」，等后端探测成功后截当前界面。
 *
 *   node scripts/capture-connect.mjs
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

// 截图目标：真实存在的 PG 测试实例
const TARGET = {
  type: "PostgreSQL",
  host: "127.0.0.1",
  port: "5433",
  user: "postgres",
  password: "",
  database: "demo",
  domain: "生产库",
};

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
  page.on("console", (m) => { if (m.type() === "error") console.log("  [console]", m.text().slice(0, 120)); });

  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => localStorage.clear());
  await page.reload({ waitUntil: "networkidle" });
  await wait(1800);

  // 打开「导入数据」面板 → 数据库连接 tab
  await page.click(".upload-btn-header");
  await page.waitForSelector(".upload-panel", { state: "visible" });
  await wait(600);
  await page.locator(".upload-tab", { hasText: "数据库连接" }).click();
  await wait(500);

  // 接入方式选「只读直连」
  await page.locator(".db-type-btn", { hasText: "只读直连" }).click();
  await wait(400);

  // 数据库类型
  await page.locator(".db-type-btn", { hasText: TARGET.type }).click();
  await wait(300);

  // 逐个字段填（placeholder 定位，不依赖顺序）
  await page.getByPlaceholder("127.0.0.1").fill(TARGET.host);
  await page.locator(".db-port").fill(TARGET.port);
  await page.getByPlaceholder("postgres").fill(TARGET.user);
  await page.getByPlaceholder("输入数据库名称").fill(TARGET.database);
  await page.locator(".db-live-name").fill(TARGET.domain);
  await wait(400);

  // 填完但未提交的状态（PPT 里可作「怎么连」的说明图）
  await page.screenshot({ path: path.join(OUT, "connect-form.png") });
  console.log("✓ connect-form.png");

  // 真正提交：后端会真实探测连通性与只读性
  await page.locator(".upload-btn", { hasText: "连接并登记" }).click();

  // 等成功卡片出现（真实探测 PG 需要几百毫秒）
  await page.waitForSelector(".upload-success", { timeout: 60000 });
  await wait(900);
  await page.screenshot({ path: path.join(OUT, "connect-success.png") });
  console.log("✓ connect-success.png");

  const successText = await page.locator(".upload-success").innerText();
  console.log("── 界面上的成功信息 ──");
  console.log(successText.trim());

  // 关面板，截一张「数据源已出现在域列表 + 提问结果」
  await page.locator(".upload-done-btn").click();
  await wait(1200);

  const domainText = await page.locator(".domain-select, .domain-dropdown, select").first().innerText().catch(() => "");
  console.log("── 当前域列表 ──");
  console.log(domainText.trim().slice(0, 300));

  await browser.close();
}

main().catch((e) => {
  console.error("截图失败:", e);
  process.exit(1);
});
