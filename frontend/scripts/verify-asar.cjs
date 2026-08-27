// 验证打包产物 asar 中包含最新 UI 标记（莫兰迪一域一色主题 / Markdown 报告 / 悬浮球功能）
// 注：@electron/asar 在 Windows 上 extractFile 有路径分隔符 bug，这里用 extractAll 到临时目录
const asar = require('@electron/asar');
const fs = require('fs');
const os = require('os');
const path = require('path');

const asarPath = path.join(__dirname, '..', 'release', 'win-unpacked', 'resources', 'app.asar');
const dest = path.join(os.tmpdir(), 'asar-check-' + Date.now());
asar.extractAll(asarPath, dest);
try {
  const dist = path.join(dest, 'dist', 'assets');
  const js = fs.readdirSync(dist).find(f => f.startsWith('index-') && f.endsWith('.js'));
  const css = fs.readdirSync(dist).find(f => f.startsWith('index-') && f.endsWith('.css'));
  console.log('index js:', js, '\nindex css:', css);

  const src = fs.readFileSync(path.join(dist, js), 'utf8');
  const cssSrc = fs.readFileSync(path.join(dist, css), 'utf8');

  const checks = {
    '莫兰迪一域一色([data-domain=telecom] #6b8f76)': cssSrc.includes('#6b8f76'),
    'Markdown报告(.markdown-report)': cssSrc.includes('markdown-report'),
    '浮动球组件(fa-domain)': src.includes('fa-domain'),
    '穿透控制(setIgnoreMouseEvents)': src.includes('setIgnoreMouseEvents'),
    '报告渲染(react-markdown remarkPlugins)': src.includes('markdown-report') && src.includes('remarkPlugins'),
  };
  let ok = true;
  for (const [k, v] of Object.entries(checks)) {
    console.log((v ? 'PASS' : 'FAIL') + ' ' + k);
    if (!v) ok = false;
  }
  process.exit(ok ? 0 : 1);
} finally {
  fs.rmSync(dest, { recursive: true, force: true });
}
