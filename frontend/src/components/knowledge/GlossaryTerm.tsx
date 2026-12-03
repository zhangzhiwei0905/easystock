import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { GlossaryEntry } from "../../knowledge/types";

const VIEWPORT_MARGIN = 8;
const POPOVER_WIDTH = 320;
const POPOVER_GAP = 8;
/** 鼠标从触发器挪到浮层要跨过一段空隙，这段时间内不关闭。 */
const HOVER_GRACE_MS = 160;

/** 同一时刻只打开一个术语浮层：后打开的先关掉前一个。 */
let activeTerm: { token: symbol; close: () => void } | null = null;

function clamp(value: number, min: number, max: number): number {
  return Math.min(Math.max(value, min), max);
}

/**
 * 术语触发器：虚线下划线的行内按钮。悬停、聚焦、点击都会显示白话解释浮层。
 * 浮层挂载到文档顶层并按视口定位，避免被外层卡片裁切。
 */
export default function GlossaryTerm({ entry, children }: { entry: GlossaryEntry; children: ReactNode }) {
  const [token] = useState(() => Symbol("glossary-term"));
  const triggerRef = useRef<HTMLButtonElement>(null);
  const popoverRef = useRef<HTMLDivElement>(null);
  const closeTimer = useRef<number | undefined>(undefined);
  const tipId = useId();
  const [open, setOpen] = useState(false);
  const [position, setPosition] = useState({ left: 0, top: 0, width: POPOVER_WIDTH });

  const cancelClose = () => window.clearTimeout(closeTimer.current);

  const scheduleClose = () => {
    cancelClose();
    closeTimer.current = window.setTimeout(() => setOpen(false), HOVER_GRACE_MS);
  };

  function openTip() {
    cancelClose();
    if (activeTerm && activeTerm.token !== token) activeTerm.close();
    setOpen(true);
  }

  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    activeTerm = { token, close };

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") close();
    }

    function onPointerDown(event: PointerEvent) {
      const target = event.target as Node | null;
      if (target && (triggerRef.current?.contains(target) || popoverRef.current?.contains(target))) return;
      close();
    }

    document.addEventListener("keydown", onKeyDown);
    document.addEventListener("pointerdown", onPointerDown);
    return () => {
      cancelClose();
      if (activeTerm?.token === token) activeTerm = null;
      document.removeEventListener("keydown", onKeyDown);
      document.removeEventListener("pointerdown", onPointerDown);
    };
  }, [open, token]);

  useLayoutEffect(() => {
    if (!open) return;

    function place() {
      const trigger = triggerRef.current;
      const popover = popoverRef.current;
      if (!trigger || !popover) return;
      const rect = trigger.getBoundingClientRect();
      if (rect.bottom < 0 || rect.top > window.innerHeight) {
        setOpen(false);
        return;
      }
      const width = Math.min(POPOVER_WIDTH, window.innerWidth - VIEWPORT_MARGIN * 2);
      const height = popover.offsetHeight;
      const below = rect.bottom + POPOVER_GAP;
      const top =
        below + height <= window.innerHeight - VIEWPORT_MARGIN
          ? below
          : Math.max(VIEWPORT_MARGIN, rect.top - POPOVER_GAP - height);
      setPosition({
        left: clamp(rect.left, VIEWPORT_MARGIN, window.innerWidth - width - VIEWPORT_MARGIN),
        top,
        width,
      });
    }

    place();
    window.addEventListener("scroll", place, true);
    window.addEventListener("resize", place);
    return () => {
      window.removeEventListener("scroll", place, true);
      window.removeEventListener("resize", place);
    };
  }, [open, entry]);

  return (
    <>
      <button
        ref={triggerRef}
        type="button"
        className="knowledge-term"
        aria-describedby={open ? tipId : undefined}
        onMouseEnter={openTip}
        onMouseLeave={() => {
          if (!triggerRef.current?.matches(":focus-visible")) scheduleClose();
        }}
        onFocus={openTip}
        onBlur={() => {
          cancelClose();
          setOpen(false);
        }}
        onClick={openTip}
      >
        {children}
      </button>
      {open &&
        createPortal(
          <div
            ref={popoverRef}
            id={tipId}
            role="tooltip"
            onMouseEnter={cancelClose}
            onMouseLeave={scheduleClose}
            className="z-[70] max-h-[min(70vh,28rem)] overflow-y-auto rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4 shadow-[var(--shadow-popover)]"
            style={{ position: "fixed", left: position.left, top: position.top, width: position.width }}
          >
            <div className="text-sm font-semibold text-[var(--color-ink)]">{entry.term}</div>
            <div className="mt-2.5 text-[11px] font-medium text-[var(--color-ink-faint)]">大白话</div>
            <p className="mt-0.5 text-sm leading-6 text-[var(--color-ink)]">{entry.plain}</p>
            {entry.definition && (
              <>
                <div className="mt-2.5 border-t border-[var(--color-line-soft)] pt-2 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  专业定义
                </div>
                <p className="mt-0.5 text-xs leading-5 text-[var(--color-ink-soft)]">{entry.definition}</p>
              </>
            )}
          </div>,
          document.body
        )}
    </>
  );
}
