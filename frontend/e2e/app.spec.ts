import { test, expect, Page } from "@playwright/test";

/** 注册并自动登录（注册后自动登录），返回用户名 */
async function registerAndLogin(page: Page): Promise<string> {
  const username = `e2e_${Date.now()}_${Math.floor(Math.random() * 1000)}`;
  await page.goto("/");
  await page.locator(".login-tab", { hasText: "注册" }).click();
  const inputs = page.locator(".login-input");
  await inputs.nth(0).fill(username);
  await inputs.nth(1).fill("test-pass-123");
  await inputs.nth(2).fill("test-pass-123");
  await page.locator(".login-btn").click();
  // 登录成功后侧边栏出现
  await expect(page.locator(".session-sidebar")).toBeVisible();
  await expect(page.locator(".sidebar-user .user-name")).toHaveText(username);
  return username;
}

test.describe("智能数据分析系统 E2E", () => {
  test("注册登录后进入系统并显示侧边栏", async ({ page }) => {
    await registerAndLogin(page);
    await expect(page.locator(".session-title")).toHaveText("历史会话");
    await expect(page.getByRole("button", { name: "数据问答" })).toHaveClass(/active/);
  });

  test("提问自然语言问题得到查询结果并自动创建会话", async ({ page }) => {
    await registerAndLogin(page);
    await page.locator(".input-field").fill("统计各客户类型的数量");
    await page.locator(".input-field").press("Enter");

    // 等待结果渲染（结果表格 或 统计卡）
    await expect(page.locator(".message.assistant").first()).toBeVisible({
      timeout: 90_000,
    });
    // 查询成功 → 会话自动创建并出现在侧边栏
    await expect(page.locator(".session-item").first()).toBeVisible();
    // 结果区出现表格或统计卡
    const hasTable = await page.locator(".result-table").count();
    const hasCards = await page.locator(".overview-cards").count();
    expect(hasTable + hasCards).toBeGreaterThan(0);
  });

  test("表格题库随机出题并显示答案", async ({ page }) => {
    await registerAndLogin(page);
    await page.getByRole("button", { name: "表格题库" }).click();
    // 三层题库 UI：任务卡片 → 进入第一层
    await expect(page.locator(".tqa3-task-card").first()).toBeVisible({
      timeout: 30_000,
    });
    await page.locator(".tqa3-task-card").first().click();
    // 随机出题 → 进入详情预览
    await expect(page.locator(".tqa3-random-btn")).toBeEnabled({
      timeout: 30_000,
    });
    await page.locator(".tqa3-random-btn").click();
    // 预览加载后点"AI 作答"
    await expect(page.locator(".tqa3-ask-btn")).toBeVisible({ timeout: 30_000 });
    await page.locator(".tqa3-ask-btn").click();
    await expect(page.locator(".tqa3-answer-text").first()).toBeVisible({
      timeout: 90_000,
    });
    await expect(page.locator(".tqa3-answer-text").first()).not.toHaveText("");
  });

  test("暗色模式切换生效", async ({ page }) => {
    await registerAndLogin(page);
    const html = page.locator("html");
    const initial = (await html.getAttribute("data-theme")) || "light";
    const next = initial === "dark" ? "light" : "dark";
    await page.locator(".theme-toggle-btn").click();
    await expect(html).toHaveAttribute("data-theme", next);
    // 切回并持久化到 localStorage
    await page.locator(".theme-toggle-btn").click();
    await expect(html).toHaveAttribute("data-theme", initial);
    await expect(page.evaluate(() => localStorage.getItem("theme"))).resolves.toBe(initial);
  });

  test("会话新建、切换与删除", async ({ page }) => {
    await registerAndLogin(page);
    // 新建两个会话（按更新时间倒序：最新的在最上）
    await page.locator(".session-new-btn").click();
    await expect(page.locator(".session-item")).toHaveCount(1);
    await page.locator(".session-new-btn").click();
    await expect(page.locator(".session-item")).toHaveCount(2);
    // 点击第 2 个（先创建的）→ active 态切换
    await page.locator(".session-item").nth(1).click();
    await expect(page.locator(".session-item").nth(1)).toHaveClass(/active/);
    // 删除第 2 个 → 列表剩 1 项
    await page.locator(".session-item").nth(1).locator(".session-item-del").click();
    await expect(page.locator(".session-item")).toHaveCount(1);
  });

  test("性能监控面板展示概览与趋势", async ({ page }) => {
    await registerAndLogin(page);
    await page.getByRole("button", { name: "性能监控" }).click();
    await expect(page.locator(".metrics-title")).toHaveText(/性能监控/);
    // 概览卡（请求总数等 5 项）
    await expect(page.locator(".metrics-card")).toHaveCount(5);
    // 趋势图区域出现（有历史数据时渲染 ECharts）
    await expect(page.locator(".chart-title").first()).toBeVisible();
  });

  test("悬浮球助手提问并展示结果", async ({ page }) => {
    await registerAndLogin(page);
    // 打开悬浮球
    await page.locator(".floating-ball").click();
    await expect(page.locator(".floating-panel")).toBeVisible();
    // 提问（窄问题 → 直接出表格）
    await page.locator(".floating-panel .input-field").fill("统计各客户类型的数量");
    await page.locator(".floating-panel .input-field").press("Enter");
    // 等待助手消息 + 结果表格
    await expect(page.locator(".floating-panel .message.assistant").first()).toBeVisible({
      timeout: 90_000,
    });
    await expect(page.locator(".floating-panel .result-table").first()).toBeVisible({
      timeout: 60_000,
    });
    // 收起（队友版圆形关闭按钮）
    await page.locator(".floating-close-btn[title='收起面板']").click();
    await expect(page.locator(".floating-ball")).toBeVisible();
  });

  test("悬浮球历史会话列表：新建、切换与删除", async ({ page }) => {
    await registerAndLogin(page);
    // 打开悬浮球
    await page.locator(".floating-ball").click();
    await expect(page.locator(".floating-panel")).toBeVisible();
    // 打开历史会话（登录态 → 直接显示会话列表；限定在 overlay 内避免与网页端侧边栏冲突）
    await page.locator(".floating-icon-btn[title='历史会话']").click();
    const faSessions = page.locator(".fa-fullscreen-overlay .session-list");
    await expect(page.locator(".fa-fullscreen-overlay")).toBeVisible();
    await expect(faSessions).toBeVisible();
    // 新建会话 → 列表出现 1 项
    await faSessions.locator(".session-new-btn").click();
    await expect(faSessions.locator(".session-item")).toHaveCount(1);
    // 点击切换 → overlay 关闭（切换成功）
    await faSessions.locator(".session-item").first().click();
    await expect(page.locator(".fa-fullscreen-overlay")).not.toBeVisible();
    // 删除该会话 → 列表清空
    await page.locator(".floating-icon-btn[title='历史会话']").click();
    const faSessions2 = page.locator(".fa-fullscreen-overlay .session-list");
    await faSessions2.locator(".session-item").first().locator(".session-item-del").click();
    await expect(faSessions2.locator(".session-item")).toHaveCount(0);
    // 关闭 overlay（否则盖住头部按钮）
    await page.locator(".fa-fullscreen-overlay .floating-icon-btn[title='关闭']").click();
    await expect(page.locator(".fa-fullscreen-overlay")).not.toBeVisible();
    // 用户中心：显示当前登录用户名 + 可关闭
    await page.locator(".floating-icon-btn[title^='用户：']").click();
    await expect(page.locator(".fa-user-name")).toBeVisible();
    await page.locator(".fa-fullscreen-overlay .floating-icon-btn[title='关闭']").click();
    await expect(page.locator(".fa-fullscreen-overlay")).not.toBeVisible();
  });

  test("悬浮球暗色主题切换生效", async ({ page }) => {
    await registerAndLogin(page);
    await page.locator(".floating-ball").click();
    await expect(page.locator(".floating-panel")).toBeVisible();
    const html = page.locator("html");
    const initial = (await html.getAttribute("data-theme")) || "light";
    const next = initial === "dark" ? "light" : "dark";
    await page.locator(".floating-icon-btn[title='切换明暗主题']").click();
    await expect(html).toHaveAttribute("data-theme", next);
  });
});
