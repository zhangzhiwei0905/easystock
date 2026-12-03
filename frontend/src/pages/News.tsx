import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { motion } from "motion/react";
import {
  ArrowClockwise,
  ArrowSquareOut,
  BookmarkSimple,
  FunnelSimple,
  MagnifyingGlass,
  Pause,
  Play,
  WarningCircle,
  X,
} from "@phosphor-icons/react";
import { api, ApiError, AUTH_CHANGE_EVENT, getToken } from "../api/client";
import StockLink from "../components/StockLink";
import { Card, CardHead, EmptyState, ErrorBox, Loading, Pill } from "../components/ui";
import NewsAiDigestCard from "./news/NewsAiDigestCard";

const POLL_INTERVAL_MS = 60_000;
const PAGE_LIMIT = 50;
const SUMMARY_COLLAPSE_LEN = 220;

type NewsSourceKey = "all" | "cls" | "eastmoney" | "wallstreetcn";
type NewsCategoryKey = "all" | "a_stock" | "macro" | "global";

interface NewsStock {
  code: string;
  name: string;
}

interface NewsMatchedMine {
  code: string;
  name: string;
  relations: string[];
}

interface NewsItem {
  id: string;
  source: "cls" | "eastmoney" | "wallstreetcn";
  source_label: string;
  also_sources: string[];
  title: string;
  summary: string;
  published_at: string;
  timestamp: number;
  importance: "high" | "normal";
  category: "a_stock" | "macro" | "global";
  tags: string[];
  stocks: NewsStock[];
  matched_mine?: NewsMatchedMine[];
  url: string;
}

interface NewsSourceStatus {
  source: "cls" | "eastmoney" | "wallstreetcn";
  label: string;
  status: "ok" | "stale" | "error" | "idle";
  count: number;
  updated_at: string | null;
  error: string | null;
}

interface NewsMineSummary {
  logged_in: boolean;
  tracked_count: number;
  matched_count: number;
  holding_matched_count: number;
  matched_items: NewsItem[];
}

interface NewsFeedResp {
  items: NewsItem[];
  total: number;
  has_more: boolean;
  next_before: number | null;
  sources: NewsSourceStatus[];
  mine_summary?: NewsMineSummary;
  fetched_at: string;
}

const SOURCE_OPTIONS: { key: NewsSourceKey; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "cls", label: "财联社" },
  { key: "eastmoney", label: "东方财富" },
  { key: "wallstreetcn", label: "华尔街见闻" },
];

const CATEGORY_OPTIONS: { key: NewsCategoryKey; label: string }[] = [
  { key: "all", label: "全部" },
  { key: "a_stock", label: "A股" },
  { key: "macro", label: "宏观" },
  { key: "global", label: "全球" },
];

const CATEGORY_LABELS: Record<NewsItem["category"], string> = {
  a_stock: "A股",
  macro: "宏观",
  global: "全球",
};

function formatClock(d: Date): string {
  return `${String(d.getHours()).padStart(2, "0")}:${String(d.getMinutes()).padStart(2, "0")}:${String(d.getSeconds()).padStart(2, "0")}`;
}

function formatDayHeading(dateStr: string): string {
  const now = new Date();
  const today = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const yestDate = new Date(now.getTime() - 86_400_000);
  const yesterday = `${yestDate.getFullYear()}-${String(yestDate.getMonth() + 1).padStart(2, "0")}-${String(yestDate.getDate()).padStart(2, "0")}`;
  if (dateStr === today) return `今天 · ${dateStr}`;
  if (dateStr === yesterday) return `昨天 · ${dateStr}`;
  return dateStr;
}

function sourceTone(src: NewsItem["source"]): "up" | "default" | "gold" {
  if (src === "cls") return "up";
  if (src === "wallstreetcn") return "gold";
  return "default";
}

function statusDotClass(status: NewsSourceStatus["status"]): string {
  if (status === "ok") return "bg-[var(--color-down)]";
  if (status === "stale") return "bg-[var(--color-gold)]";
  if (status === "error") return "bg-[var(--color-up)]";
  return "bg-[var(--color-ink-faint)]";
}

function buildFeedPath(params: {
  source: NewsSourceKey;
  category: NewsCategoryKey;
  importantOnly: boolean;
  mineOnly: boolean;
  q: string;
  before?: number | null;
  refresh?: boolean;
}): string {
  const qs = new URLSearchParams();
  qs.set("source", params.source);
  qs.set("category", params.category);
  qs.set("limit", String(PAGE_LIMIT));
  if (params.importantOnly) qs.set("important_only", "true");
  if (params.mineOnly) qs.set("mine_only", "true");
  if (params.q.trim()) qs.set("q", params.q.trim());
  if (params.before != null) qs.set("before", String(params.before));
  if (params.refresh) qs.set("refresh", "true");
  return `/api/news/feed?${qs.toString()}`;
}

/** 仅用于展示当前页面可见的增量提示，不改变已加载更早分页的顺序 */
function countNewerItems(incoming: NewsItem[], current: NewsItem[]): number {
  if (!current.length) return incoming.length;
  const existingIds = new Set(current.map((it) => it.id));
  const headTs = current[0].timestamp;
  let count = 0;
  for (const it of incoming) {
    if (!existingIds.has(it.id) && it.timestamp >= headTs) {
      count += 1;
    }
  }
  return count;
}

function mergeIncomingWithLoaded(incoming: NewsItem[], current: NewsItem[]): NewsItem[] {
  const incomingIds = new Set(incoming.map((it) => it.id));
  const olderTail = current.filter((it) => !incomingIds.has(it.id));
  return [...incoming, ...olderTail];
}

export default function News() {
  const [loggedIn, setLoggedIn] = useState(() => Boolean(getToken()));
  const [source, setSource] = useState<NewsSourceKey>("all");
  const [category, setCategory] = useState<NewsCategoryKey>("all");
  const [importantOnly, setImportantOnly] = useState(false);
  const [mineOnly, setMineOnly] = useState(false);
  const [authPrompt, setAuthPrompt] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [autoRefresh, setAutoRefresh] = useState(true);

  const [items, setItems] = useState<NewsItem[]>([]);
  const [sourcesStatus, setSourcesStatus] = useState<NewsSourceStatus[]>([]);
  const [mineSummary, setMineSummary] = useState<NewsMineSummary | null>(null);
  const [hasMore, setHasMore] = useState(false);
  const [nextBefore, setNextBefore] = useState<number | null>(null);
  const [updatedAt, setUpdatedAt] = useState<string>("");

  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [initialError, setInitialError] = useState<string | null>(null);
  const [refreshWarning, setRefreshWarning] = useState<string | null>(null);

  const [pendingResp, setPendingResp] = useState<NewsFeedResp | null>(null);
  const [pendingCount, setPendingCount] = useState(0);
  const [expandedIds, setExpandedIds] = useState<Record<string, boolean>>({});

  const reqSeqRef = useRef(0);
  const itemsRef = useRef<NewsItem[]>([]);
  itemsRef.current = items;

  // 监听站内登录/注销事件，实时同步个性化匹配状态
  useEffect(() => {
    function syncAuth() {
      const authed = Boolean(getToken());
      setLoggedIn(authed);
      if (!authed) {
        setMineOnly(false);
      } else {
        setAuthPrompt(false);
      }
    }
    window.addEventListener(AUTH_CHANGE_EVENT, syncAuth);
    return () => window.removeEventListener(AUTH_CHANGE_EVENT, syncAuth);
  }, []);

  // 搜索框防抖（300ms）
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQuery(searchInput.trim());
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const applyFreshResponse = useCallback((resp: NewsFeedResp, preserveTail: boolean) => {
    setItems((prev) => (preserveTail && prev.length > 0 ? mergeIncomingWithLoaded(resp.items, prev) : resp.items));
    setSourcesStatus(resp.sources || []);
    if (resp.mine_summary) {
      setMineSummary(resp.mine_summary);
    }
    if (!preserveTail || itemsRef.current.length <= PAGE_LIMIT) {
      setHasMore(resp.has_more);
      setNextBefore(resp.next_before);
    }
    setUpdatedAt(formatClock(new Date()));
    setPendingResp(null);
    setPendingCount(0);
    setInitialError(null);
    setRefreshWarning(null);
  }, []);

  const fetchFeed = useCallback(
    async (mode: "initial" | "manual" | "poll") => {
      const seq = ++reqSeqRef.current;
      const isInitial = mode === "initial";
      if (isInitial) {
        setLoading(true);
        setInitialError(null);
      } else {
        setRefreshing(true);
      }

      try {
        const resp = await api.get<NewsFeedResp>(
          buildFeedPath({
            source,
            category,
            importantOnly,
            mineOnly: loggedIn && mineOnly,
            q: debouncedQuery,
            refresh: mode === "manual",
          })
        );
        if (seq !== reqSeqRef.current) return;

        if (mode === "poll" && itemsRef.current.length > 0) {
          const newer = countNewerItems(resp.items, itemsRef.current);
          const nearTop = typeof window !== "undefined" ? window.scrollY < 120 : true;
          setSourcesStatus(resp.sources || []);
          if (resp.mine_summary) setMineSummary(resp.mine_summary);
          setUpdatedAt(formatClock(new Date()));
          setRefreshWarning(null);

          if (newer > 0 && !nearTop) {
            setPendingResp(resp);
            setPendingCount(newer);
          } else {
            applyFreshResponse(resp, true);
          }
        } else {
          applyFreshResponse(resp, mode === "manual");
        }
      } catch (err) {
        if (seq !== reqSeqRef.current) return;
        const msg = err instanceof ApiError ? err.message : "加载快讯失败，请稍后重试";
        if (itemsRef.current.length === 0) {
          setInitialError(msg);
        } else {
          setRefreshWarning(`刷新失败：${msg}`);
        }
      } finally {
        if (seq === reqSeqRef.current) {
          setLoading(false);
          setRefreshing(false);
        }
      }
    },
    [source, category, importantOnly, mineOnly, loggedIn, debouncedQuery, applyFreshResponse]
  );

  // 筛选条件或登录态变化时拉取最新一页
  useEffect(() => {
    setPendingResp(null);
    setPendingCount(0);
    fetchFeed("initial");
  }, [fetchFeed]);

  // 60 秒自动轮询（不中断当前阅读位置）
  useEffect(() => {
    if (!autoRefresh) return;
    const timer = window.setInterval(() => {
      fetchFeed("poll");
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [autoRefresh, fetchFeed]);

  async function handleLoadMore() {
    if (!hasMore || nextBefore == null || loadingMore) return;
    setLoadingMore(true);
    try {
      const resp = await api.get<NewsFeedResp>(
        buildFeedPath({
          source,
          category,
          importantOnly,
          mineOnly: loggedIn && mineOnly,
          q: debouncedQuery,
          before: nextBefore,
        })
      );
      setItems((prev) => {
        const seen = new Set(prev.map((it) => it.id));
        const extra = resp.items.filter((it) => !seen.has(it.id));
        return [...prev, ...extra];
      });
      setHasMore(resp.has_more);
      setNextBefore(resp.next_before);
      setSourcesStatus(resp.sources || []);
      if (resp.mine_summary) setMineSummary(resp.mine_summary);
    } catch (err) {
      const msg = err instanceof ApiError ? err.message : "加载更多失败";
      setRefreshWarning(msg);
    } finally {
      setLoadingMore(false);
    }
  }

  function applyPendingAndScrollTop() {
    if (!pendingResp) return;
    applyFreshResponse(pendingResp, true);
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function toggleExpand(id: string) {
    setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }));
  }

  function handleToggleMineOnly() {
    if (!loggedIn) {
      setAuthPrompt((v) => !v);
      return;
    }
    setAuthPrompt(false);
    setMineOnly((v) => !v);
  }

  // 按日期分组用于时间轴日期分隔线
  const groupedByDay = useMemo(() => {
    const groups: { day: string; rows: NewsItem[] }[] = [];
    for (const it of items) {
      const day = it.published_at ? it.published_at.slice(0, 10) : "未知日期";
      const last = groups[groups.length - 1];
      if (!last || last.day !== day) {
        groups.push({ day, rows: [it] });
      } else {
        last.rows.push(it);
      }
    }
    return groups;
  }, [items]);

  const degradedSources = useMemo(
    () => sourcesStatus.filter((s) => s.status === "error" || s.status === "stale"),
    [sourcesStatus]
  );

  const sourceStatusMap = useMemo(
    () => Object.fromEntries(sourcesStatus.map((s) => [s.source, s])) as Record<string, NewsSourceStatus>,
    [sourcesStatus]
  );

  return (
    <div className="space-y-4 xl:grid xl:grid-cols-[minmax(0,1fr)_360px] xl:items-start xl:gap-4 xl:space-y-0">
      {/* 左侧主栏：筛选控制与 7x24 快讯流 */}
      <div className="min-w-0 space-y-4">
        <Card>
          <div className="space-y-4 px-4 py-4 sm:px-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="flex flex-wrap items-center gap-2.5">
                  <h1 className="text-2xl font-medium tracking-[-0.02em] text-[var(--color-ink)]">实时快讯</h1>
                  <Pill tone={autoRefresh ? "down" : "default"}>
                    {autoRefresh ? "60秒自动刷新" : "自动刷新已暂停"}
                  </Pill>
                  {updatedAt && (
                    <span className="tnum text-xs text-[var(--color-ink-faint)]">
                      更新 {updatedAt}
                    </span>
                  )}
                </div>
                <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">
                  聚合财联社、东方财富、华尔街见闻 7×24 财经电报；点击个股标签可直接展开侧滑详情
                </p>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  onClick={() => setAutoRefresh((v) => !v)}
                  className="inline-flex min-h-9 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)]"
                >
                  {autoRefresh ? <Pause size={14} /> : <Play size={14} />}
                  <span>{autoRefresh ? "暂停刷新" : "恢复刷新"}</span>
                </button>
                <button
                  type="button"
                  disabled={refreshing || loading}
                  onClick={() => fetchFeed("manual")}
                  className="inline-flex min-h-9 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]/45 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <ArrowClockwise size={14} className={refreshing ? "animate-spin" : ""} />
                  <span>{refreshing ? "刷新中" : "立即刷新"}</span>
                </button>
              </div>
            </div>

            {/* 筛选栏：来源（已整合健康圆点）/ 分类 / 仅看要闻 / 与我相关 / 搜索 */}
            <div className="flex flex-col gap-3 border-t border-[var(--color-line-soft)] pt-3 lg:flex-row lg:items-center lg:justify-between">
              <div className="flex flex-wrap items-center gap-2">
                <div className="flex flex-wrap items-center gap-1 rounded-2xl border border-[var(--color-line-soft)] bg-[var(--color-surface2)] p-1 sm:rounded-full">
                  {SOURCE_OPTIONS.map((opt) => {
                    const active = source === opt.key;
                    const st = opt.key === "all" ? undefined : sourceStatusMap[opt.key];
                    const stTip = st
                      ? st.error || (st.updated_at ? `最近成功 ${st.updated_at}` : "等待加载")
                      : undefined;
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        title={stTip}
                        onClick={() => setSource(opt.key)}
                        className={`relative rounded-full px-3 py-1 text-xs font-medium transition-colors active:scale-[0.98] ${
                          active
                            ? "text-[var(--color-bg)]"
                            : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                        }`}
                      >
                        {active && (
                          <motion.span
                            layoutId="news-source-pill"
                            transition={{ type: "spring", stiffness: 520, damping: 38 }}
                            className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                          />
                        )}
                        <span className="relative z-10 inline-flex items-center gap-1.5">
                          {st && (
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                active && st.status === "ok"
                                  ? "bg-[#4ed39a]"
                                  : statusDotClass(st.status)
                              }`}
                            />
                          )}
                          <span>{opt.label}</span>
                        </span>
                      </button>
                    );
                  })}
                </div>

                <div className="flex flex-wrap items-center gap-1 rounded-2xl border border-[var(--color-line-soft)] bg-[var(--color-surface2)] p-1 sm:rounded-full">
                  {CATEGORY_OPTIONS.map((opt) => {
                    const active = category === opt.key;
                    return (
                      <button
                        key={opt.key}
                        type="button"
                        onClick={() => setCategory(opt.key)}
                        className={`relative rounded-full px-3 py-1 text-xs font-medium transition-colors active:scale-[0.98] ${
                          active
                            ? "text-[var(--color-bg)]"
                            : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                        }`}
                      >
                        {active && (
                          <motion.span
                            layoutId="news-category-pill"
                            transition={{ type: "spring", stiffness: 520, damping: 38 }}
                            className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
                          />
                        )}
                        <span className="relative z-10">{opt.label}</span>
                      </button>
                    );
                  })}
                </div>

                <button
                  type="button"
                  onClick={() => setImportantOnly((v) => !v)}
                  style={
                    importantOnly
                      ? { background: "color-mix(in srgb, var(--color-up) 14%, transparent)" }
                      : undefined
                  }
                  className={`inline-flex min-h-8 items-center gap-1.5 rounded-full border px-3.5 text-xs font-medium transition-colors ${
                    importantOnly
                      ? "border-[var(--color-up)]/45 text-[var(--color-up)]"
                      : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                  }`}
                >
                  <FunnelSimple size={14} />
                  <span>仅看要闻</span>
                </button>

                <button
                  type="button"
                  onClick={handleToggleMineOnly}
                  className={`inline-flex min-h-8 items-center gap-1.5 rounded-full border px-3.5 text-xs font-medium transition-colors active:scale-[0.98] ${
                    mineOnly
                      ? "border-[var(--color-ink)] bg-[var(--color-ink)] text-[var(--color-bg)]"
                      : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)]/45 hover:text-[var(--color-ink)]"
                  }`}
                >
                  <BookmarkSimple size={14} weight={mineOnly ? "fill" : "regular"} />
                  <span>与我相关</span>
                  {loggedIn && mineSummary && mineSummary.matched_count > 0 && (
                    <span
                      className={`tnum rounded-full px-1.5 py-0.5 text-[10px] font-semibold leading-none ${
                        mineOnly
                          ? "bg-[var(--color-bg)]/20 text-[var(--color-bg)]"
                          : "bg-[var(--color-surface)] text-[var(--color-ink)]"
                      }`}
                    >
                      {mineSummary.matched_count}
                    </span>
                  )}
                </button>
              </div>

              <div className="relative w-full lg:w-64">
                <MagnifyingGlass
                  size={15}
                  className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
                />
                <input
                  type="text"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="搜标题、正文、题材或股票"
                  aria-label="搜索快讯"
                  className="h-9 w-full rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] pl-9 pr-8 text-xs text-[var(--color-ink)] placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-ink)] focus:bg-[var(--color-surface)] focus:outline-none"
                />
                {searchInput && (
                  <button
                    type="button"
                    aria-label="清空搜索"
                    onClick={() => setSearchInput("")}
                    className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-1 text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
                  >
                    <X size={13} />
                  </button>
                )}
              </div>
            </div>

            {authPrompt && !loggedIn && (
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3.5 py-2 text-xs text-[var(--color-ink-soft)]">
                <span>登录后可自动匹配你的持仓与自选股快讯。</span>
                <Link to="/portfolio" className="font-semibold text-[var(--color-ink)] underline underline-offset-4">
                  前往登录
                </Link>
              </div>
            )}
          </div>
        </Card>

        {/* 后台刷新警告或单源降级提示 */}
        {(refreshWarning || degradedSources.length > 0) && !loading && (
          <div className="flex flex-wrap items-center gap-2 rounded-lg border border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] px-4 py-2 text-xs text-[var(--color-gold)]">
            <WarningCircle size={15} className="shrink-0" />
            <span>
              {refreshWarning ||
                `部分数据源暂有波动（${degradedSources.map((s) => `${s.label}:${s.status === "stale" ? "已用缓存兜底" : "暂不可用"}`).join("；")}），其余渠道正常展示。`}
            </span>
          </div>
        )}

        {/* 滚动浏览期间到达的新快讯提示条 */}
        {pendingCount > 0 && (
          <div className="sticky top-[var(--sticky-top-offset,7.5rem)] z-30 flex justify-center">
            <button
              type="button"
              onClick={applyPendingAndScrollTop}
              className="inline-flex items-center gap-2 rounded-full bg-[var(--color-ink)] px-4 py-2 text-xs font-semibold text-[var(--color-bg)] shadow-[var(--shadow-popover)] transition-transform hover:scale-[1.01] active:scale-[0.98]"
            >
              <span>有 {pendingCount} 条新快讯，点击查看</span>
            </button>
          </div>
        )}

        {/* 主体快讯时间轴（切换数据源时保留高度与已有内容并渐隐过渡，避免右侧栏跳动） */}
        <div className="min-h-[520px]">
          {loading && items.length === 0 ? (
            <Card>
              <Loading label="正在拉取最新财经快讯" />
            </Card>
          ) : initialError && items.length === 0 ? (
            <ErrorBox message={initialError} />
          ) : items.length === 0 ? (
            <Card>
              <EmptyState
                label={
                  mineOnly
                    ? "近期快讯暂未命中你的持仓或自选股，可关闭「与我相关」查看全市场动态"
                    : "当前筛选条件下暂无匹配快讯，可尝试切换分类或清空搜索词"
                }
              />
            </Card>
          ) : (
            <Card className={loading ? "opacity-60 transition-opacity duration-150" : "transition-opacity duration-150"}>
            <div>
              {groupedByDay.map((group) => (
                <div key={group.day}>
                  <div className="border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)] px-4 py-2 text-xs font-semibold text-[var(--color-ink-soft)] sm:px-5">
                    {formatDayHeading(group.day)}
                  </div>

                  <ul className="divide-y divide-[var(--color-line-soft)]">
                    {group.rows.map((item) => {
                      const isHigh = item.importance === "high";
                      const matchedMine = item.matched_mine || [];
                      const isMine = matchedMine.length > 0;
                      const timePart = item.published_at ? item.published_at.slice(11, 19) : "--:--:--";
                      const hasSeparateTitle = Boolean(item.title && item.title !== item.summary);
                      const isLong = item.summary.length > SUMMARY_COLLAPSE_LEN;
                      const expanded = Boolean(expandedIds[item.id]);
                      const displaySummary =
                        isLong && !expanded
                          ? `${item.summary.slice(0, SUMMARY_COLLAPSE_LEN)}…`
                          : item.summary;

                      const rowStyle = isHigh
                        ? { background: "color-mix(in srgb, var(--color-up) 6%, transparent)" }
                        : isMine
                          ? { background: "color-mix(in srgb, var(--color-gold) 6%, transparent)" }
                          : undefined;

                      return (
                        <li
                          key={item.id}
                          style={rowStyle}
                          className="px-4 py-3.5 transition-colors hover:bg-[var(--color-surface2)]/60 sm:px-5"
                        >
                          <div className="flex flex-col gap-2 sm:flex-row sm:gap-4">
                            {/* 左侧时间与状态圆点 */}
                            <div className="flex shrink-0 items-center gap-2 sm:w-24 sm:items-start sm:pt-0.5">
                              <span
                                className={`h-2 w-2 shrink-0 rounded-full sm:mt-1.5 ${
                                  isHigh
                                    ? "bg-[var(--color-up)]"
                                    : isMine
                                      ? "bg-[var(--color-gold)]"
                                      : "bg-[var(--color-line)]"
                                }`}
                              />
                              <span
                                className={`tnum text-xs font-medium ${
                                  isHigh ? "text-[var(--color-up)]" : "text-[var(--color-ink-faint)]"
                                }`}
                              >
                                {timePart}
                              </span>
                              {isHigh && (
                                <span className="rounded bg-[var(--color-up-soft)] px-1.5 py-0.5 text-[10px] font-semibold text-[var(--color-up)] sm:hidden">
                                  要闻
                                </span>
                              )}
                            </div>

                            {/* 右侧正文与关联标签 */}
                            <div className="min-w-0 flex-1 space-y-2">
                              {hasSeparateTitle && (
                                <div className="flex items-start justify-between gap-2">
                                  <h2
                                    className={`text-[15px] font-semibold leading-6 ${
                                      isHigh ? "text-[var(--color-up)]" : "text-[var(--color-ink)]"
                                    }`}
                                  >
                                    {item.title}
                                  </h2>
                                  {item.url && (
                                    <a
                                      href={item.url}
                                      target="_blank"
                                      rel="noreferrer"
                                      title="查看原文"
                                      aria-label="查看原文"
                                      className="mt-1 shrink-0 text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
                                    >
                                      <ArrowSquareOut size={15} />
                                    </a>
                                  )}
                                </div>
                              )}

                              <div className="flex items-start justify-between gap-2">
                                <p
                                  className={`text-sm leading-6 ${
                                    !hasSeparateTitle && isHigh
                                      ? "font-medium text-[var(--color-up)]"
                                      : "text-[var(--color-ink-soft)]"
                                  }`}
                                >
                                  {displaySummary}
                                  {isLong && (
                                    <button
                                      type="button"
                                      onClick={() => toggleExpand(item.id)}
                                      className="ml-2 text-xs font-medium text-[var(--color-ink)] underline-offset-4 hover:underline"
                                    >
                                      {expanded ? "收起" : "展开全文"}
                                    </button>
                                  )}
                                </p>
                                {!hasSeparateTitle && item.url && (
                                  <a
                                    href={item.url}
                                    target="_blank"
                                    rel="noreferrer"
                                    title="查看原文"
                                    aria-label="查看原文"
                                    className="mt-1 shrink-0 text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
                                  >
                                    <ArrowSquareOut size={15} />
                                  </a>
                                )}
                              </div>

                              {/* 底部元信息：来源 + 同步媒体 + 与我相关命中 + 题材 + 关联个股抽屉入口 */}
                              <div className="flex flex-wrap items-center gap-1.5 pt-0.5">
                                <Pill tone={sourceTone(item.source)}>{item.source_label}</Pill>
                                {isHigh && (
                                  <span className="hidden sm:inline-flex">
                                    <Pill tone="up">要闻</Pill>
                                  </span>
                                )}
                                <Pill>{CATEGORY_LABELS[item.category]}</Pill>
                                {matchedMine.map((m) => (
                                  <StockLink
                                    key={`mine-${m.code}`}
                                    code={m.code}
                                    name={m.name}
                                    className="inline-flex items-center gap-1 rounded-full border border-[var(--color-gold)]/45 bg-[var(--color-gold-soft)] px-2.5 py-0.5 text-xs font-medium text-[var(--color-gold)] transition-opacity hover:opacity-90"
                                  >
                                    <span>{m.relations.join("/")}</span>
                                    <span>·</span>
                                    <span>{m.name || m.code}</span>
                                  </StockLink>
                                ))}
                                {item.also_sources.length > 0 && (
                                  <span className="text-[11px] text-[var(--color-ink-faint)]">
                                    +{item.also_sources.join("、")}同步
                                  </span>
                                )}
                                {item.tags.map((tag) => (
                                  <span
                                    key={tag}
                                    className="rounded-full border border-[var(--color-line-soft)] bg-[var(--color-surface2)] px-2 py-0.5 text-[11px] text-[var(--color-ink-faint)]"
                                  >
                                    #{tag}
                                  </span>
                                ))}
                                {item.stocks.map((stock) => (
                                  <StockLink
                                    key={stock.code}
                                    code={stock.code}
                                    name={stock.name}
                                    className="inline-flex items-center gap-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 py-0.5 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
                                  >
                                    <span>{stock.name || stock.code}</span>
                                    <span className="tnum text-[10px] text-[var(--color-ink-faint)]">{stock.code}</span>
                                  </StockLink>
                                ))}
                              </div>
                            </div>
                          </div>
                        </li>
                      );
                    })}
                  </ul>
                </div>
              ))}
            </div>

            {hasMore && (
              <div className="flex justify-center border-t border-[var(--color-line-soft)] px-4 py-4">
                <button
                  type="button"
                  disabled={loadingMore}
                  onClick={handleLoadMore}
                  className="inline-flex min-h-9 items-center gap-2 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-5 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {loadingMore ? "加载中..." : "加载更早快讯"}
                </button>
              </div>
            )}
            </Card>
          )}
        </div>
      </div>

      {/* 右侧辅助栏：吸顶固定，不随数据源切换与滚动移动 */}
      <aside className="min-w-0 space-y-4 xl:sticky xl:top-[var(--sticky-top-offset,7.5rem)] xl:max-h-[calc(100dvh-var(--sticky-top-offset,7.5rem)-1.5rem)] xl:overflow-y-auto">
        <Card>
          <CardHead
            title="与我持仓 / 自选命中"
            desc={
              loggedIn
                ? mineSummary
                  ? `已跟踪 ${mineSummary.tracked_count} 只标的，近期命中 ${mineSummary.matched_count} 条快讯`
                  : "正在匹配你的持仓与自选股"
                : "登录后自动匹配你的持仓与自选股消息"
            }
            right={
              loggedIn && mineSummary && mineSummary.matched_count > 0 ? (
                <button
                  type="button"
                  onClick={() => setMineOnly((v) => !v)}
                  className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 py-1 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
                >
                  {mineOnly ? "看全市场" : "只看命中"}
                </button>
              ) : undefined
            }
          />
          <div className="border-t border-[var(--color-line-soft)] px-4 py-3.5 sm:px-5">
            {!loggedIn ? (
              <div className="space-y-2.5 text-xs leading-5 text-[var(--color-ink-soft)]">
                <p>连接账户后，系统会自动识别与你持仓及自选分组相关的快讯并置顶提醒。</p>
                <Link
                  to="/portfolio"
                  className="inline-flex items-center rounded-full bg-[var(--color-ink)] px-4 py-1.5 text-xs font-medium text-[var(--color-bg)] transition-opacity hover:opacity-85"
                >
                  前往登录解锁
                </Link>
              </div>
            ) : !mineSummary || mineSummary.matched_items.length === 0 ? (
              <p className="text-xs leading-5 text-[var(--color-ink-faint)]">
                {mineSummary?.tracked_count === 0
                  ? "你的持仓与自选池暂无股票，添加后这里会自动汇总相关新闻。"
                  : "当前最新快讯中暂未命中你的持仓或自选标的。"}
              </p>
            ) : (
              <ul className="space-y-2.5">
                {mineSummary.matched_items.map((it) => {
                  const hits = it.matched_mine || [];
                  return (
                    <li
                      key={`aside-${it.id}`}
                      className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 p-2.5"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-1.5">
                        <div className="flex flex-wrap items-center gap-1">
                          {hits.slice(0, 2).map((m) => (
                            <StockLink
                              key={`aside-${it.id}-${m.code}`}
                              code={m.code}
                              name={m.name}
                              className="inline-flex items-center gap-1 rounded border border-[var(--color-gold)]/40 bg-[var(--color-gold-soft)] px-1.5 py-0.5 text-[11px] font-medium text-[var(--color-gold)]"
                            >
                              <span>{m.relations[0]}</span>
                              <span>·</span>
                              <span>{m.name || m.code}</span>
                            </StockLink>
                          ))}
                        </div>
                        <span className="tnum text-[11px] text-[var(--color-ink-faint)]">
                          {it.published_at.slice(11, 16)}
                        </span>
                      </div>
                      <p className="mt-1.5 line-clamp-2 text-xs leading-5 text-[var(--color-ink)]">
                        {it.title || it.summary}
                      </p>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        </Card>

        <NewsAiDigestCard
          loggedIn={loggedIn}
          mineMatchedCount={mineSummary?.matched_count ?? 0}
        />
      </aside>
    </div>
  );
}
