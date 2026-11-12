/**
 * app:// 协议路径解析 — 纯 Node 单测
 */
const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("path");

const {
  normalizeAppPath, resolveStaticPath, isApiPath, hasRequestBody,
} = require("../lib/appurl.cjs");

const DIST = path.resolve("E:/app/dist");

test("app://xxx.html 的 hostname 被还原成路径", () => {
  // 标准协议下 app://backend-offline.html → hostname=backend-offline.html, pathname="/"
  assert.equal(normalizeAppPath("backend-offline.html", "/"), "/backend-offline.html");
  assert.equal(normalizeAppPath("index.html", ""), "/index.html");
  // 真实路径不能被覆盖
  assert.equal(normalizeAppPath("ignored", "/assets/app.js"), "/assets/app.js");
  // 无 hostname 时兜底为根
  assert.equal(normalizeAppPath("", ""), "/");
});

test("根路径映射到 index.html", () => {
  assert.equal(resolveStaticPath(DIST, "/").filePath, path.join(DIST, "index.html"));
  assert.equal(resolveStaticPath(DIST, "").filePath, path.join(DIST, "index.html"));
});

test("普通静态资源正常解析", () => {
  const r = resolveStaticPath(DIST, "/assets/index-abc123.js");
  assert.equal(r.ok, true);
  assert.equal(r.filePath, path.join(DIST, "assets", "index-abc123.js"));
});

test("中文与空格文件名能正确解码", () => {
  const r = resolveStaticPath(DIST, "/%E6%8A%A5%E5%91%8A%20v1.html");
  assert.equal(r.ok, true);
  assert.equal(r.filePath, path.join(DIST, "报告 v1.html"));
});

test("路径穿越被拦截（../）", () => {
  const r = resolveStaticPath(DIST, "/../../secret.txt");
  assert.equal(r.ok, false);
  assert.equal(r.reason, "escape");
});

test("同前缀兄弟目录不能被读到（原 startsWith 判据的漏洞）", () => {
  // <parent>/dist 与 <parent>/dist_evil 是兄弟目录，
  // 规范化后 "<parent>/dist_evil/x".startsWith("<parent>/dist") === true
  const evil = path.join("..", "dist_evil", "secret.txt");
  const r = resolveStaticPath(DIST, "/" + evil);
  assert.equal(r.ok, false, "同前缀目录必须判为越界");
  assert.equal(r.reason, "escape");
});

test("绝对路径注入不会跳出 dist", () => {
  for (const bad of ["/C:/Windows/win.ini", "/etc/passwd", "//server/share/x"]) {
    const r = resolveStaticPath(DIST, bad);
    if (r.ok) {
      const rel = path.relative(DIST, r.filePath);
      assert.ok(!rel.startsWith("..") && !path.isAbsolute(rel),
        `${bad} 解析出了 dist 之外的路径: ${r.filePath}`);
    }
  }
});

test("畸形百分号编码返回 bad-encoding 而不是抛异常", () => {
  const r = resolveStaticPath(DIST, "/a%zz.js");
  assert.equal(r.ok, false);
  assert.equal(r.reason, "bad-encoding");
});

test("API 路径判定只认 /api/ 前缀", () => {
  assert.equal(isApiPath("/api/ask"), true);
  assert.equal(isApiPath("/api"), false);
  assert.equal(isApiPath("/assets/api.js"), false);
  assert.equal(isApiPath(null), false);
});

test("只有写方法才带 body", () => {
  assert.equal(hasRequestBody("POST"), true);
  assert.equal(hasRequestBody("put"), true);
  assert.equal(hasRequestBody("PATCH"), true);
  assert.equal(hasRequestBody("GET"), false);
  assert.equal(hasRequestBody("HEAD"), false);
});
