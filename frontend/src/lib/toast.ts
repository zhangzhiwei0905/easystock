/** 全局轻量气泡提示事件总线（支持路由跳转期间保留提示）。 */
export type ToastTone = "success" | "info" | "error";

export interface ToastItem {
  id: number;
  message: string;
  tone: ToastTone;
}

export const TOAST_EVENT = "easystock-toast";

let _nextId = 1;

export function showToast(message: string, tone: ToastTone = "success") {
  if (typeof window === "undefined" || !message.trim()) return;
  const detail: ToastItem = {
    id: _nextId++,
    message: message.trim(),
    tone,
  };
  window.dispatchEvent(new CustomEvent<ToastItem>(TOAST_EVENT, { detail }));
}
