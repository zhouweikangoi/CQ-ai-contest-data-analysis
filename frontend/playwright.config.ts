import { defineConfig } from "@playwright/test";

/**
 * E2E 测试配置：
 * - 自动启动后端（uvicorn）+ 前端（vite dev）
 * - 真实 LLM 调用（DeepSeek，需 backend/.env 配置 API Key）
 * 运行：npm run test:e2e
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 120_000, // LLM 生成较慢，放宽超时
  expect: { timeout: 60_000 },
  reporter: [["list"]],
  use: {
    baseURL: "http://localhost:5173",
    headless: true,
    // 复用系统已安装的 Edge（免下载浏览器；也可 npx playwright install chromium 后移除）
    channel: "msedge",
  },
  webServer: [
    {
      // 允许用 PYTHON 指定解释器：系统 python 的依赖可能被其他项目污染，
      // 这里指到项目自带的 venv 更稳（默认仍走 PATH 里的 python）
      command: `${process.env.PYTHON ?? "python"} -m uvicorn main:app --host 127.0.0.1 --port 8000`,
      cwd: "../backend",
      url: "http://127.0.0.1:8000/api/health",
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: "npm run dev",
      url: "http://localhost:5173",
      reuseExistingServer: true,
      timeout: 60_000,
    },
  ],
});
