/**
 * 全局轻量 Toast：基于 window CustomEvent 的事件总线，
 * 任何组件均可调用 toast(msg) 触发全局提示（无需 Context）。
 */
export function toast(message: string): void {
  window.dispatchEvent(new CustomEvent("app-toast", { detail: message }));
}
