import { useState, useEffect, useRef, useCallback, useId } from "react";
import type { CSSProperties, MutableRefObject } from "react";
import { createPortal } from "react-dom";
import { AnimatePresence, motion } from "motion/react";
import { MagnifyingGlass } from "@phosphor-icons/react";
import { api } from "../api/client";
import { addStockHistory, getStockHistory, type StockHist } from "../lib/history";

export interface Hit {
  code: string;
  name: string;
  pinyin: string;
  /** 腾讯证券类型：GP-A / ETF / LOF / QDII-ETF；本地 A 股兜底为 GP-A */
  type?: string;
}

export default function StockSearch({
  initial = "",
  onPick,
  placeholder = "代码 / 名称或简写 / 拼音首字母，如 600519、513310、茅台、gzmt",
  submitLabel = "分析",
  clearOnPick = false,
  showButton = true,
  autoFocus = false,
  variant = "default",
  showRecent = false,
  shortcutHint,
  inputRef,
}: {
  initial?: string;
  /** 选中结果；hit 仅在来自候选列表时携带（直接输入 6 位代码回车时无） */
  onPick: (code: string, hit?: Hit) => void;
  placeholder?: string;
  submitLabel?: string;
  clearOnPick?: boolean;
  showButton?: boolean;
  autoFocus?: boolean;
  variant?: "default" | "header";
  showRecent?: boolean;
  shortcutHint?: string;
  inputRef?: MutableRefObject<HTMLInputElement | null>;
}) {
  const [q, setQ] = useState(initial);
  const [hits, setHits] = useState<Hit[]>([]);
  const [recent, setRecent] = useState<StockHist[]>([]);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [dropdownStyle, setDropdownStyle] = useState<CSSProperties>({});
  const boxRef = useRef<HTMLDivElement>(null);
  const inputBoxRef = useRef<HTMLDivElement>(null);
  const localInputRef = useRef<HTMLInputElement | null>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const seq = useRef(0);
  const listboxId = useId();

  useEffect(() => setQ(initial), [initial]);

  // 关闭下拉：点击外部
  useEffect(() => {
    function onDoc(e: MouseEvent) {
      const target = e.target as Node;
      if (boxRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  const updateDropdownPosition = useCallback(() => {
    const box = inputBoxRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    const gap = 8;
    const inset = 8;
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const width = Math.max(260, Math.min(rect.width, viewportWidth - inset * 2));
    const left = Math.min(Math.max(rect.left, inset), viewportWidth - width - inset);
    const below = viewportHeight - rect.bottom - gap - inset;
    const above = rect.top - gap - inset;
    const openUp = below < 160 && above > below;
    const maxHeight = Math.max(120, Math.min(340, openUp ? above : below));

    setDropdownStyle(
      openUp
        ? {
            position: "fixed",
            left,
            bottom: viewportHeight - rect.top + gap,
            width,
            maxHeight,
            zIndex: 9999,
          }
        : {
            position: "fixed",
            left,
            top: rect.bottom + gap,
            width,
            maxHeight,
            zIndex: 9999,
          }
    );
  }, []);

  const showingRecent = showRecent && !q.trim() && recent.length > 0;
  const hasMenu = open && (hits.length > 0 || showingRecent);

  useEffect(() => {
    if (!hasMenu) return;
    updateDropdownPosition();
    window.addEventListener("resize", updateDropdownPosition);
    window.addEventListener("scroll", updateDropdownPosition, true);
    return () => {
      window.removeEventListener("resize", updateDropdownPosition);
      window.removeEventListener("scroll", updateDropdownPosition, true);
    };
  }, [hasMenu, updateDropdownPosition]);

  // 防抖搜索
  const search = useCallback((value: string) => {
    const v = value.trim();
    if (!v) {
      setHits([]);
      if (!showRecent) setOpen(false);
      return;
    }
    const my = ++seq.current;
    api
      .get<{ results: Hit[] }>(`/api/stock/search?q=${encodeURIComponent(v)}`)
      .then((d) => {
        if (my === seq.current) {
          setHits(d.results || []);
          setActive(0);
          setOpen(true);
        }
      })
      .catch(() => {});
  }, [showRecent]);

  useEffect(() => {
    const t = setTimeout(() => search(q), 200);
    return () => clearTimeout(t);
  }, [q, search]);

  function choose(code: string, hit?: Hit) {
    setOpen(false);
    setHits([]);
    if (showRecent) {
      addStockHistory({ code, name: hit?.name || code });
    }
    if (clearOnPick) setQ("");
    localInputRef.current?.blur();
    onPick(code, hit);
  }

  function submit() {
    if (open && hits[active]) return choose(hits[active].code, hits[active]);
    const v = q.trim();
    if (/^\d{6}$/.test(v)) return choose(v); // 直接是6位代码
    if (hits[0]) return choose(hits[0].code, hits[0]); // 否则取最佳匹配
  }

  function onFocus() {
    if (q.trim()) {
      if (hits.length) setOpen(true);
      return;
    }
    if (showRecent) {
      const list = getStockHistory().slice(0, 6);
      setRecent(list);
      if (list.length > 0) setOpen(true);
    }
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, Math.max(hits.length - 1, 0)));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      submit();
    } else if (e.key === "Escape") {
      setOpen(false);
      localInputRef.current?.blur();
    }
  }

  const isHeader = variant === "header";

  const dropdown = createPortal(
    <AnimatePresence>
      {hasMenu && (
        <motion.ul
          ref={menuRef}
          id={listboxId}
          role="listbox"
          aria-label="股票搜索结果"
          style={dropdownStyle}
          initial={{ opacity: 0, y: -4, scale: 0.99 }}
          animate={{ opacity: 1, y: 0, scale: 1 }}
          exit={{ opacity: 0, y: -4, scale: 0.99 }}
          transition={{ duration: 0.14, ease: "easeOut" }}
          className="overflow-auto rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-1.5 shadow-[var(--shadow-popover)]"
        >
          {showingRecent ? (
            <li className="px-3.5 py-2">
              <div className="mb-2 text-[11px] font-medium text-[var(--color-ink-faint)]">
                最近速查
              </div>
              <div className="flex flex-wrap gap-1.5">
                {recent.map((item) => (
                  <button
                    key={item.code}
                    type="button"
                    onMouseDown={(e) => {
                      e.preventDefault();
                      choose(item.code, { code: item.code, name: item.name, pinyin: "" });
                    }}
                    className="inline-flex items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 py-1 text-xs text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)] active:scale-[0.98]"
                  >
                    <span className="font-medium">{item.name}</span>
                    <span className="tnum text-[11px] text-[var(--color-ink-faint)]">{item.code}</span>
                  </button>
                ))}
              </div>
            </li>
          ) : (
            hits.map((h, i) => (
              <li
                key={h.code}
                id={`${listboxId}-${h.code}`}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(h.code, h);
                }}
                className={`flex min-h-11 cursor-pointer items-center gap-3 px-4 py-2 transition-colors ${
                  i === active ? "bg-[var(--color-surface2)]" : ""
                }`}
              >
                <span className="tnum w-16 shrink-0 text-sm font-medium text-[var(--color-ink)]">
                  {h.code}
                </span>
                <span className="flex-1 text-sm text-[var(--color-ink)]">{h.name}</span>
                {h.type && !h.type.startsWith("GP-A") && (
                  <span className="shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-ink-soft)]">
                    {h.type.includes("ETF") ? "ETF" : h.type === "LOF" ? "LOF" : "基金"}
                  </span>
                )}
                <span className="tnum text-xs uppercase text-[var(--color-ink-faint)]">
                  {h.pinyin}
                </span>
              </li>
            ))
          )}
        </motion.ul>
      )}
    </AnimatePresence>,
    document.body
  );

  return (
    <>
      <div ref={boxRef} className="relative flex flex-1 gap-2">
        <div ref={inputBoxRef} className="relative flex-1">
          <MagnifyingGlass
            size={isHeader ? 16 : 18}
            className={`pointer-events-none absolute top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)] ${
              isHeader ? "left-3.5" : "left-3.5"
            }`}
          />
          <input
            ref={(node) => {
              localInputRef.current = node;
              if (inputRef) inputRef.current = node;
            }}
            value={q}
            type="search"
            role="combobox"
            aria-label="搜索股票或 ETF 代码、名称或拼音"
            aria-autocomplete="list"
            aria-expanded={hasMenu}
            aria-controls={listboxId}
            aria-activedescendant={open && hits[active] ? `${listboxId}-${hits[active].code}` : undefined}
            autoComplete="off"
            autoFocus={autoFocus}
            spellCheck={false}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKey}
            onFocus={onFocus}
            placeholder={placeholder}
            className={
              isHeader
                ? "h-10 w-full rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)]/85 py-2 pl-10 pr-16 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-xs placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-ink)] focus:bg-[var(--color-surface)]"
                : "h-12 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-3 pl-11 pr-4 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-sm placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-ink)] md:text-sm md:placeholder:text-sm"
            }
          />
          {isHeader && shortcutHint && !q && (
            <kbd className="pointer-events-none absolute right-3 top-1/2 -translate-y-1/2 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-ink-faint)]">
              {shortcutHint}
            </kbd>
          )}
        </div>
        {showButton && (
          <button
            type="button"
            onClick={submit}
            className="min-h-12 rounded-full bg-[var(--color-ink)] px-6 text-sm font-medium text-[var(--color-bg)] transition-opacity duration-150 hover:opacity-85 active:scale-[0.98]"
          >
            {submitLabel}
          </button>
        )}
      </div>
      {dropdown}
    </>
  );
}
