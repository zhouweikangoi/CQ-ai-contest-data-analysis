/**
 * 键盘快捷键管理
 */

export interface Shortcut {
  key: string;
  ctrl?: boolean;
  shift?: boolean;
  alt?: boolean;
  meta?: boolean;
  description: string;
  handler: (e: KeyboardEvent) => void;
  enabled?: boolean;
}

class ShortcutManager {
  private shortcuts: Map<string, Shortcut> = new Map();
  private enabled = true;

  constructor() {
    if (typeof window !== 'undefined') {
      window.addEventListener('keydown', this.handleKeyDown.bind(this));
    }
  }

  private handleKeyDown(e: KeyboardEvent) {
    if (!this.enabled) return;
    
    // 忽略输入框内的快捷键（除了 Escape）
    const target = e.target as HTMLElement;
    if (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA') {
      if (e.key !== 'Escape') return;
    }

    const key = this.getKeyString(e);
    const shortcut = this.shortcuts.get(key);
    
    if (shortcut && shortcut.enabled !== false) {
      e.preventDefault();
      shortcut.handler(e);
    }
  }

  private getKeyString(e: KeyboardEvent): string {
    const parts: string[] = [];
    if (e.ctrlKey || e.metaKey) parts.push('ctrl');
    if (e.shiftKey) parts.push('shift');
    if (e.altKey) parts.push('alt');
    parts.push(e.key.toLowerCase());
    return parts.join('+');
  }

  /**
   * 注册快捷键
   */
  register(id: string, shortcut: Shortcut): () => void {
    this.shortcuts.set(id, shortcut);
    return () => this.unregister(id);
  }

  /**
   * 取消注册
   */
  unregister(id: string) {
    this.shortcuts.delete(id);
  }

  /**
   * 启用/禁用所有快捷键
   */
  setEnabled(enabled: boolean) {
    this.enabled = enabled;
  }

  /**
   * 获取所有已注册的快捷键
   */
  getAll(): Array<{ id: string; shortcut: Shortcut }> {
    return Array.from(this.shortcuts.entries()).map(([id, shortcut]) => ({
      id,
      shortcut,
    }));
  }
}

export const shortcutManager = new ShortcutManager();

// 预设快捷键
export const SHORTCUTS = {
  TOGGLE_PANEL: 'toggle-panel',
  CLEAR_CHAT: 'clear-chat',
  FOCUS_INPUT: 'focus-input',
  ESCAPE: 'escape',
} as const;
