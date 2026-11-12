/**
 * netstat 输出解析 — 纯函数，不依赖 Electron 运行时
 *
 * 用途：退出桌面端时按端口杀干净后端(8000)/前端(5173)，覆盖
 * uvicorn --reload 的孙进程和 bat 单独开的 cmd 窗口。
 *
 * 原实现是 `line.trim().split(/\s+/).pop()` 取行末字段当 PID，有两个问题：
 *   1. 不校验是不是数字——findstr 匹配到非 netstat 行（错误提示）时会
 *      拼出垃圾 PID 交给 taskkill
 *   2. `findstr :8000` 是子串匹配，`:80001` 的行也会被捞进来
 * 这里改成按列解析 + 端口精确比对。
 *
 * 兼容两种输出：
 *   TCP    127.0.0.1:8000    0.0.0.0:0    LISTENING    1234
 *   TCP    [::]:8000         [::]:0       LISTENING    5678
 *   UDP    0.0.0.0:5353       *:*                       9012   ← UDP 无状态列
 */

/** 从 "127.0.0.1:8000" / "[::]:8000" / "0.0.0.0:8000" 取端口号 */
function addrPort(addr) {
  const s = String(addr || "");
  const i = s.lastIndexOf(":");
  if (i < 0) return null;
  const tail = s.slice(i + 1);
  return /^\d+$/.test(tail) ? Number(tail) : null;
}

/**
 * 解析 netstat -ano 输出，返回监听指定端口的 PID（去重、保持出现顺序）。
 *
 * @param {string} output netstat 原始输出
 * @param {number} port 目标端口
 * @returns {string[]} PID 列表
 */
function parseListeners(output, port) {
  const seen = new Set();
  const pids = [];
  for (const line of String(output || "").split(/\r?\n/)) {
    const cols = line.trim().split(/\s+/);
    if (cols.length < 4) continue;
    const proto = cols[0].toUpperCase();
    if (proto !== "TCP" && proto !== "UDP") continue;

    // TCP: proto local foreign state pid  → 5 列
    // UDP: proto local foreign pid       → 4 列
    let local, state, pid;
    if (proto === "TCP") {
      if (cols.length < 5) continue;
      [, local, , state, pid] = cols;
      if (state.toUpperCase() !== "LISTENING") continue;
    } else {
      [, local, , pid] = cols; // UDP 无 LISTENING 状态，全算
    }
    if (!/^\d+$/.test(pid)) continue;
    if (addrPort(local) !== Number(port)) continue;
    if (seen.has(pid)) continue;
    seen.add(pid);
    pids.push(pid);
  }
  return pids;
}

module.exports = { parseListeners, addrPort };
