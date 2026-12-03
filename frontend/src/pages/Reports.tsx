import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { ArrowSquareOut, CaretLeft, CaretRight, SidebarSimple, X } from "@phosphor-icons/react";
import { useFetch } from "../lib/useFetch";
import { Loading, ErrorBox, EmptyState } from "../components/ui";
import { useStockDrawer } from "../components/StockDrawerProvider";
import { autoLinkReportStocks, type StockNameEntry } from "../lib/reportStockLinks";
import { useTheme } from "../lib/theme";

interface ReportItem {
  date: string;
  kind: "close" | "morning";
  title: string;
  size: number;
}

interface ReportsResponse {
  reports: ReportItem[];
}

interface StockDirectoryResponse {
  stocks: StockNameEntry[];
}

interface DayGroup {
  date: string;
  weekday: string;
  close?: ReportItem;
  morning?: ReportItem;
}

type KindFilter = "all" | "close" | "morning";

const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"] as const;

const FILTER_OPTIONS: { key: KindFilter; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "close", label: "收盘" },
  { key: "morning", label: "早报" },
];

function getWeekday(dateStr: string): string {
  const parts = dateStr.split("-").map((n) => Number.parseInt(n, 10));
  if (parts.length !== 3 || parts.some(Number.isNaN)) return "";
  const dt = new Date(parts[0], parts[1] - 1, parts[2]);
  return WEEKDAYS[dt.getDay()] ?? "";
}

const isDesktop = () => window.matchMedia("(min-width: 1024px)").matches;

/** 日报中心：左侧按交易日聚合展示早报与收盘，右侧提供简洁顶栏与全屏读报区。 */
export default function Reports() {
  const { data, loading, error } = useFetch<ReportsResponse>("/api/reports");
  const stockDirectory = useFetch<StockDirectoryResponse>("/api/stock/names", {
    staleTime: 6 * 60 * 60 * 1000,
    persist: true,
  });
  const { theme } = useTheme();
  const [active, setActive] = useState<string | null>(null);
  const [kindFilter, setKindFilter] = useState<KindFilter>("all");
  const [sidebarOpen, setSidebarOpen] = useState(() => isDesktop());
  const [frameLoaded, setFrameLoaded] = useState(false);
  const { open } = useStockDrawer();
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const frameCleanupRef = useRef<(() => void) | null>(null);

  const reports = useMemo(() => data?.reports || [], [data]);

  const dayGroups = useMemo<DayGroup[]>(() => {
    const map = new Map<string, DayGroup>();
    for (const item of reports) {
      let group = map.get(item.date);
      if (!group) {
        group = { date: item.date, weekday: getWeekday(item.date) };
        map.set(item.date, group);
      }
      if (item.kind === "close") group.close = item;
      else group.morning = item;
    }
    return Array.from(map.values()).sort((a, b) => b.date.localeCompare(a.date));
  }, [reports]);

  const filteredDays = useMemo(() => {
    if (kindFilter === "all") return dayGroups;
    return dayGroups.filter((d) => (kindFilter === "close" ? Boolean(d.close) : Boolean(d.morning)));
  }, [dayGroups, kindFilter]);

  useEffect(() => {
    if (!active && reports.length > 0) {
      setActive(`${reports[0].date}#${reports[0].kind}`);
    }
  }, [reports, active]);

  const activeItem = reports.find((r) => `${r.date}#${r.kind}` === active) || null;
  const activeDay = activeItem ? dayGroups.find((d) => d.date === activeItem.date) || null : null;
  const reportUrl = activeItem
    ? `/api/reports/${activeItem.date}/html?kind=${activeItem.kind}&theme=${theme}`
    : null;

  useEffect(() => {
    setFrameLoaded(false);
  }, [reportUrl]);

  const directory = stockDirectory.data?.stocks;

  const bindReportFrame = useCallback(() => {
    frameCleanupRef.current?.();
    frameCleanupRef.current = null;
    setFrameLoaded(true);
    const doc = iframeRef.current?.contentDocument;
    const frameWindow = iframeRef.current?.contentWindow as
      | (Window & { STOCK_DATA?: unknown })
      | null;
    if (!doc?.body) return;
    autoLinkReportStocks(doc, {
      snapshot: frameWindow?.STOCK_DATA,
      directory,
    });

    const openFromTarget = (target: EventTarget | null) => {
      const link = (target as Element | null)?.closest?.("[data-code]");
      if (!link) return false;
      const code = (link.getAttribute("data-code") || "").replace(/\D/g, "");
      if (!/^\d{6}$/.test(code)) return false;
      const name =
        link.getAttribute("data-name") || link.textContent?.trim() || undefined;
      open(code, name);
      return true;
    };

    const onClick = (event: MouseEvent) => {
      if (!openFromTarget(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== "Enter" && event.key !== " ") return;
      if (!openFromTarget(event.target)) return;
      event.preventDefault();
      event.stopPropagation();
    };
    doc.addEventListener("click", onClick, true);
    doc.addEventListener("keydown", onKeyDown, true);
    frameCleanupRef.current = () => {
      doc.removeEventListener("click", onClick, true);
      doc.removeEventListener("keydown", onKeyDown, true);
    };
  }, [directory, open]);

  useEffect(() => {
    if (iframeRef.current?.contentDocument?.body) bindReportFrame();
  }, [bindReportFrame]);

  useEffect(() => () => frameCleanupRef.current?.(), []);

  if (loading) return <Loading label="加载日报目录" />;
  if (error) return <ErrorBox message={error} />;
  if (reports.length === 0) {
    return <EmptyState label="暂无报告。每天 9:00 财经早报、交易日 15:10 收盘日报自动生成后同步到此处。" />;
  }

  const pick = (key: string) => {
    setActive(key);
    if (!isDesktop()) setSidebarOpen(false);
  };

  const pickDayPreferred = (day: DayGroup): ReportItem | undefined => {
    if (kindFilter === "morning") return day.morning || day.close;
    return day.close || day.morning;
  };

  const activeDayIndex = activeDay
    ? filteredDays.findIndex((d) => d.date === activeDay.date)
    : -1;
  const olderDay =
    activeDayIndex >= 0 && activeDayIndex < filteredDays.length - 1
      ? filteredDays[activeDayIndex + 1]
      : null;
  const newerDay = activeDayIndex > 0 ? filteredDays[activeDayIndex - 1] : null;

  const sidebarBody = (
    <>
      <div className="flex flex-none items-center justify-between border-b border-[var(--color-line)] px-4 py-3">
        <span className="text-xs font-semibold text-[var(--color-ink)]">日报归档</span>
        <button
          type="button"
          onClick={() => setSidebarOpen(false)}
          aria-label="收起目录"
          title="收起目录"
          className="grid h-8 w-8 place-items-center rounded-full border border-transparent text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-line)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
        >
          <span className="hidden lg:inline">
            <SidebarSimple size={15} weight="bold" />
          </span>
          <span className="lg:hidden">
            <X size={15} weight="bold" />
          </span>
        </button>
      </div>

      <div className="flex-none space-y-2 border-b border-[var(--color-line-soft)] px-3.5 py-3">
        <div className="grid grid-cols-3 gap-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-1">
          {FILTER_OPTIONS.map((opt) => {
            const on = kindFilter === opt.key;
            return (
              <button
                key={opt.key}
                type="button"
                onClick={() => setKindFilter(opt.key)}
                className={`relative rounded-full py-1 text-xs font-medium transition-colors active:scale-[0.98] ${
                  on
                    ? "text-[var(--color-bg)]"
                    : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                }`}
              >
                {on && (
                  <motion.span
                    layoutId="reports-filter-pill"
                    transition={{ type: "spring", stiffness: 520, damping: 38 }}
                    className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                  />
                )}
                <span className="relative z-10">{opt.label}</span>
              </button>
            );
          })}
        </div>
        <p className="px-1 text-[11px] leading-4 text-[var(--color-ink-faint)]">
          同日早报与收盘已合并展示，正文个股均可点击查询
        </p>
      </div>

      <div className="flex-1 space-y-2 overflow-y-auto overscroll-contain p-3">
        {filteredDays.map((day, idx) => {
          const isCurrentDay = activeItem?.date === day.date;
          const displayItem =
            isCurrentDay && activeItem
              ? activeItem
              : pickDayPreferred(day);
          if (!displayItem) return null;

          const closeActive = isCurrentDay && activeItem?.kind === "close";
          const morningActive = isCurrentDay && activeItem?.kind === "morning";

          return (
            <div
              key={day.date}
              role="button"
              tabIndex={0}
              onClick={() => pick(`${day.date}#${displayItem.kind}`)}
              onKeyDown={(e) => {
                if (e.key === "Enter" || e.key === " ") {
                  e.preventDefault();
                  pick(`${day.date}#${displayItem.kind}`);
                }
              }}
              className={`cursor-pointer rounded-lg border p-3 transition-colors ${
                isCurrentDay
                  ? "border-[var(--color-ink)] bg-[var(--color-surface2)]/75"
                  : "border-[var(--color-line-soft)] bg-[var(--color-surface)] hover:border-[var(--color-line)] hover:bg-[var(--color-surface2)]/40"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  {idx === 0 && kindFilter === "all" && (
                    <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[var(--color-ink)]" />
                  )}
                  <span className="tnum text-[13px] font-semibold text-[var(--color-ink)]">
                    {day.date.slice(5)}
                  </span>
                  <span className="text-[11px] text-[var(--color-ink-faint)]">
                    {day.weekday}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-1">
                  {day.close && (kindFilter === "all" || kindFilter === "close") && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        pick(`${day.date}#close`);
                      }}
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-colors active:scale-[0.98] ${
                        closeActive
                          ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                          : "border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)] hover:text-[var(--color-ink)]"
                      }`}
                    >
                      收盘
                    </button>
                  )}
                  {day.morning && (kindFilter === "all" || kindFilter === "morning") && (
                    <button
                      type="button"
                      onClick={(e) => {
                        e.stopPropagation();
                        pick(`${day.date}#morning`);
                      }}
                      className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium transition-colors active:scale-[0.98] ${
                        morningActive
                          ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                          : "border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)] hover:text-[var(--color-ink)]"
                      }`}
                    >
                      早报
                    </button>
                  )}
                </div>
              </div>

              <p
                className={`mt-2 line-clamp-2 text-xs leading-relaxed ${
                  isCurrentDay ? "text-[var(--color-ink)]" : "text-[var(--color-ink-soft)]"
                }`}
              >
                {displayItem.title}
              </p>
            </div>
          );
        })}
      </div>
    </>
  );

  return (
    <div className="fixed inset-x-0 bottom-0 top-16 z-10 flex bg-[var(--color-bg)] lg:left-[232px]">
      {/* 移动端目录抽屉与遮罩 */}
      <AnimatePresence>
        {sidebarOpen && (
          <div className="fixed inset-x-0 bottom-0 top-16 z-30 lg:hidden">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.16 }}
              className="absolute inset-0 bg-black/40 backdrop-blur-xs"
              onClick={() => setSidebarOpen(false)}
            />
            <motion.aside
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              className="relative flex h-full w-80 max-w-[88vw] flex-col border-r border-[var(--color-line)] bg-[var(--color-bg)] shadow-[var(--shadow-popover)]"
            >
              {sidebarBody}
            </motion.aside>
          </div>
        )}
      </AnimatePresence>

      {/* 桌面端常驻侧栏目录（可收起） */}
      {sidebarOpen && (
        <aside className="hidden w-80 shrink-0 flex-col border-r border-[var(--color-line)] bg-[var(--color-bg)] lg:flex">
          {sidebarBody}
        </aside>
      )}

      {/* 右侧读报主区：顶部极简控制条 + 全屏日报正文 */}
      <div className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center justify-between gap-2 border-b border-[var(--color-line)] bg-[var(--color-bg)] px-3 sm:px-4">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              aria-label={sidebarOpen ? "收起日报目录" : "展开日报目录"}
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)] active:scale-[0.98]"
            >
              <SidebarSimple size={14} weight="bold" />
              <span>{sidebarOpen ? "收起" : "目录"}</span>
            </button>
            {activeDay && (
              <span className="tnum truncate text-xs font-medium text-[var(--color-ink)]">
                <span className="sm:hidden">{activeDay.date.slice(5)}</span>
                <span className="hidden sm:inline">
                  {activeDay.date}
                  {activeDay.weekday && (
                    <span className="ml-1.5 font-normal text-[var(--color-ink-faint)]">
                      {activeDay.weekday}
                    </span>
                  )}
                </span>
              </span>
            )}
          </div>

          {activeDay && (
            <div className="flex shrink-0 items-center gap-0.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-0.5 sm:gap-1">
              {activeDay.close && activeDay.morning ? (
                (["close", "morning"] as const).map((k) => {
                  const selected = activeItem?.kind === k;
                  return (
                    <button
                      key={k}
                      type="button"
                      onClick={() => pick(`${activeDay.date}#${k}`)}
                      className={`relative rounded-full px-2.5 py-1 text-xs font-medium transition-colors active:scale-[0.98] sm:px-3 ${
                        selected
                          ? "text-[var(--color-bg)]"
                          : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                      }`}
                    >
                      {selected && (
                        <motion.span
                          layoutId="reports-active-kind"
                          transition={{ type: "spring", stiffness: 520, damping: 38 }}
                          className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                        />
                      )}
                      <span className="relative z-10">
                        {k === "close" ? "收盘日报" : "财经早报"}
                      </span>
                    </button>
                  );
                })
              ) : (
                <span className="rounded-full px-3 py-1 text-xs font-medium text-[var(--color-ink)]">
                  {activeItem?.kind === "morning" ? "财经早报" : "收盘日报"}
                </span>
              )}
            </div>
          )}

          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              disabled={!olderDay}
              onClick={() => {
                if (!olderDay) return;
                const target = pickDayPreferred(olderDay);
                if (target) pick(`${olderDay.date}#${target.kind}`);
              }}
              aria-label="上一交易日（更早）"
              title="前一日（更早）"
              className="grid h-8 w-8 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-35"
            >
              <CaretLeft size={14} weight="bold" />
            </button>
            <button
              type="button"
              disabled={!newerDay}
              onClick={() => {
                if (!newerDay) return;
                const target = pickDayPreferred(newerDay);
                if (target) pick(`${newerDay.date}#${target.kind}`);
              }}
              aria-label="下一交易日（更新）"
              title="后一日（更新）"
              className="grid h-8 w-8 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-35"
            >
              <CaretRight size={14} weight="bold" />
            </button>
            {reportUrl && (
              <a
                href={reportUrl}
                target="_blank"
                rel="noreferrer"
                title="在新窗口打开纯 HTML"
                className="inline-flex h-8 items-center gap-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/50 hover:text-[var(--color-ink)]"
              >
                <ArrowSquareOut size={13} weight="bold" />
                <span className="hidden sm:inline">新窗口</span>
              </a>
            )}
          </div>
        </div>

        <iframe
          ref={iframeRef}
          key={`${active}-${theme}`}
          onLoad={bindReportFrame}
          src={reportUrl || undefined}
          title={active || "daily-report"}
          className={`min-h-0 w-full flex-1 overscroll-contain border-0 bg-[var(--color-bg)] transition-opacity duration-200 ${
            frameLoaded ? "opacity-100" : "opacity-0"
          }`}
        />
      </div>
    </div>
  );
}
