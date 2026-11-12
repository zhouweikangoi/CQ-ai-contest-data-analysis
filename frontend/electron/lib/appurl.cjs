/**
 * app:// 自定义协议的路径解析 — 纯函数，不依赖 Electron 运行时
 *
 * 这段逻辑同时承担两件事：
 *   1. 把 app://index.html 还原成 /index.html（标准协议会把 xxx.html 当 hostname，
 *      pathname 变成空的——不还原就会一律命中 index.html，backend-offline.html
 *      永远加载不出来）
 *   2. 静态文件路径穿越防护
 *
 * 第 2 点原实现有真漏洞：用 `filePath.startsWith(distDir)` 判越界，
 * distDir 末尾没有分隔符，`../dist_evil/x` 规范化后是 `<parent>/dist_evil/x`，
 * 前缀仍然是 `<parent>/dist`，检查通过 → 可读 dist 的同前缀兄弟目录。
 * 正确做法是 path.relative 后判断是否以 .. 开头。
 */
const path = require("path");

/**
 * app:// 的 hostname 会被当成文件名。app://a.html → hostname="a.html", pathname="/"。
 * 只在 pathname 为空/根时还原，避免把真实路径覆盖掉。
 */
function normalizeAppPath(hostname, pathname) {
  const p = pathname || "";
  if (hostname && (p === "/" || p === "")) return "/" + hostname;
  return p || "/";
}

/**
 * 把 URL 路径解析为 dist 目录内的绝对文件路径。
 *
 * @param {string} distDir dist 根目录（绝对路径）
 * @param {string} pathname 归一化后的 URL 路径（已过 normalizeAppPath）
 * @returns {{ok:true, filePath:string} | {ok:false, reason:"bad-encoding"|"escape"}}
 */
function resolveStaticPath(distDir, pathname) {
  let decoded;
  try {
    decoded = decodeURIComponent(pathname || "/");
  } catch {
    // 畸形百分号编码（如 /a%zz）会让 decodeURIComponent 抛 URIError，
    // 原实现没接住 → 整个 protocol handler 抛异常，请求挂起
    return { ok: false, reason: "bad-encoding" };
  }

  // 根路径 → index.html
  if (decoded === "/" || decoded === "") {
    return { ok: true, filePath: path.join(distDir, "index.html") };
  }

  // 去掉前导斜杠再 resolve：path.resolve(dir, "/etc/passwd") 会重置成
  // 盘符根，必须当相对路径处理
  const rel = decoded.replace(/^\/+/, "");
  const filePath = path.resolve(distDir, rel);

  const r = path.relative(distDir, filePath);
  // 越界判据：相对路径以 .. 开头，或指向另一个盘（path.relative 返回绝对路径）
  if (r === "" ) return { ok: true, filePath };
  if (r.startsWith("..") || path.isAbsolute(r)) {
    return { ok: false, reason: "escape" };
  }
  return { ok: true, filePath };
}

/** 是否为需要转发到后端的 API 请求 */
function isApiPath(pathname) {
  return String(pathname || "").startsWith("/api/");
}

/** 需要携带 body 的方法（GET/HEAD 不能带 body，否则 undici 会报错） */
function hasRequestBody(method) {
  return ["POST", "PUT", "PATCH"].includes(String(method || "").toUpperCase());
}

module.exports = { normalizeAppPath, resolveStaticPath, isApiPath, hasRequestBody };
