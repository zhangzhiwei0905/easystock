/** 全局顶部悬浮气泡提示宿主（黑白胶囊风格，不阻断页面交互）。 */
import { useEffect, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { CheckCircle, Info, WarningCircle } from "@phosphor-icons/react";
import { TOAST_EVENT, type ToastItem } from "../lib/toast";

const AUTO_DISMISS_MS = 2800;

export default function ToastHost() {
  const [items, setItems] = useState<ToastItem[]>([]);

  useEffect(() => {
    function onToast(ev: Event) {
      const custom = ev as CustomEvent<ToastItem>;
      const item = custom.detail;
      if (!item?.message) return;
      setItems((prev) => [...prev.slice(-2), item]);
      window.setTimeout(() => {
        setItems((prev) => prev.filter((x) => x.id !== item.id));
      }, AUTO_DISMISS_MS);
    }
    window.addEventListener(TOAST_EVENT, onToast);
    return () => window.removeEventListener(TOAST_EVENT, onToast);
  }, []);

  return (
    <div
      className="pointer-events-none fixed top-12 left-1/2 z-[100] flex -translate-x-1/2 flex-col items-center gap-2 px-4"
      aria-live="polite"
    >
      <AnimatePresence>
        {items.map((item) => (
          <motion.div
            key={item.id}
            initial={{ opacity: 0, y: -12, scale: 0.96 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -10, scale: 0.96 }}
            transition={{ duration: 0.18, ease: [0.22, 1, 0.36, 1] }}
            className="pointer-events-auto inline-flex max-w-[90vw] items-center gap-2 rounded-full border border-[var(--color-line)] bg-[var(--color-ink)] px-4 py-2 text-xs font-medium text-[var(--color-bg)] shadow-[var(--shadow-popover)]"
          >
            {item.tone === "success" && (
              <CheckCircle size={15} weight="fill" className="shrink-0 text-[#4ed39a]" />
            )}
            {item.tone === "error" && (
              <WarningCircle size={15} weight="fill" className="shrink-0 text-[var(--color-up)]" />
            )}
            {item.tone === "info" && (
              <Info size={15} weight="fill" className="shrink-0 opacity-80" />
            )}
            <span className="truncate">{item.message}</span>
          </motion.div>
        ))}
      </AnimatePresence>
    </div>
  );
}
