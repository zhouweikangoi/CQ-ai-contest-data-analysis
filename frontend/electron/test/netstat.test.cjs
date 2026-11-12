/**
 * netstat 解析 — 纯 Node 单测
 */
const test = require("node:test");
const assert = require("node:assert/strict");

const { parseListeners, addrPort } = require("../lib/netstat.cjs");

// 真实 netstat -ano 的排版（含中英文表头与空行）
const SAMPLE = `
活动连接

  协议  本地地址          外部地址        状态           PID
  TCP    0.0.0.0:8000           0.0.0.0:0              LISTENING       1234
  TCP    127.0.0.1:80001        0.0.0.0:0              LISTENING       9999
  TCP    127.0.0.1:5173         0.0.0.0:0              LISTENING       5678
  TCP    127.0.0.1:5173         127.0.0.1:61000        ESTABLISHED     5678
  TCP    [::]:8000              [::]:0                 LISTENING       1235
  UDP    0.0.0.0:5353           *:*                                    9012
`;

test("只返回目标端口的监听 PID", () => {
  assert.deepEqual(parseListeners(SAMPLE, 8000).sort(), ["1234", "1235"].sort());
  assert.deepEqual(parseListeners(SAMPLE, 5173), ["5678"]);
});

test("端口子串不会被误匹配（:8000 不吃 :80001）", () => {
  const pids = parseListeners(SAMPLE, 8000);
  assert.ok(!pids.includes("9999"), "80001 的进程不能被当成 8000");
});

test("非 LISTENING 的连接不杀", () => {
  const onlyEstablished = `
  TCP    127.0.0.1:5173    127.0.0.1:61000    ESTABLISHED    5678
  `;
  assert.deepEqual(parseListeners(onlyEstablished, 5173), []);
});

test("同一 PID 监听 IPv4+IPv6 只返回一次", () => {
  const dup = `
  TCP    0.0.0.0:8000    0.0.0.0:0    LISTENING    1234
  TCP    [::]:8000       [::]:0       LISTENING    1234
  `;
  assert.deepEqual(parseListeners(dup, 8000), ["1234"]);
});

test("PID 不是数字的行被丢弃（原实现会把尾部字段直接送给 taskkill）", () => {
  const junk = `
  TCP    0.0.0.0:8000    0.0.0.0:0    LISTENING    <unknown>
  系统找不到指定的路径。
  `;
  assert.deepEqual(parseListeners(junk, 8000), []);
});

test("空输入 / null / 非字符串不抛异常", () => {
  for (const v of ["", null, undefined, 123]) {
    assert.deepEqual(parseListeners(v, 8000), []);
  }
});

test("列数不足的行安全跳过", () => {
  assert.deepEqual(parseListeners("TCP  0.0.0.0:8000", 8000), []);
});

test("addrPort 解析 IPv4 / IPv6 / 通配", () => {
  assert.equal(addrPort("127.0.0.1:8000"), 8000);
  assert.equal(addrPort("0.0.0.0:80"), 80);
  assert.equal(addrPort("[::]:8000"), 8000);
  assert.equal(addrPort("[::1]:5432"), 5432);
  assert.equal(addrPort("*:*"), null);
  assert.equal(addrPort("no-port"), null);
});
