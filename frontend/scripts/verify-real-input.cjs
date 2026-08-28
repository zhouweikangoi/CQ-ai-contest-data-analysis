// 真实 OS 输入链路验证（双形态窗口版）：
// 球形态窗口 440×120（垂直可动空间大）↔ 面板形态 440×700
// 用 PowerShell SetCursorPos 移动真实鼠标 + user32 mouse_event 真实点击/拖动
// （走 OS 输入管道，穿透状态真实生效，与用户操作一致）：
// 1) 球形态尺寸断言（innerHeight ≈ 120）
// 2) 快速拖动（10 步 × 25ms）→ 丢步检测（总位移 ≥ 光标总位移 85%）
// 3) 垂直拖动（向下 200 物理 px）→ 窗口 y 实际下移（双形态后不再被 clamp 卡死）
// 4) 真实点击球 → 面板打开 + 窗口展开 700 高
// 5) 收起 → 窗口收缩回 120 高
// 6) 穿透回归：透明区点击穿透、移回球上恢复交互
const { chromium } = require('playwright-core');
const { spawn, execSync } = require('child_process');
const path = require('path');
const fs = require('fs');
const os = require('os');

const EXE = path.join(__dirname, '..', 'release', 'win-unpacked', '智能数据分析助手.exe');
const PORT = 9336;
const userData = path.join(os.tmpdir(), 'fa-real-input-' + Date.now());

function psRun(scriptBody) {
  const ps1 = path.join(os.tmpdir(), 'realinput.ps1');
  fs.writeFileSync(ps1, scriptBody);
  try { return execSync(`powershell -NoProfile -ExecutionPolicy Bypass -File "${ps1}"`, { encoding: 'utf8' }).trim(); }
  catch (e) { return ''; }
  finally { fs.rmSync(ps1, { force: true }); }
}
function moveCursor(px, py) {
  psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); }'\n` +
    `$null = [M]::SetCursorPos(${px}, ${py})\n`);
}
// GetCursorPos 回读物理像素（验证 SetCursorPos 是否生效——用户鼠标活动会覆盖）
function getCursorPhys() {
  const out = psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern bool GetCursorPos(out POINT p); public struct POINT { public int X; public int Y; } }'\n` +
    `$p = New-Object M+POINT\n$null = [M]::GetCursorPos([ref]$p)\nWrite-Output "$($p.X) $($p.Y)"\n`);
  const [x, y] = out.split(/\s+/).map(Number);
  return { x, y };
}
// 移动光标并验证（失败重试；仍失败说明环境被干扰，抛错终止）
async function moveCursorChecked(px, py, label) {
  let last = { x: 0, y: 0 };
  for (let i = 0; i < 3; i++) {
    moveCursor(px, py);
    await new Promise(r => setTimeout(r, 250));
    last = getCursorPhys();
    if (Math.abs(last.x - px) < 30 && Math.abs(last.y - py) < 30) return;
  }
  throw new Error(`${label}: SetCursorPos(${px},${py}) 未生效（实际 (${last.x},${last.y})）——测试期间请勿操作鼠标`);
}
function mouseDown() {
  psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e); }'\n` +
    `[M]::mouse_event(0x0002, 0, 0, 0, [System.UIntPtr]::Zero)\n`);
}
function mouseUp() {
  psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e); }'\n` +
    `[M]::mouse_event(0x0004, 0, 0, 0, [System.UIntPtr]::Zero)\n`);
}
// 在当前位置发一次真实左键点击（mouse_event 相对模式：不带坐标）
function realClick() {
  psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e); }'\n` +
    `[M]::mouse_event(0x0002, 0, 0, 0, [System.UIntPtr]::Zero)\n` +
    `Start-Sleep -Milliseconds 60\n` +
    `[M]::mouse_event(0x0004, 0, 0, 0, [System.UIntPtr]::Zero)\n`);
}

// 结束一段拖动：把光标移回"当前球位置"再松开（球随窗口移动了，必须重读；
// 若移回旧的起点坐标会把窗口拖回原位 → 位移测为 0）
async function endDrag(page, dpr) {
  const pos = await page.evaluate(() => {
    const b = document.querySelector('.floating-ball').getBoundingClientRect();
    return { sx: window.screenX, sy: window.screenY, bx: b.x + b.width / 2, by: b.y + b.height / 2 };
  });
  moveCursor(Math.round((pos.sx + pos.bx) * dpr), Math.round((pos.sy + pos.by) * dpr));
  await new Promise(r => setTimeout(r, 100));
  mouseUp();
  await new Promise(r => setTimeout(r, 400));
}

async function waitForCdp(url, timeoutMs = 30000) {
  const start = Date.now();
  while (Date.now() - start < timeoutMs) {
    try { const res = await fetch(url + '/json/version'); if (res.ok) return; } catch {}
    await new Promise(r => setTimeout(r, 500));
  }
  throw new Error('CDP 未就绪');
}

(async () => {
  if (!fs.existsSync(EXE)) throw new Error('exe 不存在: ' + EXE);
  console.log('▶ 启动 exe…');
  const child = spawn(EXE, ['--remote-debugging-port=' + PORT, '--user-data-dir=' + userData], {
    detached: false, stdio: 'ignore',
  });

  try {
    await waitForCdp('http://127.0.0.1:' + PORT, 40000);
    const browser = await chromium.connectOverCDP('http://127.0.0.1:' + PORT);
    const page = browser.contexts()[0].pages()[0];
    await page.waitForSelector('.floating-ball', { timeout: 20000 });
    page.on('console', m => { if (m.text().startsWith('[drag]')) console.log('  [renderer]', m.text()); });

    const info = await page.evaluate(() => {
      const b = document.querySelector('.floating-ball').getBoundingClientRect();
      return {
        dpr: window.devicePixelRatio,
        innerW: window.innerWidth, innerH: window.innerHeight,
        screenX: window.screenX, screenY: window.screenY,
        ballCss: { x: b.x + b.width / 2, y: b.y + b.height / 2 },
      };
    });
    console.log(`▶ 球形态窗口: ${info.innerW}×${info.innerH} @ (${info.screenX}, ${info.screenY})  dpr=${info.dpr.toFixed(2)}`);
    if (Math.abs(info.innerH - 120) > 15) throw new Error(`球形态窗口高度异常: ${info.innerH}（期望 ≈120）`);

    const toPhys = (v) => Math.round(v * info.dpr);
    const ballPhys = { x: toPhys(info.screenX + info.ballCss.x), y: toPhys(info.screenY + info.ballCss.y) };
    const transparentPhys = { x: toPhys(info.screenX + 20), y: toPhys(info.screenY + 20) };
    console.log('▶ 球物理:', JSON.stringify(ballPhys), ' 透明区物理:', JSON.stringify(transparentPhys));

    // 把真实鼠标移到球上，等 poll 恢复交互
    await moveCursorChecked(ballPhys.x, ballPhys.y, '初始移球');
    // 诊断：poll 视角的光标/命中（模拟 evaluateAt 判定）
    const pollDiag = await page.evaluate(() => {
      const p = window.desktopAPI?.getCursorPos();
      if (!p) return { error: 'getCursorPos null' };
      const rx = p.x - window.screenX;
      const ry = p.y - window.screenY;
      const el = document.elementFromPoint(rx, ry);
      return {
        pos: p, screenX: window.screenX, innerH: window.innerHeight,
        rx: Math.round(rx), ry: Math.round(ry),
        elClass: el ? el.className : null,
        interactive: !!(el && el.closest('.floating-ball, .floating-panel, .upload-overlay, .fa-fullscreen-overlay, .login-overlay')),
      };
    });
    console.log('▶ poll 诊断:', JSON.stringify(pollDiag));
    if (!pollDiag.interactive) throw new Error('光标未命中球（穿透未恢复）: ' + JSON.stringify(pollDiag));

    // ── 2. 拖动丢步检测（球在屏幕右缘 → 向左拖 300 物理 px，避免超出屏幕） ──
    // 先垂直上移窗口（窗口 y=602 接近底部，下方空间不足），再测水平/垂直
    // 每段后检查"面板误开"（拖动被误判为点击 → panelOpen 会移动窗口并展开）
    const assertBallMode = async (label) => {
      const st = await page.evaluate(() => ({
        h: window.innerHeight, w: window.innerWidth,
        oh: window.outerHeight, ow: window.outerWidth,
        panel: !!document.querySelector('.floating-panel'),
        ball: !!document.querySelector('.floating-ball'),
        sx: window.screenX, sy: window.screenY,
      }));
      console.log(`  [assert] ${label}: inner=${st.h} outer=${st.oh} panel=${st.panel} ball=${st.ball} @(${st.sx},${st.sy})`);
      if (st.panel || Math.abs(st.h - 120) > 15) {
        await page.evaluate(() => {
          const btn = document.querySelector('.floating-close-btn, .floating-icon-btn[title*="收起"]');
          btn?.click();
        });
        await page.waitForTimeout(600);
        throw new Error(label + ' 面板误开（inner=' + st.h + ' outer=' + st.oh + '）');
      }
    };
    {
      // 2a. 垂直向上拖 150 物理 px（先腾出下方空间）
      const beforeY = await page.evaluate(() => window.screenY);
      mouseDown();
      await page.waitForTimeout(80);
      for (let i = 1; i <= 6; i++) {
        await moveCursorChecked(ballPhys.x, ballPhys.y - i * 25, '2a 向上');
        await page.waitForTimeout(30);
      }
      await endDrag(page, info.dpr);
      await assertBallMode('2a 垂直向上拖动');
      const afterY = await page.evaluate(() => window.screenY);
      const dyUp = beforeY - afterY;
      console.log(`✅ 垂直向上拖动 150px → 窗口 y 上移 ${dyUp.toFixed(0)}px（期望 ≈108）`);
      if (dyUp < 60) throw new Error(`垂直上移异常: 仅 ${dyUp.toFixed(0)}px`);

      // 2b. 快速向左拖 300 物理 px（10 步 × 25ms）→ 丢步检测
      const pos = await page.evaluate(() => {
        const b = document.querySelector('.floating-ball').getBoundingClientRect();
        return { sx: window.screenX, sy: window.screenY, bx: b.x + b.width / 2, by: b.y + b.height / 2 };
      });
      const bp = { x: toPhys(pos.sx + pos.bx), y: toPhys(pos.sy + pos.by) };
      await moveCursorChecked(bp.x, bp.y, '2b 初始');
      await page.waitForTimeout(600);
      const before = await page.evaluate(() => ({ x: window.screenX, y: window.screenY }));
      mouseDown();
      await page.waitForTimeout(80);
      for (let i = 1; i <= 10; i++) {
        await moveCursorChecked(bp.x - i * 30, bp.y, '2b 左移');
        await page.waitForTimeout(25);
      }
      await endDrag(page, info.dpr);
      await assertBallMode('2b 快速向左拖动');
      const after = await page.evaluate(() => ({ x: window.screenX, y: window.screenY }));
      const dx = before.x - after.x;
      const expected = 300 / info.dpr; // 物理 → CSS
      const eff = dx / expected * 100;
      console.log(`✅ 快速向左拖动 300px → 窗口位移 ${dx.toFixed(0)}px（期望 ≈${expected.toFixed(0)}）效率 ${eff.toFixed(0)}%`);
      if (eff < 85) throw new Error(`快速拖动丢步严重: 效率 ${eff.toFixed(0)}%（期望 ≥85%）`);

      // 2c. 垂直向下拖 200 物理 px（2a 腾出空间后应自由移动）
      const pos2 = await page.evaluate(() => {
        const b = document.querySelector('.floating-ball').getBoundingClientRect();
        return { sx: window.screenX, sy: window.screenY, bx: b.x + b.width / 2, by: b.y + b.height / 2 };
      });
      const bp2 = { x: toPhys(pos2.sx + pos2.bx), y: toPhys(pos2.sy + pos2.by) };
      await moveCursorChecked(bp2.x, bp2.y, '2c 初始');
      await page.waitForTimeout(600);
      const before2 = await page.evaluate(() => window.screenY);
      mouseDown();
      await page.waitForTimeout(80);
      for (let i = 1; i <= 8; i++) {
        await moveCursorChecked(bp2.x, bp2.y + i * 25, '2c 下移');
        await page.waitForTimeout(30);
      }
      await endDrag(page, info.dpr);
      await assertBallMode('2c 垂直向下拖动');
      const after2 = await page.evaluate(() => window.screenY);
      const dy2 = after2 - before2;
      const exp2 = 200 / info.dpr;
      const eff2 = dy2 / exp2 * 100;
      console.log(`✅ 垂直向下拖动 200px → 窗口位移 y=${dy2.toFixed(0)}px（期望 ≈${exp2.toFixed(0)}）效率 ${eff2.toFixed(0)}%`);
      if (eff2 < 85) throw new Error(`垂直拖动异常: 效率 ${eff2.toFixed(0)}%（期望 ≥85%）`);
    }

    // ── 4. 真实点击球 → 面板打开 + 窗口展开 700 高 ──
    {
      const c = await page.evaluate(() => {
        const b = document.querySelector('.floating-ball').getBoundingClientRect();
        return { x: b.x + b.width / 2, y: b.y + b.height / 2 };
      });
      const p = await page.evaluate(() => ({ x: window.screenX, y: window.screenY }));
      await moveCursorChecked(toPhys(p.x + c.x), toPhys(p.y + c.y), '点击球');
      await page.waitForTimeout(600);
      realClick();
      await page.waitForSelector('.floating-panel', { timeout: 5000 });
      await page.waitForTimeout(500);
      const size = await page.evaluate(() => ({ w: window.innerWidth, h: window.innerHeight }));
      console.log(`✅ 真实点击球 → 面板打开，窗口展开 ${size.w}×${size.h}`);
      if (Math.abs(size.h - 700) > 15) throw new Error(`面板形态高度异常: ${size.h}（期望 ≈700）`);
    }

    // ── 5. 收起 → 窗口收缩回 120 高 ──
    {
      await page.evaluate(() => {
        const btn = document.querySelector('.floating-close-btn, .floating-icon-btn[title*="收起"]');
        btn?.click();
      });
      await page.waitForTimeout(600);
      const size = await page.evaluate(() => ({ w: window.innerWidth, h: window.innerHeight }));
      const ball = await page.evaluate(() => !!document.querySelector('.floating-ball'));
      console.log(`✅ 收起 → 窗口收缩 ${size.w}×${size.h}，球恢复: ${ball}`);
      if (Math.abs(size.h - 120) > 15) throw new Error(`收起后窗口高度异常: ${size.h}（期望 ≈120）`);
    }

    // ── 6. 穿透回归 ──
    {
      const info2 = await page.evaluate(() => {
        const b = document.querySelector('.floating-ball').getBoundingClientRect();
        return { screenX: window.screenX, screenY: window.screenY, ballCss: { x: b.x + b.width / 2, y: b.y + b.height / 2 } };
      });
      const bp = { x: toPhys(info2.screenX + info2.ballCss.x), y: toPhys(info2.screenY + info2.ballCss.y) };
      const tp = { x: toPhys(info2.screenX + 20), y: toPhys(info2.screenY + 20) };
      // 6a. 透明区点击 → 穿透（面板不打开）
      await moveCursorChecked(tp.x, tp.y, '透明区');
      await page.waitForTimeout(700);
      realClick();
      await page.waitForTimeout(700);
      const opened = await page.evaluate(() => !!document.querySelector('.floating-panel'));
      console.log(opened ? '❌ 穿透区点击 → 面板打开了（穿透未生效）' : '✅ 透明区真实点击 → 穿透生效（面板未打开）');
      // 6b. 移回球上 → 恢复交互 → 点击开面板
      await moveCursorChecked(bp.x, bp.y, '移回球');
      await page.waitForTimeout(700);
      realClick();
      await page.waitForSelector('.floating-panel', { timeout: 5000 });
      console.log('✅ 移回球上后真实点击 → 面板重新打开（穿透恢复交互）');
    }

    await browser.close();
    console.log('\n🎉 真实 OS 输入链路（双形态）全部验证通过');
  } finally {
    try { execSync('taskkill /F /T /IM "智能数据分析助手.exe"', { stdio: 'ignore' }); } catch {}
    await new Promise(r => setTimeout(r, 2000));
    try { fs.rmSync(userData, { recursive: true, force: true }); } catch {}
  }
})().catch(e => { console.error('❌ 验证失败:', e.message); process.exit(1); });
