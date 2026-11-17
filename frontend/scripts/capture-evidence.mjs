/**
 * 只读直连的「不可辩驳」证据截图
 *
 * 要回答两个质疑：
 *   1. 你怎么证明不是把数据导进来了？ → 源库改一行，前端不重新导入就能看到
 *   2. 你怎么证明查询是真的直连？   → 服务端指纹 + 本地落地 0 字节
 *
 * 全程走真实后端（127.0.0.1:8000）与真实 PostgreSQL（127.0.0.1:5433/demo），
 * 数据改动是真的 INSERT / DELETE，不是改显示文本。
 *
 *   node scripts/capture-evidence.mjs
 */
import { chromium } from "playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

const BASE = process.env.CAP_BASE || "http://127.0.0.1:5173";
const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.slice(1)), "../..");
const OUT = path.join(ROOT, "ppt_assets/_capture/evidence");
const PY = path.join(ROOT, "backend/venv/Scripts/python.exe");
fs.mkdirSync(OUT, { recursive: true });

// 视口刻意收窄：同样的对话内容落在更少的像素上，投到 PPT 里字才够大。
// 1600 宽时对话区约 790 CSS px、14px 字投到 5 寸宽只有 6pt；1300 宽能把字放到 8pt 以上。
const VIEW = { width: 1300, height: 1010 };
const wait = (ms) => new Promise((r) => setTimeout(r, ms));

const DOMAIN = "生产库";
const QUESTION = "pg_orders 表所有订单的金额总和是多少";
const DEMO_AMOUNT = "888888.88";
const DEMO_ID = 987654;

/** 直接对源库动手：演示「上游变了，我们这边立刻能看见」 */
function sql(statement) {
  const code = `
import psycopg2, sys
c = psycopg2.connect(host='127.0.0.1', port=5433, user='postgres', password='', dbname='demo')
c.autocommit = True
cur = c.cursor()
cur.execute(${JSON.stringify(statement)})
try:
    rows = cur.fetchall()
    print(f"{cur.rowcount}|" + "|".join(",".join(map(str, r)) for r in rows))
except Exception:
    print(f"{cur.rowcount}|")
`;
  const out = execFileSync(PY, ["-c", code], { encoding: "utf-8" }).trim();
  return out;
}

/** sql() 的输出是 `rowcount|列1,列2...`，单行结果里只有一个 `|`，别想当然按位取 */
function parseAgg(s) {
  const bar = s.indexOf("|");
  const cells = s.slice(bar + 1).split(",");
  return { rows: cells[0] ?? "?", sum: cells.slice(1).join(",") || "?" };
}

async function main() {
  // 清掉上次演示残留，保证起点干净
  sql(`DELETE FROM pg_orders WHERE id = ${DEMO_ID}`);
  const before = sql("SELECT count(*), SUM(amount) FROM pg_orders");
  console.log("源库起点:", before);
  const { rows: rowsBefore } = parseAgg(before);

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
  page.on("console", (m) => {
    if (m.type() === "error") console.log("  [console]", m.text().slice(0, 140));
  });

  await page.goto(BASE, { waitUntil: "domcontentloaded" });
  await page.evaluate(() => localStorage.clear());
  await page.reload({ waitUntil: "networkidle" });
  await wait(2200);

  // ── 切到直连域 ──
  await page.locator(".app-domain-trigger").click();
  await wait(800);
  const item = page.locator(".app-domain-item .app-domain-name").filter({ hasText: DOMAIN });
  if (!(await item.count())) throw new Error(`未找到域「${DOMAIN}」`);
  await item.first().click();
  await wait(1600);

  const ask = async () => {
    // 先记下当前消息数：不能拿「页面上有没有结果表」当条件，
    // 上一轮的表格还在，waitFor 会立刻返回，截到一半流式输出的半成品
    const before = await page.locator(".message").count();
    await page.locator(".input-field").fill(QUESTION);
    await wait(300);
    await page.locator(".input-field").press("Enter");
    await page.waitForFunction(
      (n) => {
        const msgs = document.querySelectorAll(".message");
        if (msgs.length <= n) return false;
        const last = msgs[msgs.length - 1];
        const t = last.innerText || "";
        // 有 SQL 结果、且不在「正在生成」状态，才算这一问真正结束
        return /SQL\s*查询/.test(t) && !/正在生成/.test(t);
      },
      before,
      { timeout: 240000 }
    );
    await wait(3000);
  };

  // ── 第 1 问：源库改动之前 ──
  await ask();
  const a1 = await page.locator(".chat-bubble, .message-bubble, .ai-message").allInnerTexts()
    .then((t) => t.join(" ")).catch(() => "");
  console.log("第 1 问答案片段:", a1.replace(/\s+/g, " ").slice(0, 160));
  await page.screenshot({ path: path.join(OUT, "01-before.png") });
  console.log("✓ 01-before.png");

  // ── 只改源库，前端不做任何导入/刷新 ──
  const ins = sql(
    `INSERT INTO pg_orders (id, order_no, amount, paid) ` +
    `VALUES (${DEMO_ID}, gen_random_uuid(), ${DEMO_AMOUNT}, false)`
  );
  console.log("源库 INSERT:", ins);
  const after = sql("SELECT count(*), SUM(amount) FROM pg_orders");
  console.log("源库现值:", after);
  const { rows: rowsAfter } = parseAgg(after);

  // ── 第 2 问：同一页面、同一会话，只按了一次回车 ──
  await ask();

  // 在真实 DOM 上打标注（不改任何数据，只加视觉标记），
  // 坐标由浏览器自己算，避免事后在图片上靠眼估位置
  const markResult = await page.evaluate(
    ({ r1, r2, note }) => {
      const msgs = [...document.querySelectorAll(".message")];
      const ais = msgs.filter((m) => {
        const b = m.querySelector(".message-body");
        return b && /SQL\s*查询/.test(b.innerText);
      });
      const bodies = ais.map((m) => m.querySelector(".message-body"));

      // 徽章只写源库行数，金额交给气泡里的真实答案；数字必须从页面读，
      // 写死的话一旦查询失败，徽章还在报喜，整张证据图就成了假话
      const numOf = (el) => {
        const head = (el?.innerText || "").slice(0, 200).replace(/\d{1,2}:\d{2}/g, " ");
        const m = head.match(/-?\d[\d,]*(?:\.\d+)?/);
        return m ? m[0] : "?";
      };
      const failed = bodies.some((b) => /查询未成功|生成失败|稍后重试/.test(b.innerText));

      const mark = (el, text, color) => {
        if (!el) return;
        el.style.outline = `2px solid ${color}`;
        el.style.outlineOffset = "2px";
        el.style.borderRadius = "10px";
        const tag = document.createElement("div");
        tag.textContent = text;
        Object.assign(tag.style, {
          position: "absolute", right: "8px", top: "8px",
          padding: "4px 10px", borderRadius: "999px",
          background: color, color: "#fff",
          font: "600 13px/1.4 'Microsoft YaHei', sans-serif",
          boxShadow: "0 1px 4px rgba(0,0,0,.18)", whiteSpace: "nowrap",
          zIndex: 9,
        });
        el.style.position = "relative";
        el.appendChild(tag);
      };
      mark(bodies[0], `① 源库 ${r1} 行`, "#2563eb");
      mark(bodies[1], `② 源库 ${r2} 行`, "#dc2626");

      // 在两次提问之间插一条说明带，点明「中间只动了源库」
      const secondUserMsg = msgs.filter((m) => m.classList.contains("user"))[1];
      if (secondUserMsg) {
        const bar = document.createElement("div");
        bar.textContent = note;
        Object.assign(bar.style, {
          margin: "10px 0 6px", padding: "9px 14px",
          borderLeft: "4px solid #dc2626", borderRadius: "6px",
          background: "#fef2f2", color: "#991b1b",
          font: "600 14px/1.5 'Microsoft YaHei', sans-serif",
        });
        secondUserMsg.parentElement.insertBefore(bar, secondUserMsg);
      }
      return { failed, a1: numOf(bodies[0]), a2: numOf(bodies[1]), count: bodies.length };
    },
    {
      r1: rowsBefore, r2: rowsAfter,
      note:
        "↕ 两问之间只做了一件事：在 PostgreSQL 里 INSERT 一笔 ¥888,888.88。" +
        "前端没有上传、没有导入、没有刷新 —— 再问一次，答案自己变了。",
    }
  );
  console.log("页面实测:", JSON.stringify(markResult));

  // 两道闸门，任何一条不过就不出图：宁可没有证据，也不能留一张说谎的图
  if (markResult.failed || markResult.count < 2) {
    throw new Error(
      `第二问没有跑成功（failed=${markResult.failed}, msgs=${markResult.count}），不生成证据图`
    );
  }
  if (markResult.a1 === markResult.a2) {
    throw new Error(
      `两问答案相同（${markResult.a1}），说明读到的不是实时数据，不生成证据图`
    );
  }
  await wait(700);
  await page.screenshot({ path: path.join(OUT, "02-after.png") });
  console.log("✓ 02-after.png");

  // 只裁左侧对话流（两条回答 + 说明带），PPT 上放大后字才够大。
  // 收起三块与论证无关的装饰：SQL 折叠行、5 个追问建议按钮、每条回答下方的
  // 概括卡。它们占掉每条回答一多半高度，收掉后整张图从近正方形变成 1.6:1，
  // 才可能按宽度铺满 PPT（否则被高度卡住，字反而更小）。
  await page.evaluate(() => {
    document.querySelectorAll(".inline-sql, .qa-options, .qa-summary").forEach((el) => {
      el.style.display = "none";
    });
  });
  // 视口拉高，避免第二条回答被窗口底边切掉
  await page.setViewportSize({ width: VIEW.width, height: 1320 });
  await wait(900);
  const convBox = await page.evaluate(() => {
    const msgs = [...document.querySelectorAll(".message")];
    if (!msgs.length) return null;
    const first = msgs[0].getBoundingClientRect();
    const last = msgs[msgs.length - 1].getBoundingClientRect();
    return {
      x: Math.max(0, first.left - 10),
      y: Math.max(0, first.top - 10),
      width: Math.min(800, first.width + 60),
      height: last.bottom - first.top + 24,
    };
  });
  if (convBox && convBox.height > 200) {
    await page.screenshot({
      path: path.join(OUT, "02b-conversation.png"),
      clip: convBox,
    });
    console.log("✓ 02b-conversation.png", JSON.stringify(convBox));
  }

  // ── 直连面板：让界面自己把「没搬数据」说清楚 ──
  await page.click(".upload-btn-header");
  await page.waitForSelector(".upload-panel", { state: "visible" });
  await wait(600);
  await page.locator(".upload-tab", { hasText: "数据库连接" }).click();
  await wait(500);
  await page.locator(".db-type-btn", { hasText: "只读直连" }).click();
  await wait(400);
  await page.locator(".db-type-btn", { hasText: "PostgreSQL" }).click();
  await wait(300);
  await page.getByPlaceholder("127.0.0.1").fill("127.0.0.1");
  await page.locator(".db-port").fill("5433");
  await page.getByPlaceholder("postgres").fill("postgres");
  await page.getByPlaceholder("输入数据库名称").fill("demo");
  await page.locator(".db-live-name").fill("生产库");
  await wait(400);
  await page.locator(".upload-btn", { hasText: "连接并登记" }).click();
  await page.waitForSelector(".live-evidence", { timeout: 90000 });
  await wait(900);
  await page.screenshot({ path: path.join(OUT, "03-evidence-panel.png") });
  console.log("✓ 03-evidence-panel.png");

  // 自证卡单独截一份：PPT 里要放大到能读清每个字
  await page.locator(".live-evidence").screenshot({
    path: path.join(OUT, "04-evidence-card.png"),
  });
  console.log("✓ 04-evidence-card.png");
  console.log("── 自证面板内容 ──");
  console.log((await page.locator(".live-evidence").innerText()).trim());

  // ── 收尾：删掉演示行，别污染演示库 ──
  const del = sql(`DELETE FROM pg_orders WHERE id = ${DEMO_ID}`);
  console.log("清理:", del, "| 现值:", sql("SELECT count(*), SUM(amount) FROM pg_orders"));

  await browser.close();
}

main().catch(async (e) => {
  console.error("截图失败:", e);
  try { sql(`DELETE FROM pg_orders WHERE id = ${DEMO_ID}`); } catch {}
  process.exit(1);
});
