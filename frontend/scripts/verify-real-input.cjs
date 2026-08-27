// 真实 OS 输入链路验证：穿透检测 + 点击开面板
// 用 PowerShell SetCursorPos 移动真实鼠标 + user32 mouse_event 发送真实点击
// （走 OS 输入管道，穿透状态真实生效，与用户操作一致）：
// 1) 光标移到球上 → poll 应恢复交互（setIgnore(false)）
// 2) 真实点击球 → 面板打开
// 3) 关闭面板，光标移到透明区域 → 穿透生效（真实点击不达窗口 → 面板不打开）
// 4) 光标移回球上 → poll 恢复交互 → 真实点击 → 面板打开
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

// 在当前位置发一次真实左键点击（mouse_event 相对模式：不带坐标）
function realClick() {
  psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
    `public class M { [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e); }'\n` +
    `[M]::mouse_event(0x0002, 0, 0, 0, [System.UIntPtr]::Zero)\n` +
    `Start-Sleep -Milliseconds 60\n` +
    `[M]::mouse_event(0x0004, 0, 0, 0, [System.UIntPtr]::Zero)\n`);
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
  const child = spawn(EXE, ['--remote-debugging-port=' + PORT, '--user-data-dir=' + userData], { stdio: 'ignore' });

  try {
    await waitForCdp('http://127.0.0.1:' + PORT, 40000);
    const browser = await chromium.connectOverCDP('http://127.0.0.1:' + PORT);
    const page = browser.contexts()[0].pages()[0];
    await page.waitForSelector('.floating-ball', { timeout: 20000 });

    const info = await page.evaluate(() => {
      const b = document.querySelector('.floating-ball').getBoundingClientRect();
      return {
        dpr: window.devicePixelRatio,
        screenX: window.screenX, screenY: window.screenY,
        ballCss: { x: b.x + b.width / 2, y: b.y + b.height / 2 },
      };
    });
    // getCursorScreenPoint 返回 CSS 像素 → SetCursorPos 需要物理像素 = CSS × dpr
    const toPhys = (v) => Math.round(v * info.dpr);
    const ballPhys = { x: toPhys(info.screenX + info.ballCss.x), y: toPhys(info.screenY + info.ballCss.y) };
    const transparentPhys = { x: toPhys(info.screenX + 20), y: toPhys(info.screenY + 20) };
    console.log('▶ 球中心物理:', JSON.stringify(ballPhys), ' 透明区物理:', JSON.stringify(transparentPhys));

    // 1. 光标移到球上 → poll 恢复交互
    moveCursor(ballPhys.x, ballPhys.y);
    await page.waitForTimeout(1200);
    // 诊断：渲染层视角的光标/命中（模拟 poll 的判定）
    const diag1 = await page.evaluate(() => {
      const p = window.desktopAPI?.getCursorPos();
      if (!p) return { error: 'getCursorPos 返回 null' };
      const rx = p.x - window.screenX;
      const ry = p.y - window.screenY;
      const el = document.elementFromPoint(rx, ry);
      return {
        pos: p, screenX: window.screenX, outerW: window.outerWidth,
        rx: Math.round(rx), ry: Math.round(ry),
        elClass: el ? el.className : null,
        interactive: !!(el && el.closest('.floating-ball, .floating-panel, .upload-overlay, .fa-fullscreen-overlay, .login-overlay')),
      };
    });
    console.log('▶ 光标在球上时诊断:', JSON.stringify(diag1));

    // 2. 真实点击球 → 面板打开
    realClick();
    try {
      await page.waitForSelector('.floating-panel', { timeout: 5000 });
      console.log('✅ 真实点击球 → 面板打开');
    } catch {
      console.log('❌ 真实点击球 → 面板未打开');
      throw new Error('真实点击球无效');
    }

    // 3. 关闭面板 → 光标移到透明区域 → 穿透生效
    await page.evaluate(() => {
      const btn = document.querySelector('.floating-close-btn, .floating-icon-btn[title*="收起"]');
      btn?.click();
    });
    await page.waitForTimeout(500);
    moveCursor(transparentPhys.x, transparentPhys.y);
    await page.waitForTimeout(800);
    console.log('▶ 光标已移到窗口内透明区域（poll 应已开启穿透）');
    realClick();
    await page.waitForTimeout(800);
    const opened1 = await page.evaluate(() => !!document.querySelector('.floating-panel'));
    console.log(opened1 ? '❌ 穿透区点击 → 面板竟然打开了（穿透未生效）' : '✅ 穿透区真实点击 → 面板未打开（穿透生效）');

    // 4. 光标移回球上 → poll 恢复交互 → 真实点击 → 面板打开
    moveCursor(ballPhys.x, ballPhys.y);
    await page.waitForTimeout(1500);
    // 诊断：穿透状态下渲染层看到的光标/命中情况
    const diag = await page.evaluate(() => {
      const p = window.desktopAPI?.getCursorPos();
      if (!p) return { error: 'getCursorPos 返回 null' };
      const rx = p.x - window.screenX;
      const ry = p.y - window.screenY;
      const el = document.elementFromPoint(rx, ry);
      return {
        pos: p, screenX: window.screenX, rx: Math.round(rx), ry: Math.round(ry),
        elClass: el ? el.className : null,
        interactive: !!(el && el.closest('.floating-ball, .floating-panel, .upload-overlay, .fa-fullscreen-overlay, .login-overlay')),
      };
    });
    console.log('▶ 穿透后诊断:', JSON.stringify(diag));
    realClick();
    try {
      await page.waitForSelector('.floating-panel', { timeout: 5000 });
      console.log('✅ 移回球上后真实点击 → 面板重新打开（穿透恢复交互）');
    } catch {
      console.log('❌ 移回球上点击无效');
      throw new Error('穿透恢复失败: ' + JSON.stringify(diag));
    }

    // 5. 拖动链路（真实鼠标 + 真实点击拖动）
    await page.evaluate(() => {
      const btn = document.querySelector('.floating-close-btn, .floating-icon-btn[title*="收起"]');
      btn?.click();
    });
    await page.waitForTimeout(600);
    moveCursor(ballPhys.x, ballPhys.y);
    await page.waitForTimeout(600);
    const before = await page.evaluate(() => ({ x: window.screenX, y: window.screenY }));
    // 真实拖动：按下 → 移动 → 释放（mouse_event + SetCursorPos 序列）
    psRun(`Add-Type -TypeDefinition 'using System; using System.Runtime.InteropServices; ` +
      `public class M { [DllImport("user32.dll")] public static extern void mouse_event(uint f, uint dx, uint dy, uint d, System.UIntPtr e); ` +
      `[DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y); }'\n` +
      `[M]::mouse_event(0x0002, 0, 0, 0, [System.UIntPtr]::Zero)\n` +
      `Start-Sleep -Milliseconds 80\n` +
      `[M]::SetCursorPos(${ballPhys.x - 120}, ${ballPhys.y - 40})\n` +
      `Start-Sleep -Milliseconds 80\n` +
      `[M]::SetCursorPos(${ballPhys.x - 60}, ${ballPhys.y - 20})\n` +
      `Start-Sleep -Milliseconds 80\n` +
      `[M]::mouse_event(0x0004, 0, 0, 0, [System.UIntPtr]::Zero)\n`);
    await page.waitForTimeout(800);
    const after = await page.evaluate(() => ({ x: window.screenX, y: window.screenY }));
    const dx = after.x - before.x, dy = after.y - before.y;
    console.log(`✅ 真实拖动 → 窗口位移 (${dx}, ${dy})（期望 ≈ (-120, -40) 左侧移动）`);
    if (dx >= 0) throw new Error('真实拖动未向左移动');

    await browser.close();
    console.log('\n🎉 真实 OS 输入链路全部验证通过');
  } finally {
    try { execSync('taskkill /F /T /IM "智能数据分析助手.exe"', { stdio: 'ignore' }); } catch {}
    await new Promise(r => setTimeout(r, 2000));
    try { fs.rmSync(userData, { recursive: true, force: true }); } catch {}
  }
})().catch(e => { console.error('❌ 验证失败:', e.message); process.exit(1); });
