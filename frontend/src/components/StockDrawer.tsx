import { useEffect, useId, useRef } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import { ArrowSquareOut, X } from "@phosphor-icons/react";
import StockDetail from "../pages/stock/StockDetail";
import { addStockHistory } from "../lib/history";

/** 个股详情抽屉：与综合分析共用同一套详情与页签。 */
export default function StockDrawer({
  code,
  name,
  onClose,
}: {
  code: string | null;
  name?: string;
  onClose: () => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);
  const restoreRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  const titleId = useId();

  useEffect(() => {
    onCloseRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    if (!code) return;
    restoreRef.current =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    const focusTimer = window.setTimeout(() => closeRef.current?.focus(), 0);
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onCloseRef.current();
    };
    document.addEventListener("keydown", onKey);
    return () => {
      window.clearTimeout(focusTimer);
      document.removeEventListener("keydown", onKey);
      document.body.style.overflow = overflow;
      const target = restoreRef.current;
      if (target?.isConnected) target.focus();
    };
  }, [code]);

  return createPortal(
    <AnimatePresence>
      {code && (
        <div
          className="fixed inset-0 z-[70]"
          role="dialog"
          aria-modal="true"
          aria-labelledby={titleId}
        >
          <motion.div
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="absolute inset-0 bg-black/45 backdrop-blur-[2px]"
            aria-hidden="true"
            onMouseDown={() => onCloseRef.current()}
          />
          <motion.aside
            initial={{ x: "100%" }}
            animate={{ x: 0 }}
            exit={{ x: "100%" }}
            transition={{ duration: 0.24, ease: [0.22, 1, 0.36, 1] }}
            className="absolute inset-y-0 right-0 flex w-full flex-col border-l border-[var(--color-line)] bg-[var(--color-bg)] shadow-[var(--shadow-popover)] sm:w-[min(1000px,94vw)]"
          >
            <header className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--color-line)] bg-[var(--color-surface)]/95 px-4 pb-3 pt-[max(0.75rem,env(safe-area-inset-top))] backdrop-blur-xl sm:px-5">
              <div className="flex min-w-0 items-center gap-2">
                <h2
                  id={titleId}
                  className="truncate text-sm font-semibold text-[var(--color-ink)]"
                >
                  {name || "个股详情"}
                </h2>
                <span className="tnum shrink-0 text-[11px] text-[var(--color-ink-faint)]">
                  {code}
                </span>
              </div>
              <div className="flex shrink-0 items-center gap-1.5">
                <Link
                  to={`/stock/${code}`}
                  onClick={() => onCloseRef.current()}
                  title="在综合分析中打开"
                  className="inline-flex min-h-9 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)] active:scale-[0.98]"
                >
                  <ArrowSquareOut size={14} weight="bold" />
                  <span className="hidden sm:inline">完整页面</span>
                </Link>
                <button
                  ref={closeRef}
                  type="button"
                  onClick={() => onCloseRef.current()}
                  aria-label="关闭个股详情"
                  title="关闭（Esc）"
                  className="grid h-9 w-9 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)] active:scale-[0.98]"
                >
                  <X size={16} weight="bold" />
                </button>
              </div>
            </header>
            <div className="min-h-0 flex-1 overflow-y-auto overscroll-contain">
              <div className="mx-auto max-w-[1200px] px-4 py-4 pb-[max(1.25rem,env(safe-area-inset-bottom))] sm:px-6 sm:py-5">
                <StockDetail code={code} onNameResolved={addStockHistory} />
              </div>
            </div>
          </motion.aside>
        </div>
      )}
    </AnimatePresence>,
    document.body
  );
}
