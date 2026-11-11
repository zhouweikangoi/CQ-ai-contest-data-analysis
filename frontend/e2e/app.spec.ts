import { test, expect, Page } from "@playwright/test";

/**
 * 网页版 E2E（vite dev + 浏览器）
 *
 * 历史教训：这套用例曾按「注册登录 → 侧边栏 → 悬浮球」的桌面版流程编写，
 * 而网页端精简后改为默认直入（游客态）、无登录界面、无侧边栏与悬浮球，
 * 结果 9 条用例全部在第一步 `waiting for .login-tab` 上超时——**测试还在跑，
 * 但验证的是一个已经不存在的界面**，这比没有测试更危险（会让人误以为前端有覆盖）。
 *
 * 现在只保留当前网页版真实存在、且能端到端验证的路径：
 *   1. 首屏与导航渲染
 *   2. 自然语言提问 → 真实 Text2SQL 链路 → 结果渲染（真实 LLM，耗时较长）
 *   3. 表格题库三层流程（任务卡片 → 随机出题 → AI 作答）
 *   4. 暗色模式切换与 localStorage 持久化
 *   5. 上传入口与文件类型限制
 *
 * 桌面端专属能力（会话侧边栏、悬浮球、性能监控面板）不在本套件内，
 * 它们只在 Electron 构建中出现，需另行用桌面端手工/专用用例验证。
 */

async function enterApp(page: Page) {
  await page.goto("/");
  // 网页版默认直入，无需登录；等首屏输入框可用即视为就绪
  await expect(page.locator(".input-field")).toBeVisible({ timeout: 30_000 });
  await expect(page.locator("h1").first()).toContainText("智能数据分析系统");
}

test.describe("网页版核心链路", () => {
  test("首屏渲染：标题、导航与输入框就绪", async ({ page }) => {
    await enterApp(page);
    await expect(page.getByRole("button", { name: "数据问答" })).toBeVisible();
    await expect(page.getByRole("button", { name: "表格题库" })).toBeVisible();
    // 游客态标识（无登录界面）
    await expect(page.locator(".login-tab")).toHaveCount(0);
  });

  test("自然语言提问得到查询结果", async ({ page }) => {
    await enterApp(page);
    // 前置：新会话不应已有任何助手消息（否则下面的断言会被引导页元素蒙混过关）
    await expect(page.locator(".message.assistant")).toHaveCount(0);
    await expect(page.locator(".result-table")).toHaveCount(0);

    await page.locator(".input-field").fill("统计各客户类型的数量");
    await page.locator(".input-field").press("Enter");

    // 真实链路：SSE → RAG 检索（首次调用要加载 bge-m3 + reranker，冷启动约 15-25s）
    await expect(page.locator(".message.assistant").first()).toBeVisible({ timeout: 30_000 });
    // 必须真的出结果表格，不能只出现「生成中」气泡
    await expect(page.locator(".result-table").first()).toBeVisible({ timeout: 120_000 });
    await expect(page.locator(".message.assistant").first()).not.toContainText("生成中");
  });

  test("表格题库：任务卡片 → 随机出题 → AI 作答", async ({ page }) => {
    await enterApp(page);
    await page.getByRole("button", { name: "表格题库" }).click();

    // 三层题库：任务类型卡片
    await expect(page.locator(".tqa3-task-card").first()).toBeVisible({ timeout: 30_000 });
    expect(await page.locator(".tqa3-task-card").count()).toBe(3);

    // 进入第一层 → 随机出题
    await page.locator(".tqa3-task-card").first().click();
    await expect(page.locator(".tqa3-random-btn")).toBeEnabled({ timeout: 30_000 });
    await page.locator(".tqa3-random-btn").click();

    // 预览加载后 AI 作答
    await expect(page.locator(".tqa3-ask-btn")).toBeVisible({ timeout: 30_000 });
    await page.locator(".tqa3-ask-btn").click();
    const answer = page.locator(".tqa3-answer-text").first();
    await expect(answer).toBeVisible({ timeout: 90_000 });
    await expect(answer).not.toHaveText("");
  });

  test("暗色模式切换并持久化", async ({ page }) => {
    await enterApp(page);
    const html = page.locator("html");
    const initial = (await html.getAttribute("data-theme")) || "light";
    const next = initial === "dark" ? "light" : "dark";

    await page.locator(".theme-toggle-btn").click();
    await expect(html).toHaveAttribute("data-theme", next);
    await expect(page.evaluate(() => localStorage.getItem("theme"))).resolves.toBe(next);

    await page.locator(".theme-toggle-btn").click();
    await expect(html).toHaveAttribute("data-theme", initial);
  });

  test("上传入口存在且限制文件类型", async ({ page }) => {
    await enterApp(page);
    // 文件输入是点击「上传数据」后才挂载的，不能一上来就找
    await page.getByRole("button", { name: /上传数据|上传/ }).click();
    const input = page.locator("input[type='file']");
    await expect(input).toHaveCount(1, { timeout: 15_000 });
    const accept = (await input.getAttribute("accept")) || "";
    // 至少要声明支持 Excel / CSV，否则用户选不到文件
    expect(accept.toLowerCase()).toMatch(/\.csv|\.xlsx|\.xls|text\/csv/);
  });
});
