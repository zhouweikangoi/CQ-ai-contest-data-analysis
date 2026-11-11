import { lazy, Suspense, useCallback, useEffect, useRef, useState } from "react";
import { AlertCircle, Bot, Check, ChevronDown, CornerDownRight, ExternalLink, FileCode2, FileDown, FileText, History, LogOut, Maximize2, Moon, Printer, Sparkles, Sun, Trash2, Upload, User, UserRound, X } from "lucide-react";
import type { ChartConfig, Conversation, DomainInfo, Message, User as AuthUser } from "../types";
import { fetchDomains, smartAskStream } from "../api/chat";
import { clearAuth, getStoredUser } from "../api/auth";
import { downloadDocx, downloadHtml, downloadMarkdown } from "../lib/exportMarkdown";
import { loadConversationMessages } from "../lib/conversationMessages";
import { INTENT_LABEL, INTENT_PENDING_LABEL } from "../lib/intents";
import { EXAMPLES } from "../lib/examples";
import { clearDomainTablesCache, fetchDomainTables, type DomainTableInfo } from "../lib/domainTables";
import { extractSqlNote } from "../lib/sqlNote";
import ChatInput from "./ChatInput";
import LoginPanel from "./LoginPanel";
import ResultTable from "./ResultTable";
import SessionList from "./SessionList";
import UploadPanel from "./UploadPanel";
import { shortcutManager, SHORTCUTS } from "../lib/shortcuts";
import { networkMonitor, checkBackendHealth } from "../lib/network";

// 等待后端就绪（打包版冷启动：Python 后端需数秒拉起，期间 /api/* 全部失败）
async function waitForBackend(timeoutMs = 20000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (await checkBackendHealth(2000)) return true;
    await new Promise((r) => setTimeout(r, 500));
  }
  return false;
}

// 图表懒加载（与主页面共享同一 chunk）
const ChartDisplay = lazy(() => import("./ChartDisplay"));

interface Props {
  /** 桌面悬浮球模式（Electron）：内部自行拉取域列表，球固定在窗口右侧中间 */
  desktop?: boolean;
  token: string;
  domains: DomainInfo[];
  domain: string;
  onDomainChange: (d: string) => void;
  onUploadSuccess: (domain: string) => void;
}

// 内置域默认值（desktop 模式先展示，随后由 fetchDomains 刷新）
const DEFAULT_DOMAINS: DomainInfo[] = [
  { key: "finance", label: "金融", is_custom: false, table_count: 0, total_rows: 0 },
  { key: "healthcare", label: "医疗", is_custom: false, table_count: 0, total_rows: 0 },
  { key: "telecom", label: "通信", is_custom: false, table_count: 0, total_rows: 0 },
];

// Electron 桌面桥接（preload 注入）
interface DesktopAPI {
  moveBy: (dx: number, dy: number) => void;
  dragStart: (x: number, y: number) => void;
  dragEnd: () => void;
  expand: () => void;
  restore: () => void;
  panelOpen: () => void;
  panelClose: () => void;
  setIgnoreMouseEvents: (ignore: boolean) => void;
  openWeb: () => void;
  getCursorPos: () => { x: number; y: number } | null;
}
declare global {
  interface Window {
    desktopAPI?: DesktopAPI;
  }
}

// 消息 id 计数器：初始化为时间戳派生的大数，避免 HMR 模块重载归零后
// 重新生成 fa-1/fa-2 与热更新前 state 中保留的旧 id 冲突（React key 重复）
let faMsgId = Date.now() % 1000000;

function newSessionId(): string {
  return `fa-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

/** 本地会话恢复键（游客/桌面球） */
const STORAGE_KEY = "fa_messages_v1";
const POS_KEY = "fa_ball_pos_v1";
const PANEL_POS_KEY = "fa_panel_pos_v1";
const CONV_KEY = "fa_conversation_v1";

// 桌面穿透判定：窗口内可交互的根元素选择器（命中则不穿透）
const INTERACTIVE =
  ".floating-ball, .floating-panel, .upload-overlay, .fa-fullscreen-overlay, .login-overlay";
// Windows 穿透恢复轮询间隔：forward 不生效时靠它发现光标移回交互元素。
// 60ms：光标移回球上到恢复交互的延迟 = poll 间隔（60ms 内），
// 过长会让人"点击球无反应"（点击落在尚未恢复的穿透窗口上）
const CURSOR_POLL_MS = 60;

/**
 * 悬浮球数据分析助手：右下角呼出的小窗交互界面
 * - 自绘消息流（摘要 + 追问选项 + 表格/图表结果）
 * - 复用 ChatInput（补全）/ ResultTable / UploadPanel / 懒加载图表
 * - 支持：球/面板拖动记忆、对话全屏 overlay、最近会话恢复、处理中状态、网络监测
 */
export default function FloatingAssistant({
  desktop = false, token, domains: domainsProp, domain: domainProp,
  onDomainChange, onUploadSuccess,
}: Props) {
  // 登录态（内部管理：props.token 作为初始值，悬浮球内登录后自行更新）
  const [authToken, setAuthToken] = useState(token);
  const [user, setUser] = useState<AuthUser | null>(() => getStoredUser());
  // desktop 模式：域列表/当前域由组件内部维护（Electron 窗口无主界面）
  const [domains, setDomains] = useState<DomainInfo[]>(desktop ? DEFAULT_DOMAINS : domainsProp);
  const [domain, setDomain] = useState(desktop ? "finance" : domainProp);

  // 同步网页端顶层登录/登出（悬浮球在 entered 门控外常驻挂载，props.token 会变化；
  // 悬浮球内部登录/退出由 handleLogin/handleLogout 自行更新）
  useEffect(() => {
    setAuthToken(token);
    setUser(getStoredUser());
  }, [token]);

  const [open, setOpen] = useState(false);
  // 自定义域选择器下拉开合（原生 select 在透明窗口渲染粗糙）
  const [domainOpen, setDomainOpen] = useState(false);
  // 各域的表列表（域下拉展开时拉取，展示"域内有哪些表/上传了什么文件"）
  const [tablesByDomain, setTablesByDomain] = useState<Record<string, DomainTableInfo[]>>({});
  // 手风琴：当前展开表列表的域（默认收起，避免多表平铺过长）
  const [expandedDomain, setExpandedDomain] = useState<string | null>(null);
  const [messages, setMessages] = useState<Message[]>(() => {
    // 会话恢复：仅未登录（游客/桌面球）从本地恢复最近对话；
    // 登录后走后端会话（避免本地记录与后端双写、重启恢复出重复）
    if (!authToken) {
      try {
        const saved = localStorage.getItem(STORAGE_KEY);
        if (saved) {
          const parsed = JSON.parse(saved);
          if (Array.isArray(parsed) && parsed.length > 0) {
            // 恢复后推进 id 计数器，避免新消息 id 与历史冲突（React key 重复）；
            // 同时清理旧版遗留的重复 id（模块级计数器在刷新时重置导致）
            const seen = new Set<string>();
            const fixed = parsed.map((m: Message) => {
              const id = String(m.id || "");
              if (seen.has(id)) {
                const fresh = `fa-${++faMsgId}`;
                seen.add(fresh);
                return { ...m, id: fresh };
              }
              seen.add(id);
              const n = parseInt(id.replace(/^fa-/, ""), 10);
              if (Number.isFinite(n) && n > faMsgId) faMsgId = n;
              return m;
            });
            return fixed as Message[];
          }
        }
      } catch { /* ignore */ }
    }
    return [];
  });
  const [loading, setLoading] = useState(false);
  const [showUpload, setShowUpload] = useState(false);
  // 摘要模式下已本地展开完整数据的消息 id
  const [expandedIds, setExpandedIds] = useState<Set<string>>(new Set());
  // 全屏 overlay：消息详情 / 会话列表 / 用户中心
  type OverlayState =
    | { type: "message"; msg: Message }
    | { type: "sessions" }
    | { type: "user" }
    | null;
  const [overlay, setOverlay] = useState<OverlayState>(null);
  // 会话列表刷新信号（新建/删除后重载）
  const [sessionRefresh, setSessionRefresh] = useState(0);
  const [sessionErr, setSessionErr] = useState("");
  // 主题 state（读 html[data-theme] 非响应式，用 state 驱动图标）
  const [theme, setTheme] = useState<"light" | "dark">(() =>
    document.documentElement.dataset.theme === "dark" ? "dark" : "light"
  );
  // 网页版球的拖动位置（desktop 模式拖动=移动窗口，不记录位置）
  const [ballPos, setBallPos] = useState<{ x: number; y: number } | null>(() => {
    if (desktop) return null;
    try {
      const saved = localStorage.getItem(POS_KEY);
      if (saved) return JSON.parse(saved) as { x: number; y: number };
    } catch { /* ignore */ }
    return null;
  });
  // 面板拖动位置
  const [panelPos, setPanelPos] = useState<{ x: number; y: number } | null>(() => {
    if (desktop) return null;
    try {
      const saved = localStorage.getItem(PANEL_POS_KEY);
      if (saved) return JSON.parse(saved) as { x: number; y: number };
    } catch { /* ignore */ }
    return null;
  });

  const sessionIdRef = useRef(newSessionId());
  const convIdRef = useRef<number | null>(null);
  const dragRef = useRef<{ startX: number; startY: number; baseX: number; baseY: number } | null>(null);
  // 拖动结束标记（抑制随后的 click 误开面板）
  const draggedRef = useRef(false);
  // 拖动中标志：穿透检测在拖动期间必须跳过（setPosition 后 screenX 异步同步 +
  // DPR 坐标偏差会让 elementFromPoint 误判球不在交互元素上 → setIgnore(true)
  // → Windows 穿透切断鼠标事件 → pointerup 丢失 → 拖动卡死）
  const isDraggingRef = useRef(false);
  // 拖动结束冷却标志：穿透检测在 pointerup 后 500ms 内跳过恢复穿透，
  // 给 window.screenX 同步 + CSS transition（hover 缩放动画）完成的时间。
  // 与 isDraggingRef 分离：isDraggingRef 在 pointerup 立即归 false（不阻塞
  // 随后的 click 开面板），冷却标志延迟归 false（保护穿透不误判）
  const postDragCooldownRef = useRef(false);
  // 消息区滚动容器（新消息自动滚到底）
  const messagesRef = useRef<HTMLDivElement>(null);
  // 域列表镜像（健康恢复时判断是否需要补拉）
  const domainsRef = useRef<DomainInfo[]>([]);
  useEffect(() => { domainsRef.current = domains; }, [domains]);

  // 双形态窗口：面板打开 → 窗口展开到面板形态（440×700）；关闭 → 收缩回
  // 球形态（440×120）。球固定在窗口垂直中间，主进程切换时窗口 y 偏移 290
  // 保持球屏幕位置不变。同时兜底：全屏查看后若未 restore（如 Esc 时机、
  // 快捷键关面板等路径），打开面板时也会被 panelOpen 纠正（不会停留在
  // expand 尺寸铺满屏幕形成"白屏"且球被隐藏）。
  // 初始挂载跳过（prevOpenRef 初始 = open，窗口已由主进程建成球形态，
  // 若再调 panelClose 会把 y 再偏移 +290 导致启动时球位置跳变）
  const prevOpenRef = useRef(open);
  useEffect(() => {
    if (!desktop || prevOpenRef.current === open) return;
    prevOpenRef.current = open;
    if (open) window.desktopAPI?.panelOpen();
    else window.desktopAPI?.panelClose();
  }, [desktop, open]);

  // ── 桌面模式：透明区域鼠标穿透 ──
  // transparent 窗口矩形默认拦截鼠标（即使 DOM 透明），导致窗口内除球外的
  // 区域挡住桌面点击。这里检测鼠标是否在交互元素上：球/面板/上传遮罩/全屏
  // overlay/登录面板内 → 正常交互；其余透明区域 → setIgnoreMouseEvents 穿透
  // （forward:true 仍转发 mousemove，便于移回交互元素时恢复；但 forward 仅
  // macOS 生效，Windows 穿透后窗口收不到任何鼠标事件，因此额外轮询主进程
  // 的全局光标位置：光标进入窗口矩形且命中交互元素时立即恢复交互）
  useEffect(() => {
    if (!desktop) return;
    let ignoring = false;
    let raf = 0;
    // -1 标记"尚无真实鼠标位置"：启动时不评估（避免用 (0,0) 误判左上角
    // 透明区域 → 立即 setIgnore(true) → 用户快速点击落在穿透窗口上失效）
    let lastX = -1, lastY = -1;
    let timer = 0;

    const setIgnore = (v: boolean) => {
      if (v !== ignoring) {
        ignoring = v;
        window.desktopAPI?.setIgnoreMouseEvents(v);
      }
    };

    // 在给定窗口内坐标处判定是否需要穿透（mousemove 与全局光标轮询共用）
    const evaluateAt = (x: number, y: number) => {
      // 拖动中 / 拖动刚结束的冷却期内：窗口必须持续接收鼠标事件，禁止穿透
      if (isDraggingRef.current || postDragCooldownRef.current) {
        setIgnore(false);
        return;
      }
      const el = document.elementFromPoint(x, y);
      const interactive = !!el && !!el.closest(INTERACTIVE);
      // 面板/遮罩打开时整个窗口都需交互，禁止穿透
      setIgnore(!interactive && !open && !showUpload && !overlay);
    };

    const apply = () => {
      raf = 0;
      if (lastX < 0 || lastY < 0) return; // 尚无真实鼠标位置：保持现状（默认交互）
      evaluateAt(lastX, lastY);
    };
    const onMove = (ev: MouseEvent) => {
      lastX = ev.clientX;
      lastY = ev.clientY;
      if (!raf) raf = requestAnimationFrame(apply);
    };
    // Windows：穿透期间收不到 mousemove，轮询全局光标位置补上恢复检测
    const poll = () => {
      // 拖动中 / 冷却期内跳过轮询：不调用 getCursorPos（sendSync 阻塞渲染线程），
      // 且拖动时窗口在移动，screenX 尚未同步，算出的坐标必然不准
      if (isDraggingRef.current || postDragCooldownRef.current) return;
      const pos = window.desktopAPI?.getCursorPos();
      if (!pos) return;
      // 实证（DPR=1.39 机器）：screen.getCursorScreenPoint() 返回 CSS 像素，
      // 与 window.screenX 同单位 —— 直接相减即是窗口内坐标，不能再除 dpr
      // （除 dpr 会把坐标缩小 1.39 倍 → elementFromPoint 命中球左侧透明区 →
      // 误判穿透 → setIgnore(true) → 真实鼠标点击全部无效）
      const rx = pos.x - window.screenX;
      const ry = pos.y - window.screenY;
      if (rx < 0 || ry < 0 || rx >= window.outerWidth || ry >= window.outerHeight) return;
      evaluateAt(rx, ry);
    };

    window.addEventListener("mousemove", onMove, true);
    // 面板/遮罩状态变化时立即重新评估（无需等待鼠标移动）
    if (!raf) raf = requestAnimationFrame(apply);
    timer = window.setInterval(poll, CURSOR_POLL_MS);
    return () => {
      window.removeEventListener("mousemove", onMove, true);
      if (raf) cancelAnimationFrame(raf);
      window.clearInterval(timer);
      setIgnore(false);
    };
  }, [desktop, open, showUpload, overlay]);

  useEffect(() => {
    if (desktop) {
      fetchDomains().then(setDomains).catch(() => {});
    }
  }, [desktop]);

  // 域下拉展开时拉取各域表列表（展示"域内有哪些表/上传了什么文件"）
  useEffect(() => {
    if (!domainOpen || domains.length === 0) return;
    let alive = true;
    domains.forEach((d) => {
      fetchDomainTables(d.key).then((tables) => {
        if (alive) setTablesByDomain((prev) => ({ ...prev, [d.key]: tables }));
      });
    });
    return () => { alive = false; };
  }, [domainOpen, domains]);

  // 恢复会话 id（登录用户续聊同一会话）
  useEffect(() => {
    if (!authToken) {
      try {
        const v = localStorage.getItem(CONV_KEY);
        if (v) convIdRef.current = Number(v);
      } catch { /* ignore */ }
    }
  }, [authToken]);

  // 会话持久化（仅游客/未登录；登录后走后端会话落库）
  useEffect(() => {
    if (!authToken) {
      try {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(messages.slice(-60)));
      } catch { /* ignore */ }
    }
  }, [messages, authToken]);

  // 球位置持久化（网页版）
  useEffect(() => {
    if (!desktop && ballPos) {
      try { localStorage.setItem(POS_KEY, JSON.stringify(ballPos)); } catch { /* ignore */ }
    }
  }, [ballPos, desktop]);

  // 面板位置持久化（网页版）
  useEffect(() => {
    if (!desktop && panelPos) {
      try { localStorage.setItem(PANEL_POS_KEY, JSON.stringify(panelPos)); } catch { /* ignore */ }
    }
  }, [panelPos, desktop]);

  // 窗口缩放时修正球/面板位置（防止保存的位置超出新视口后找不到）
  useEffect(() => {
    if (desktop) return;
    const fix = () => {
      setBallPos((prev) => prev ? {
        x: Math.min(prev.x, Math.max(0, window.innerWidth - 68)),
        y: Math.min(prev.y, Math.max(0, window.innerHeight - 68)),
      } : prev);
      setPanelPos((prev) => prev ? {
        x: Math.min(prev.x, Math.max(0, window.innerWidth - 200)),
        y: Math.min(prev.y, Math.max(0, window.innerHeight - 100)),
      } : prev);
    };
    window.addEventListener("resize", fix);
    return () => window.removeEventListener("resize", fix);
  }, [desktop]);

  // 打开面板时直接定位到底部（恢复会话/新对话都看最新内容）
  useEffect(() => {
    if (open) {
      const el = messagesRef.current;
      if (el) el.scrollTop = el.scrollHeight;
    }
  }, [open]);

  // 新消息自动滚动到底部（仅当用户已靠近底部时跟随，向上翻阅不打扰）
  useEffect(() => {
    const el = messagesRef.current;
    if (!el) return;
    const nearBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
    if (nearBottom) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages]);

  // 回复完成时兜底滚到底（大结果一次性渲染会打断 smooth 动画，用 auto 收尾）
  useEffect(() => {
    if (!loading) {
      const el = messagesRef.current;
      if (el) el.scrollTo({ top: el.scrollHeight, behavior: "auto" });
    }
  }, [loading]);

  // ── 网络状态监测 ──
  const [networkStatus, setNetworkStatus] = useState<'online' | 'offline' | 'checking'>(
    () => networkMonitor.getStatus() as 'online' | 'offline'
  );

  useEffect(() => {
    const unsubscribe = networkMonitor.onChange((status) => {
      setNetworkStatus(status as 'online' | 'offline');
    });
    return unsubscribe;
  }, []);

  // 定期检查后端健康状态：离线时 3s 快轮询（覆盖打包版冷启动 ~10s 拉起），在线后回落 30s
  useEffect(() => {
    let timer = 0 as unknown as number;
    const checkHealth = async () => {
      const healthy = await checkBackendHealth(3000);
      setNetworkStatus(healthy ? "online" : "offline");
      // 先清旧定时器再重排（避免累积多个 interval）
      clearInterval(timer);
      timer = window.setInterval(checkHealth, healthy ? 30000 : 3000);
      if (healthy) {
        // 恢复在线后补拉域列表（冷启动时首次拉取可能失败）
        if (domainsRef.current.length === 0) {
          fetchDomains().then(setDomains).catch(() => {});
        }
      }
    };

    // 初始检查
    checkHealth();

    return () => clearInterval(timer);
  }, []);

  // ── 球拖动（网页版：更新位置；桌面版：移动 Electron 窗口） ──
  // 当前桌面拖动的 move/end 回调（setPointerCapture 后由球上的
  // React 合成 onPointerMove/onPointerUp 调用；存 ref 避免每次渲染重建监听）
  const dragMoveRef = useRef<((e: React.PointerEvent) => void) | null>(null);
  const dragEndRef = useRef<(() => void) | null>(null);

  const handleBallPointerMove = useCallback((e: React.PointerEvent) => {
    dragMoveRef.current?.(e);
  }, []);
  const handleBallPointerEnd = useCallback(() => {
    dragEndRef.current?.();
  }, []);

  const handleBallPointerDown = useCallback((e: React.PointerEvent) => {
    if (desktop) {
      // 桌面版：拖动 = 移动窗口（IPC）
      // 1) 拖动期间冻结穿透检测（isDraggingRef）：窗口必须持续接收鼠标事件
      // 2) setPointerCapture：后续 pointermove/pointerup 一定派发到球，
      //    pointerup 永不丢失（穿透切断/移出球都不会漏）
      // 3) 位移用 ev.screenX/screenY 增量（CSS 像素、与窗口位置无关）：
      //    clientX 是相对窗口坐标，窗口 setPosition 异步滞后时增量被放大
      //    （正反馈）→ 窗口漂移飞走；屏幕坐标增量不受窗口位置影响 → 稳定
      window.desktopAPI?.setIgnoreMouseEvents(false);
      try { e.currentTarget.setPointerCapture(e.pointerId); } catch { /* 非活跃指针 */ }
      isDraggingRef.current = true;
      // moved 判定用事件坐标（pointerdown/pointermove 的 screenX/Y 同源；
      // 不能依赖 getCursorPos 对比——CDP 模拟输入时真实光标不动，moved 恒
      // false 会把拖动误判为点击而误开面板）
      const downX = e.screenX, downY = e.screenY;
      // 拖动移动由主进程轮询真实光标完成（drag-start 传起点 CSS 像素）
      const start = window.desktopAPI?.getCursorPos() ?? { x: downX, y: downY };
      window.desktopAPI?.dragStart(start.x, start.y);
      let moved = false;

      // 安全超时：极端情况下 pointerup 丢失（窗口被系统切换等），
      // 5 秒无移动后强制结束拖动，防止主进程 dragState 卡死
      let safetyTimer = 0;

      const endDrag = () => {
        window.clearTimeout(safetyTimer);
        window.desktopAPI?.dragEnd();
        // 拖动结束标记：抑制松手后浏览器补发的 click（否则会重开面板盖住上传页等）
        draggedRef.current = moved;
        // 立即清除拖动标志：让随后的 click 正常触发 onClick（不阻塞开面板）
        isDraggingRef.current = false;
        // 冷却期：穿透检测 500ms 内跳过恢复穿透，
        // 给 window.screenX 同步（setPosition IPC 异步）+ hover 缩放动画完成的时间
        postDragCooldownRef.current = true;
        window.setTimeout(() => { postDragCooldownRef.current = false; }, 500);
        dragMoveRef.current = null;
        dragEndRef.current = null;
      };
      const forceEnd = () => endDrag();
      safetyTimer = window.setTimeout(forceEnd, 5000);

      // 窗口移动由主进程完成；这里只用事件坐标判定"是否拖动过" + 重置安全超时
      dragMoveRef.current = (ev: React.PointerEvent) => {
        window.clearTimeout(safetyTimer);
        safetyTimer = window.setTimeout(forceEnd, 5000);
        if (!moved && Math.abs(ev.screenX - downX) + Math.abs(ev.screenY - downY) > 4) moved = true;
      };
      dragEndRef.current = endDrag;
      return;
    }
    // 网页版：拖动球位置
    e.preventDefault();
    const base = ballPos ?? { x: window.innerWidth - 76, y: window.innerHeight - 76 };
    dragRef.current = { startX: e.clientX, startY: e.clientY, baseX: base.x, baseY: base.y };
    let moved = false;
    const onMove = (ev: PointerEvent) => {
      if (!dragRef.current) return;
      const dx = ev.clientX - dragRef.current.startX;
      const dy = ev.clientY - dragRef.current.startY;
      if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      const nx = Math.max(0, Math.min(window.innerWidth - 60, dragRef.current.baseX + dx));
      const ny = Math.max(0, Math.min(window.innerHeight - 60, dragRef.current.baseY + dy));
      setBallPos({ x: nx, y: ny });
    };
    const onUp = () => {
      dragRef.current = null;
      draggedRef.current = moved;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }, [desktop, ballPos]);

  // ── 面板拖拽（网页版：拖动整个小窗；点在按钮/下拉框上不触发） ──
  const handleHeaderPointerDown = useCallback((e: React.PointerEvent) => {
    if (desktop) return;
    // header 内的可交互控件（上传/历史/主题/用户/收起/域名下拉）不启动拖拽
    if ((e.target as HTMLElement).closest("button, select, input")) return;
    e.preventDefault();
    const base = panelPos ?? { x: window.innerWidth - 480 - 24, y: window.innerHeight - 740 - 24 };
    dragRef.current = { startX: e.clientX, startY: e.clientY, baseX: base.x, baseY: base.y };
    let moved = false;
    const onMove = (ev: PointerEvent) => {
      if (!dragRef.current) return;
      const dx = ev.clientX - dragRef.current.startX;
      const dy = ev.clientY - dragRef.current.startY;
      if (Math.abs(dx) + Math.abs(dy) > 4) moved = true;
      if (moved) {
        const nx = Math.max(0, Math.min(window.innerWidth - 200, dragRef.current.baseX + dx));
        const ny = Math.max(0, Math.min(window.innerHeight - 100, dragRef.current.baseY + dy));
        setPanelPos({ x: nx, y: ny });
      }
    };
    const onUp = () => {
      dragRef.current = null;
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
    };
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
  }, [desktop, panelPos]);

  // 双击 header 恢复面板默认位置（右下角）
  const handleHeaderDoubleClick = useCallback(() => {
    if (desktop) return;
    setPanelPos(null);
    try { localStorage.removeItem(PANEL_POS_KEY); } catch { /* ignore */ }
  }, [desktop]);

  const handleSend = useCallback(async (question: string) => {
    const userMsg: Message = {
      id: `fa-${++faMsgId}`, role: "user", question, timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, userMsg]);
    setLoading(true);

    const assistantId = `fa-${++faMsgId}`;
    const streamingMsg: Message = {
      id: assistantId, role: "assistant", question: "", thinking: "正在分析…",
      streaming: true, sqlTokens: [], timestamp: Date.now(),
    };
    setMessages((prev) => [...prev, streamingMsg]);

    const update = (patch: Partial<Message>) =>
      setMessages((prev) => prev.map((m) => (m.id === assistantId ? { ...m, ...patch } : m)));

    // 长时间无响应兜底：45s 后缓冲文案提示（后端 SQL 生成/摘要可能较慢），
    // 完成/出错时清除
    const slowTimer = window.setTimeout(() => {
      update({ thinking: "分析时间较长，正在尽力处理…" });
    }, 45000);

    // 流式 SQL token 批量刷新：rAF 合并累积的 token 一次性写入，避免每 token 一次重渲染
    let sqlBuf: string[] = [];
    let sqlFlushTimer: number | null = null;
    const flushSql = () => {
      if (sqlFlushTimer !== null) { cancelAnimationFrame(sqlFlushTimer); sqlFlushTimer = null; }
      if (sqlBuf.length === 0) return;
      const tokens = sqlBuf;
      sqlBuf = [];
      setMessages((prev) =>
        prev.map((m) =>
          m.id === assistantId
            ? { ...m, sqlTokens: [...(m.sqlTokens || []), ...tokens] }
            : m
        )
      );
    };

    try {
      // 打包版冷启动：Python 后端需数秒拉起，先等待就绪再发请求（健康时零延迟）
      await waitForBackend();
      await smartAskStream(
        question,
        domain,
        {
          onIntent: (intent) =>
            update({
              thinking: INTENT_PENDING_LABEL[intent] || "正在生成 SQL…",
              intent,
            }),
          onSqlToken: (token) => {
            sqlBuf.push(token);
            if (sqlFlushTimer === null) sqlFlushTimer = requestAnimationFrame(flushSql);
          },
          onSqlDone: (sql) => {
            flushSql();
            // 阶段缓冲（保留分阶段进度感，去掉"SQL 生成完成"的突兀收尾）
            update({ thinking: "正在执行查询…", sql });
          },
          onResult: (data) => {
            window.clearTimeout(slowTimer);
            const intent = (data.intent as string) || "chat";
            if (data.error) {
              update({
                question: "", streaming: false, sqlTokens: [], error: data.error as string,
              });
              return;
            }
            // 完成后收起状态文案：有文字回答（faq/表格问答）显示回答正文；
            // 纯分析结果（趋势/排名等）正文收起，由摘要+表格+追问承载回答；
            // 兜底：无回答且无摘要（后端降级）时显示轻量结果标题，避免空白消息
            const answer = (data.answer as string) || "";
            const summary = (data.summary as string) || "";
            const finalQuestion = answer
              ? answer
              : summary
                ? ""
                : `📊 ${INTENT_LABEL[intent] || "查询"}结果`;
            update({
              streaming: false,
              sqlTokens: [],
              question: finalQuestion,
              intent,
              matched_question: (data.matched_question as string) || undefined,
              sql: (data.sql as string) || undefined,
              columns: (data.columns as string[]) || undefined,
              rows: (data.rows as (string | number)[][]) || undefined,
              chart: (data.chart as ChartConfig) || undefined,
              summary: (data.summary as string) || undefined,
              options: (data.options as string[]) || undefined,
              row_count: (data.row_count as number) || undefined,
              notice: (data.notice as string) || undefined,
            });
            // 记录会话 id（登录用户续聊同一会话）
            const convId = data.conversation_id as number | undefined;
            if (convId) {
              convIdRef.current = convId;
              try { localStorage.setItem(CONV_KEY, String(convId)); } catch { /* ignore */ }
            }
          },
          onError: (message) => {
            window.clearTimeout(slowTimer);
            update({ question: "", streaming: false, sqlTokens: [], error: message });
          },
          onDone: () => {},
        },
        sessionIdRef.current,
        authToken || undefined,
        convIdRef.current || undefined
      );
    } catch (e) {
      window.clearTimeout(slowTimer);
      update({
        question: "",
        streaming: false, sqlTokens: [], error: e instanceof Error ? e.message : "请求失败",
      });
    } finally {
      setLoading(false);
    }
  }, [domain, authToken]);

  // 追问选项：查看完整数据 → 本地展开；其余 → 作为新问题发送
  const handleOption = useCallback((msgId: string, opt: string) => {
    if (opt === "查看完整数据") {
      setExpandedIds((prev) => new Set(prev).add(msgId));
      return;
    }
    handleSend(opt);
  }, [handleSend]);

  // 对话内全屏：桌面版先放大窗口（expand）；网页版 overlay 已覆盖视口，
  // 再尝试浏览器真全屏（requestFullscreen 隐藏浏览器 UI）——iframe 预览等
  // 受限环境会抛错/拒绝，静默降级（overlay 仍铺满视口）
  const openFullscreen = useCallback((m: Message) => {
    setOverlay({ type: "message", msg: m });
    window.desktopAPI?.expand();
    if (!window.desktopAPI) {
      try {
        const el = document.documentElement;
        if (!document.fullscreenElement && el.requestFullscreen) {
          el.requestFullscreen().catch(() => { /* 受限环境降级 */ });
        }
      } catch { /* 忽略 */ }
    }
  }, []);
  const closeOverlay = useCallback(() => {
    setOverlay(null);
    window.desktopAPI?.restore();
    // 网页端退出浏览器全屏（若当前处于全屏）
    if (!window.desktopAPI && document.fullscreenElement && document.exitFullscreen) {
      document.exitFullscreen().catch(() => { /* 忽略 */ });
    }
  }, []);

  // ── 键盘快捷键注册（需在 closeOverlay 定义后，避免 TDZ） ──
  useEffect(() => {
    // Escape: 关闭 overlay / 面板
    const unregEscape = shortcutManager.register(SHORTCUTS.ESCAPE, {
      key: 'Escape',
      description: '关闭 overlay / 面板',
      handler: () => {
        if (overlay) {
          closeOverlay();
        } else if (open) {
          setOpen(false);
          window.desktopAPI?.restore();
        }
      },
    });

    // Ctrl+K: 切换面板显示
    const unregToggle = shortcutManager.register(SHORTCUTS.TOGGLE_PANEL, {
      key: 'k',
      ctrl: true,
      description: '切换面板显示',
      handler: () => setOpen((prev) => {
        const next = !prev;
        // 关闭面板时同步恢复窗口（防 expand 残留导致上传页在放大窗口中变大）
        if (!next) window.desktopAPI?.restore();
        return next;
      }),
    });

    return () => {
      unregEscape();
      unregToggle();
    };
  }, [open, overlay, closeOverlay]);

  // ── 登录 / 退出 ──
  const handleLogin = useCallback((u: AuthUser, t: string) => {
    setUser(u);
    setAuthToken(t);
    // 登录后清空本地游客消息（走后端会话，避免与恢复记录混淆）
    setMessages([]);
    setExpandedIds(new Set());
    setOverlay(null);
  }, []);
  const handleLogout = useCallback(() => {
    clearAuth();
    setUser(null);
    setAuthToken("");
    setOverlay(null);
  }, []);

  // ── 暗色主题切换（写 html[data-theme]，悬浮球 CSS 变量自动跟随）──
  // 派发 app-theme-change 事件：网页版顶栏（App.tsx）监听后反向同步图标
  const toggleTheme = useCallback(() => {
    const el = document.documentElement;
    const next = el.dataset.theme === "dark" ? "light" : "dark";
    el.dataset.theme = next;
    try { localStorage.setItem("theme", next); } catch { /* ignore */ }
    setTheme(next);
    window.dispatchEvent(new CustomEvent("app-theme-change", { detail: next }));
  }, []);

  // 网页版顶栏主题切换（App.tsx 派发事件）→ 同步悬浮球图标
  useEffect(() => {
    const onThemeChange = (e: Event) => {
      const next = (e as CustomEvent<string>).detail;
      if (next === "dark" || next === "light") setTheme(next);
    };
    window.addEventListener("app-theme-change", onThemeChange);
    return () => window.removeEventListener("app-theme-change", onThemeChange);
  }, []);

  // ── 会话列表 ──
  const handleSelectConv = useCallback(async (conv: Conversation) => {
    if (!authToken) return;
    const { messages: loaded, error } = await loadConversationMessages(authToken, conv.id);
    if (error) {
      setSessionErr(error);
      return;
    }
    setSessionErr("");
    setMessages(loaded);
    setExpandedIds(new Set());
    setDomain(conv.domain);
    if (!desktop) onDomainChange(conv.domain);
    convIdRef.current = conv.id;
    try { localStorage.setItem(CONV_KEY, String(conv.id)); } catch { /* ignore */ }
    setOverlay(null);
  }, [authToken, desktop, onDomainChange]);
  const handleNewConv = useCallback((conv: Conversation) => {
    convIdRef.current = conv.id;
    setMessages([]);
    setExpandedIds(new Set());
    setDomain(conv.domain);
    setSessionRefresh((v) => v + 1);
  }, []);
  const handleDelConv = useCallback(() => {
    // 删除后重置续聊点（下次提问自动新建会话）
    convIdRef.current = null;
    try { localStorage.removeItem(CONV_KEY); } catch { /* ignore */ }
    setSessionRefresh((v) => v + 1);
  }, []);

  const handleDomainChange = (d: string) => {
    setDomain(d);
    if (!desktop) onDomainChange(d);
    document.documentElement.dataset.domain = d;
    setMessages([]);
    setExpandedIds(new Set());
    sessionIdRef.current = newSessionId();
  };

  // 球样式：拖动后使用 left/top；默认 CSS 定位
  const ballStyle = ballPos ? { left: ballPos.x, top: ballPos.y, right: "auto" as const, bottom: "auto" as const } : undefined;
  // 面板样式：拖动后使用 left/top（相对浏览器窗口），右对齐；默认 CSS 右下角
  const panelStyle = panelPos
    ? { left: panelPos.x, top: panelPos.y, right: "auto" as const, bottom: "auto" as const }
    : undefined;

  return (
    <div className={`floating-root${desktop ? " desktop-app" : ""}`}>
      {/* 展开面板 */}
      {open && (
        <div className="floating-panel" style={panelStyle}>
          <div className="floating-header" onPointerDown={handleHeaderPointerDown} onDoubleClick={handleHeaderDoubleClick} title="拖拽移动 · 双击恢复默认位置">
            <div className="floating-header-left">
              <span className="floating-header-icon"><Bot size={18} /></span>
              <span className="floating-title">数据分析助手</span>
            </div>
            {/* 自定义域选择器（原生 select 在透明窗口下拉渲染粗糙、对齐差） */}
            <div className="fa-domain-wrap">
              <button
                className="floating-domain"
                title="切换数据域"
                onClick={() => setDomainOpen((v) => !v)}
              >
                <span className="fa-domain-label">
                  {domains.find((d) => d.key === domain)?.label || domain}
                </span>
                <ChevronDown size={13} className={`fa-domain-arrow${domainOpen ? " open" : ""}`} />
              </button>
              {domainOpen && (
                <>
                  <div className="fa-domain-mask" onClick={() => setDomainOpen(false)} />
                  <div className="fa-domain-dropdown">
                    {domains.map((d) => {
                      const tables = tablesByDomain[d.key];
                      const expanded = expandedDomain === d.key;
                      const tableCount = tables?.length ?? d.table_count;
                      return (
                        <div key={d.key} className={`fa-domain-item${d.key === domain ? " active" : ""}`}>
                          {/* 第一行：域名（点击切换）+ 表数 + 展开箭头（点击看表列表） */}
                          <div className="fa-domain-option">
                            <span
                              className="fa-domain-option-label"
                              onClick={() => {
                                handleDomainChange(d.key);
                                setDomainOpen(false);
                              }}
                            >
                              <span className="fa-domain-name">{d.label}</span>
                              {d.key === domain && <Check size={13} />}
                            </span>
                            <span className="fa-domain-count">{tableCount} 张表</span>
                            <button
                              className={`fa-domain-expand${expanded ? " open" : ""}`}
                              title={expanded ? "收起表列表" : "查看域内表（上传文件）"}
                              onClick={() => setExpandedDomain(expanded ? null : d.key)}
                            >
                              <ChevronDown size={12} />
                            </button>
                          </div>
                          {/* 展开区：域内表（上传文件）列表，默认收起 */}
                          {expanded && (
                            <div className="fa-domain-tables">
                              {tables && tables.length > 0 ? (
                                tables.map((t) => {
                                  const display = t.file_name
                                    ? t.file_name
                                    : t.cn
                                      ? `${t.cn}(${t.name})`
                                      : t.name;
                                  return (
                                    <div key={t.name} className="fa-domain-table" title={`${t.name} · ${t.row_count.toLocaleString()} 行`}>
                                      <span className="fa-domain-table-name">📄 {display}</span>
                                      <span className="fa-domain-table-rows">{t.row_count.toLocaleString()} 行</span>
                                    </div>
                                  );
                                })
                              ) : (
                                <div className="fa-domain-table dim">{tables ? "（暂无表）" : "加载中…"}</div>
                              )}
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                </>
              )}
            </div>
            <button className="floating-icon-btn" title="上传数据" onClick={() => setShowUpload(true)}>
              <Upload size={14} />
            </button>
            {/* 历史会话 / 用户中心：登录后才显示（精简后无登录界面，未登录时隐藏避免死胡同） */}
            {user && (
              <button className="floating-icon-btn" title="历史会话" onClick={() => setOverlay({ type: "sessions" })}>
                <History size={14} />
              </button>
            )}
            {/* 桌面版：在浏览器打开完整网页版（与 exe 共用同一后端/数据） */}
            {desktop && (
              <button
                className="floating-icon-btn"
                title="在浏览器打开网页版"
                onClick={() => window.desktopAPI?.openWeb()}
              >
                <ExternalLink size={14} />
              </button>
            )}
            <button
              className="floating-icon-btn"
              title="切换明暗主题"
              onClick={toggleTheme}
            >
              {theme === "dark" ? <Sun size={14} /> : <Moon size={14} />}
            </button>
            {/* 用户中心/登录：未登录时隐藏（登录界面已精简，避免误入登录页） */}
            {user && (
              <button
                className="floating-icon-btn"
                title={`用户：${user.username}`}
                onClick={() => setOverlay({ type: "user" })}
              >
                <span className="fa-user-avatar" title={user.username}>{user.username.charAt(0)}</span>
              </button>
            )}
            <button
              className="floating-close-btn"
              title="收起面板"
              onClick={() => {
                setOpen(false);
                // 收起时同步恢复窗口（防 expand 残留）
                window.desktopAPI?.restore();
              }}
            >
              <X size={14} />
            </button>
            {desktop && (
              <button className="floating-icon-btn" title="退出桌面助手" onClick={() => window.close()}>
                <X size={14} />
              </button>
            )}
          </div>

          <div className="floating-messages" ref={messagesRef}>
            {messages.length === 0 && (
              <div className="fp-empty-state">
                <div className="fp-empty-orb">
                  <Bot size={36} strokeWidth={1.5} />
                </div>
                <p className="fp-empty-title">智能数据分析助手</p>
                <p className="fp-empty-hint">输入问题或选择下方快速开始</p>
                <div className="fp-quick-start">
                  {/* 共享示例库按当前域动态展示（切换域后同步更新） */}
                  {(EXAMPLES[domain] || []).slice(0, 3).map((q) => (
                    <button key={q} className="fp-quick-btn" onClick={() => handleSend(q)}>
                      <Sparkles size={12} /> {q}
                    </button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((m) => {
              const expanded = expandedIds.has(m.id);
              return (
                <div key={m.id} className={`message ${m.role}${m.streaming ? " streaming" : ""}`}>
                  <div className="message-avatar">
                    {m.role === "user" ? <User size={15} /> : <Bot size={15} />}
                  </div>
                  <div className="message-body">
                    {/* 正文：缓冲阶段显示状态文案；完成后无回答时收起（question 为空不渲染） */}
                    {m.error ? (
                      <div className="message-text message-error"><AlertCircle size={13} style={{ verticalAlign: "-2px" }} /> {m.error}</div>
                    ) : m.question ? (
                      <div className={`message-text${m.intent === "meta" ? " qa-meta-text" : ""}`}>
                        {m.question}
                      </div>
                    ) : null}
                    {m.streaming && m.thinking && !m.error && (
                      <div className="message-text thinking-text">{m.thinking}<span className="typing-cursor">▊</span></div>
                    )}
                    {m.streaming && m.sqlTokens && m.sqlTokens.length > 0 && (
                      <div className="streaming-sql">
                        <code className="streaming-sql-code">{m.sqlTokens.join("")}</code>
                        <span className="typing-cursor">▊</span>
                      </div>
                    )}
                    {!m.streaming && (m.notice || extractSqlNote(m.sql)) && (
                      <div className="qa-note">💡 {m.notice || extractSqlNote(m.sql)}</div>
                    )}
                    {m.matched_question && !m.streaming && (
                      <div className="qa-match-question">📋 匹配题目：{m.matched_question}</div>
                    )}
                    {/* 层次化回答：摘要 + 追问选项 */}
                    {m.summary && !m.streaming && (
                      <div className="qa-summary">
                        <div className="qa-summary-title">📊 简要概括</div>
                        <div className="qa-summary-text">{m.summary}</div>
                        {typeof m.row_count === "number" && (
                          <div className="qa-summary-meta">共 {m.row_count} 行数据</div>
                        )}
                      </div>
                    )}
                    {m.options && m.options.length > 0 && !m.streaming && (
                      <div className="qa-options">
                        {/* 追问区：最多 3 个（不含"查看完整数据"操作项） */}
                        {(() => {
                          const followups = m.options.filter((o) => o !== "查看完整数据").slice(0, 3);
                          return followups.length > 0 ? (
                            <div className="qa-followups">
                              {followups.map((opt) => (
                                <button
                                  key={opt}
                                  className="qa-option"
                                  onClick={() => handleOption(m.id, opt)}
                                >
                                  <CornerDownRight size={12} /> {opt}
                                </button>
                              ))}
                            </div>
                          ) : null;
                        })()}
                        {/* 操作区：查看完整数据（单独一行，弱化链接样式） */}
                        {m.options.includes("查看完整数据") && (
                          <div className="qa-actions">
                            <button
                              className="qa-option qa-option-link"
                              onClick={() => handleOption(m.id, "查看完整数据")}
                            >
                              {expanded ? "完整数据已展开" : "查看完整数据 →"}
                            </button>
                          </div>
                        )}
                      </div>
                    )}
                    {/* 结果：默认预览 5 行，展开后全量（ResultTable 内分页） */}
                    {m.rows && m.rows.length > 0 && !m.streaming && (
                      <div className="fa-result-block">
                        <ResultTable
                          columns={m.columns || []}
                          rows={expanded ? m.rows : m.rows.slice(0, 5)}
                        />
                        <button className="fa-fullscreen-btn" onClick={() => openFullscreen(m)} title="全屏查看">
                          <Maximize2 size={12} /> 全屏
                        </button>
                      </div>
                    )}
                    {m.chart && !m.streaming && (
                      <Suspense fallback={<div className="chart-loading">图表加载中…</div>}>
                        <ChartDisplay chart={m.chart} rows={m.rows || []} />
                      </Suspense>
                    )}
                  </div>
                </div>
              );
            })}
          </div>

          <ChatInput onSend={handleSend} loading={loading} domain={domain} autoFocus />
        </div>
      )}

      {/* 悬浮球（拖动 + 处理中状态） */}
      {!open && (
        <button
          className={`floating-ball${loading ? " floating-loading" : ""}${networkStatus === 'offline' ? ' floating-offline' : ''}`}
          style={ballStyle}
          onClick={() => {
            if (draggedRef.current) {
              draggedRef.current = false; // 拖动结束的 click 不展开
              return;
            }
            setOpen(true);
          }}
          onPointerDown={handleBallPointerDown}
          onPointerMove={desktop ? handleBallPointerMove : undefined}
          onPointerUp={desktop ? handleBallPointerEnd : undefined}
          onPointerCancel={desktop ? handleBallPointerEnd : undefined}
          title={networkStatus === 'offline' ? '后端服务未连接' : '打开数据分析助手'}
        >
          {/* 内层高光 */}
          <span className="ball-shine" />
          {/* 图标 */}
          <Bot size={28} strokeWidth={2} />
          {/* 网络状态指示器 */}
          {networkStatus === 'offline' && <span className="ball-status-dot offline" title="后端未连接" />}
          {/* 底部标签 */}
          <span className="ball-label">{networkStatus === 'offline' ? '服务离线' : 'AI 助手'}</span>
        </button>
      )}

      {/* 全屏 overlay：消息详情（含导出/打印）/ 会话列表 / 用户中心 */}
      {overlay && (
        <div className="fa-fullscreen-overlay" onClick={closeOverlay}>
          <div className="fa-fullscreen-content" onClick={(e) => e.stopPropagation()}>
            <div className="fa-fullscreen-header">
              {overlay.type === "message" ? (
                <>
                  <span className="fa-fullscreen-title">📊 {overlay.msg.question}</span>
                  <div className="fa-overlay-actions">
                    <button className="floating-icon-btn" title="导出 Markdown" onClick={() => downloadMarkdown(messages)}>
                      <FileText size={13} />
                    </button>
                    <button className="floating-icon-btn" title="导出 HTML" onClick={() => downloadHtml(messages)}>
                      <FileCode2 size={13} />
                    </button>
                    <button className="floating-icon-btn" title="导出 Word" onClick={() => void downloadDocx(messages)}>
                      <FileDown size={13} />
                    </button>
                    <button className="floating-icon-btn" title="打印对话" onClick={() => window.print()}>
                      <Printer size={13} />
                    </button>
                  </div>
                </>
              ) : (
                <span className="fa-fullscreen-title">
                  {overlay.type === "sessions" ? "🗂 历史会话" : "👤 用户中心"}
                </span>
              )}
              <button className="fa-fullscreen-close" title="退出全屏（Esc）" onClick={closeOverlay}>
                <X size={14} /> 退出全屏
              </button>
            </div>
            <div className="fa-fullscreen-body">
              {overlay.type === "message" && (
                <>
                  {overlay.msg.summary && (
                    <div className="qa-summary">
                      <div className="qa-summary-title">📊 简要概括</div>
                      <div className="qa-summary-text">{overlay.msg.summary}</div>
                    </div>
                  )}
                  {overlay.msg.sql && <div className="fa-fullscreen-sql"><code>{overlay.msg.sql}</code></div>}
                  {overlay.msg.rows && overlay.msg.rows.length > 0 && (
                    <ResultTable columns={overlay.msg.columns || []} rows={overlay.msg.rows} />
                  )}
                  {overlay.msg.chart && (
                    <Suspense fallback={<div className="chart-loading">图表加载中…</div>}>
                      <ChartDisplay chart={overlay.msg.chart} rows={overlay.msg.rows || []} />
                    </Suspense>
                  )}
                </>
              )}
              {overlay.type === "sessions" && (
                <div className="fa-overlay-scroll">
                  {!authToken ? (
                    <div className="fa-session-guest">
                      <div className="fa-session-guest-icon"><History size={28} strokeWidth={1.5} /></div>
                      <p>登录后可跨设备同步历史会话</p>
                      <button className="qa-option" onClick={() => setOverlay({ type: "user" })}>
                        <UserRound size={12} /> 去登录
                      </button>
                    </div>
                  ) : (
                    <>
                      {sessionErr && <div className="fa-overlay-error">❌ {sessionErr}</div>}
                      <SessionList
                        token={authToken}
                        currentDomain={domain}
                        activeId={convIdRef.current}
                        refreshKey={sessionRefresh}
                        onSelect={handleSelectConv}
                        onNew={handleNewConv}
                        onDeleted={handleDelConv}
                        onError={setSessionErr}
                      />
                    </>
                  )}
                </div>
              )}
              {overlay.type === "user" && (
                <div className="fa-overlay-scroll">
                  {user ? (
                    <div className="fa-user-card">
                      <div className="fa-user-avatar-lg">{user.username.charAt(0)}</div>
                      <div className="fa-user-name">{user.username}</div>
                      <div className="fa-user-meta">
                        注册于 {new Date(user.created_at.replace(" ", "T")).toLocaleDateString("zh-CN")}
                      </div>
                      <button className="fa-user-logout" onClick={handleLogout}>
                        <LogOut size={14} /> 退出登录
                      </button>
                    </div>
                  ) : (
                    <>
                      <LoginPanel
                        onLogin={handleLogin}
                        onGuest={() => setOverlay(null)}
                      />
                      {/* 游客本地记录自助清理（无登录态无法管理 localStorage 会话） */}
                      <div className="fa-guest-clear">
                        <button
                          className="fa-user-logout"
                          onClick={() => {
                            try {
                              localStorage.removeItem(STORAGE_KEY);
                              localStorage.removeItem(CONV_KEY);
                            } catch { /* ignore */ }
                            setMessages([]);
                            setExpandedIds(new Set());
                            setOverlay(null);
                          }}
                        >
                          <Trash2 size={13} /> 清空本地会话记录
                        </button>
                      </div>
                    </>
                  )}
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 上传面板（全屏 overlay，复用现有组件） */}
      {showUpload && (
        <UploadPanel
          domains={domains}
          currentDomain={domain}
          onClose={() => setShowUpload(false)}
          onDomainsChanged={() => {
            // 删除自定义域后刷新域列表（桌面模式内部维护）
            clearDomainTablesCache();
            fetchDomains().then(setDomains).catch(() => {});
          }}
          onSuccess={(d) => {
            setShowUpload(false);
            clearDomainTablesCache();
            if (desktop) {
              // 桌面模式内部维护域列表：重新拉取（新域出现）并自动切换到新域
              fetchDomains().then(setDomains).catch(() => {});
              handleDomainChange(d);
            }
            onUploadSuccess(d);
          }}
        />
      )}
    </div>
  );
}
