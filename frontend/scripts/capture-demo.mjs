/**
 * 真实项目截图 / 录屏工具（v2）
 *
 * 全部走真实后端（127.0.0.1:8000），不 mock、不摆拍。
 *
 *   node scripts/capture-demo.mjs still            # 全部静态截图
 *   node scripts/capture-demo.mjs hero             # 只拍主视觉（全屏结果 / 报告 / 建模）
 *   node scripts/capture-demo.mjs video ask|notice|tqa|domain
 */
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const BASE = "http://127.0.0.1:8000";
const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.slice(1)), "../..");
const OUT = path.join(ROOT, "ppt_assets/_capture");
const SHOT_DIR = path.join(OUT, "shots");
const VID_DIR = path.join(OUT, "video");
for (const d of [OUT, SHOT_DIR, VID_DIR]) fs.mkdirSync(d, { recursive: true });

const VIEW = { width: 1600, height: 900 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

async function boot({ video = false } = {}) {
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
    ...(video ? { recordVideo: { dir: VID_DIR, size: { ...VIEW } } } : {}),
  });
  const page = await ctx.newPage();
  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => localStorage.clear());
  return { browser, ctx, page };
}

async function ready(page) {
  await page.goto(BASE, { waitUntil: "networkidle" });
  await page.locator(".input-field").waitFor({ state: "visible", timeout: 60_000 });
  await wait(500);
}

async function typeAsk(page, q, { delay = 45 } = {}) {
  const box = page.locator(".input-field");
  await box.click();
  if (delay) await box.pressSequentially(q, { delay });
  else await box.fill(q);
  await wait(180);
  await box.press("Enter");
}

async function ask(page, q, { settle = 2600, timeout = 180_000 } = {}) {
  // 连续提问时 .result-table 一直存在（上一问的），不能用它当完成信号。
  // 改成盯「助手气泡数量 +1」且最后一条不再含「生成中」。
  const before = await page.locator(".message.assistant").count();
  await typeAsk(page, q);
  await page
    .waitForFunction(
      (n) => document.querySelectorAll(".message.assistant").length > n,
      before,
      { timeout }
    );
  await page
    .waitForFunction(
      () => {
        const list = document.querySelectorAll(".message.assistant");
        const last = list[list.length - 1];
        return last && !last.textContent.includes("生成中") && !last.textContent.includes("正在");
      },
      null,
      { timeout }
    );
  await wait(settle);
}

async function shot(page, name, el = null) {
  const f = path.join(SHOT_DIR, name + ".png");
  if (el) await el.screenshot({ path: f });
  else await page.screenshot({ path: f });
  console.log(`  shot ${name}  ${(fs.statSync(f).size / 1024).toFixed(0)}KB`);
}

/** 把视口撑高再截面板，一次拍完长列表（否则只能拍到滚动窗口） */
async function shotTall(page, name, sel, h = 1500) {
  await page.setViewportSize({ width: VIEW.width, height: h });
  await wait(700);
  const box = await page.locator(sel).first().boundingBox();
  const f = path.join(SHOT_DIR, name + ".png");
  await page.screenshot({
    path: f,
    clip: { x: box.x, y: box.y, width: box.width, height: Math.min(box.height, h - box.y) },
  });
  console.log(`  shot ${name}  ${(fs.statSync(f).size / 1024).toFixed(0)}KB  (${Math.round(box.width)}×${Math.round(box.height)})`);
  await page.setViewportSize(VIEW);
  await wait(400);
}

async function tap(page, sel, { pause = 260 } = {}) {
  const el = page.locator(sel).first();
  const b = await el.boundingBox();
  if (b) {
    await page.evaluate(
      ([x, y]) => {
        const d = document.createElement("div");
        Object.assign(d.style, {
          position: "fixed", left: x - 26 + "px", top: y - 26 + "px",
          width: "52px", height: "52px", borderRadius: "50%",
          border: "2px solid #F0A24A", background: "rgba(240,162,74,.22)",
          zIndex: 999999, pointerEvents: "none",
          transition: "transform .45s ease-out, opacity .45s ease-out",
        });
        document.body.appendChild(d);
        requestAnimationFrame(() => {
          d.style.transform = "scale(1.5)";
          d.style.opacity = "0";
        });
        setTimeout(() => d.remove(), 600);
      },
      [b.x + b.width / 2, b.y + b.height / 2]
    );
  }
  await el.click();
  await wait(pause);
}

const closeMask = async (page) => {
  const mask = page.locator(".app-domain-mask");
  if (await mask.count()) { await mask.click({ position: { x: 40, y: 40 } }).catch(() => {}); await wait(300); }
  const btn = page.locator(".upload-panel, .upload-close, .back-btn").first();
  if (await btn.count()) { await btn.click().catch(() => {}); await wait(300); }
};

/** 先撑高视口并滚到顶部，再整块截取（长内容一次拍全） */
async function shotFull(page, name, sel, h = 2600) {
  await page.setViewportSize({ width: VIEW.width, height: h });
  await wait(500);
  await page.evaluate((s) => {
    document.querySelectorAll(s).forEach((e) => (e.scrollTop = 0));
  }, ".result-section");
  await wait(600);
  const el = page.locator(sel).first();
  await el.scrollIntoViewIfNeeded();
  await wait(300);
  const f = path.join(SHOT_DIR, name + ".png");
  await el.screenshot({ path: f });
  console.log(`  shot ${name}  ${(fs.statSync(f).size / 1024).toFixed(0)}KB`);
  await page.setViewportSize(VIEW);
  await wait(400);
}

/** 反复生成决策报告，挑一版自洽的（LLM 有方差，多跑几次取最好） */
async function reportN(n = 3, q = "统计风险等级为'高风险'的客户数量", tag = "s4-report") {
  for (let i = 1; i <= n; i++) {
    const { browser, page } = await boot();
    try {
      await ready(page);
      await ask(page, q);
      await tap(page, ".report-btn", { pause: 1500 });
      await page.locator(".report-h2, .report-h3").first().waitFor({ timeout: 150_000 });
      await wait(3000);
      const txt = await page.locator(".report-content").innerText();
      console.log(`--- 第 ${i} 版 核心结论 ---`);
      console.log(txt.slice(0, 420).replace(/\n+/g, " / "));
      await shotFull(page, `${tag}-v${i}`, ".report-content", 2600);
    } catch (e) {
      console.log(`view ${i} failed:`, e.message.split("\n")[0]);
    } finally {
      await browser.close();
    }
  }
}

// ── 静态截图 ───────────────────────────────────────────────────────────
async function still({ heroOnly = false } = {}) {
  const { browser, page } = await boot();
  const fails = [];
  const step = async (name, fn) => {
    if (heroOnly && !["hero", "report", "model"].includes(name)) return;
    try { await fn(); } catch (e) { fails.push(`${name}: ${e.message.split("\n")[0]}`); }
  };

  await ready(page);

  await step("home", async () => {
    await page.locator(".result-toggle-btn").click();
    await wait(900);
    await shot(page, "s1-home");
  });

  await step("hero", async () => {
    await page.locator(".result-toggle-btn").click();
    await wait(400);
    await ask(page, "统计各客户类型的数量");
    await shot(page, "s3-panel");
    await tap(page, ".fullscreen-btn", { pause: 2400 });
    await shot(page, "s2-fullscreen");
    await page.locator(".fullscreen-close").click();
    await wait(600);
  });

  await step("report", async () => {
    await ask(page, "统计风险等级为'高风险'的客户数量");
    await tap(page, ".report-btn", { pause: 1500 });
    await page.locator(".report-h2, .report-h3").first().waitFor({ timeout: 150_000 });
    await wait(3000);
    await shotFull(page, "s4-report", ".report-content", 2600);
  });

  await step("model", async () => {
    await ask(page, "统计每月的交易总金额");
    await tap(page, ".model-btn", { pause: 1500 });
    await page.locator(".model-card").first().waitFor({ timeout: 150_000 });
    await wait(4500);
    await shot(page, "s5-model-stats", page.locator(".model-stats").first());
    await shot(page, "s5-model-summary", page.locator(".model-summary").first());
  });

  await step("dark", async () => {
    await page.locator(".theme-toggle-btn").click();
    await wait(1400);
    await shot(page, "s10-dark");
    await page.locator(".theme-toggle-btn").click();
    await wait(800);
  });

  await step("tqa", async () => {
    await tap(page, ".mode-btn:has-text('表格题库')", { pause: 1200 });
    await page.locator(".tqa3-task-card").first().waitFor({ timeout: 60_000 });
    await shot(page, "s6-tqa-tasks");
    await tap(page, ".tqa3-task-card", { pause: 900 });
    await page.locator(".tqa3-random-btn").waitFor({ timeout: 60_000 });
    await tap(page, ".tqa3-random-btn", { pause: 1500 });
    await page.locator(".tqa3-ask-btn").waitFor({ timeout: 90_000 });
    await wait(600);
    await shot(page, "s7-tqa-question");
    await tap(page, ".tqa3-ask-btn", { pause: 800 });
    await page.locator(".tqa3-answer-text").first().waitFor({ timeout: 180_000 });
    await wait(3000);
    await shot(page, "s8-tqa-answer");
  });

  await step("upload", async () => {
    await tap(page, ".mode-btn:has-text('数据问答')", { pause: 900 });
    await tap(page, ".upload-btn-header", { pause: 1400 });
    await shot(page, "s9-upload");
  });

  await browser.close();
  if (fails.length) console.log("FAILED:\n" + fails.join("\n"));
}

// ── 录屏 ───────────────────────────────────────────────────────────────
const FLOWS = {
  async ask(page, mark) {
    await ready(page);
    await wait(800);
    mark("start");
    await typeAsk(page, "统计各客户类型的数量", { delay: 55 });
    mark("typed");
    await wait(400);
    await page.locator(".input-field").press("Enter");
    mark("sent");
    await page.locator(".result-table").first().waitFor({ timeout: 180_000 });
    mark("table");
    await wait(4500);
    mark("settled");
  },

  async notice(page, mark) {
    await ready(page);
    await ask(page, "统计各客户类型的数量", { settle: 1200 });
    await wait(700);
    mark("start");
    await typeAsk(page, "统计风险等级为'高风险'的客户数量", { delay: 60 });
    await wait(300);
    await page.locator(".input-field").press("Enter");
    mark("sent");
    await page.locator(".message.assistant").last().waitFor({ timeout: 180_000 });
    mark("answered");
    await wait(1200);
    await tap(page, ".report-btn", { pause: 500 });
    mark("report");
    await page.locator(".report-h2, .report-h3").first().waitFor({ timeout: 180_000 });
    mark("report-done");
    await wait(3000);
    mark("settled");
  },

  async tqa(page, mark) {
    await ready(page);
    await wait(600);
    mark("start");
    await tap(page, ".mode-btn:has-text('表格题库')", { pause: 1000 });
    await page.locator(".tqa3-task-card").first().waitFor({ timeout: 60_000 });
    mark("tasks");
    await wait(1500);
    await tap(page, ".tqa3-task-card", { pause: 1000 });
    mark("task-in");
    await page.locator(".tqa3-random-btn").waitFor({ timeout: 60_000 });
    await wait(900);
    await tap(page, ".tqa3-random-btn", { pause: 1500 });
    mark("random");
    await page.locator(".tqa3-ask-btn").waitFor({ timeout: 90_000 });
    await wait(900);
    await tap(page, ".tqa3-ask-btn", { pause: 1200 });
    mark("asked");
    await page.locator(".tqa3-answer-text").first().waitFor({ timeout: 180_000 });
    mark("answer");
    await wait(3500);
    mark("settled");
  },

  async domain(page, mark) {
    await ready(page);
    await page.locator(".result-toggle-btn").click();
    await wait(500);
    await ask(page, "统计各客户类型的数量", { settle: 1500 });
    await wait(700);
    mark("start");
    await tap(page, ".app-domain-trigger", { pause: 1200 });
    mark("open");
    await wait(1000);
    const item = page.locator(".app-domain-dropdown button").filter({ hasText: "通信" });
    if (await item.count()) await item.first().click();
    else await page.locator(".app-domain-mask").click({ position: { x: 30, y: 30 } });
    await wait(1200);
    mark("switched");
    await typeAsk(page, "这个数据库有多少张表", { delay: 55 });
    await wait(400);
    await page.locator(".input-field").press("Enter");
    mark("sent");
    await page.locator(".message.assistant").last().waitFor({ timeout: 180_000 });
    await wait(4500);
    mark("settled");
  },
};

async function video(which) {
  const flow = FLOWS[which];
  if (!flow) { console.log("flows:", Object.keys(FLOWS).join(", ")); return; }
  const { browser, ctx, page } = await boot({ video: true });
  const t0 = Date.now();
  const marks = {};
  const mark = (k) => { marks[k] = Date.now() - t0; console.log(`  mark ${k} @${(marks[k] / 1000).toFixed(2)}s`); };
  try {
    await flow(page, mark);
  } catch (e) {
    console.log("FLOW ERROR:", e.message.split("\n")[0]);
  }
  const v = page.video();
  await ctx.close();                 // 关闭上下文才会落盘，此时浏览器仍需存活
  const dest = path.join(VID_DIR, which + ".webm");
  if (v) {
    await v.saveAs(dest);
    console.log(`  video ${which}.webm ${(fs.statSync(dest).size / 1024).toFixed(0)}KB`);
  }
  await browser.close();
  fs.writeFileSync(path.join(VID_DIR, which + ".json"), JSON.stringify(marks, null, 1));
}

const cmd = process.argv[2] || "still";
const t0 = Date.now();
try {
  if (cmd === "still") await still();
  else if (cmd === "hero") await still({ heroOnly: true });
  else if (cmd === "video") await video(process.argv[3] || "ask");
  else if (cmd === "report") await reportN(Number(process.argv[3] || 3), process.argv[4], process.argv[5] || "s4-report");
  else if (cmd === "probe") {
    const { browser, page } = await boot();
    await ready(page);
    await page.screenshot({ path: path.join(SHOT_DIR, "_probe.png") });
    await browser.close();
  } else console.log("unknown cmd", cmd);
} finally {
  console.log(`done in ${((Date.now() - t0) / 1000).toFixed(1)}s`);
}
