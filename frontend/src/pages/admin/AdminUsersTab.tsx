import { useCallback, useEffect, useState } from "react";
import {
  ArrowClockwise,
  CaretDown,
  CaretUp,
  Eye,
  MagnifyingGlass,
  X,
} from "@phosphor-icons/react";
import {
  adminApi,
  type AdminAiLogItem,
  type AdminOverview,
  type AdminUserDetail,
  type AdminUserRow,
} from "../../api/admin";
import { ApiError } from "../../api/client";
import StockLink from "../../components/StockLink";
import {
  Card,
  CardHead,
  EmptyState,
  ErrorBox,
  Loading,
  Pill,
  Stat,
  Tabs,
} from "../../components/ui";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../../lib/format";

function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds || 0));
  if (s === 0) return "0 分钟";
  if (s < 60) return `${s} 秒`;
  const mins = Math.floor(s / 60);
  if (mins < 60) return `${mins} 分钟`;
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? `${hours} 小时 ${remMins} 分` : `${hours} 小时`;
}

function AiLogList({ logs }: { logs: AdminAiLogItem[] }) {
  const [expandedMap, setExpandedMap] = useState<Record<number, boolean>>({});

  if (logs.length === 0) {
    return <EmptyState label="暂无 AI 调用记录" />;
  }

  return (
    <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
      {logs.map((log) => {
        const opened = Boolean(expandedMap[log.id]);
        return (
          <li key={log.id} className="px-4 py-3 sm:px-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-1.5">
                <Pill tone={log.ok ? "accent" : "up"}>{log.scene_label}</Pill>
                <span className="text-xs font-medium text-[var(--color-ink)]">
                  {log.username}
                </span>
                <span className="rounded bg-[var(--color-surface2)] px-1.5 py-0.5 font-mono text-[11px] text-[var(--color-ink-faint)]">
                  {log.model}
                </span>
              </div>
              <div className="tnum flex flex-wrap items-center gap-2 text-[11px] text-[var(--color-ink-faint)]">
                <span>{log.total_tokens} tok</span>
                <span>· {log.latency_ms} ms</span>
                <span>· {log.created_at}</span>
              </div>
            </div>

            {log.request_summary && (
              <p className="mt-1.5 text-xs font-medium text-[var(--color-ink-soft)]">
                {log.request_summary}
              </p>
            )}

            {log.error && (
              <p className="mt-1 text-xs text-[var(--color-up)]">错误：{log.error}</p>
            )}

            <div className="mt-2">
              <button
                type="button"
                onClick={() => setExpandedMap((prev) => ({ ...prev, [log.id]: !opened }))}
                className="inline-flex items-center gap-1 text-xs font-medium text-[var(--color-accent-strong)] hover:underline"
              >
                {opened ? <CaretUp size={13} /> : <CaretDown size={13} />}
                <span>{opened ? "收起请求与返回内容" : "查看请求与返回内容"}</span>
              </button>
            </div>

            {opened && (
              <div className="mt-2 space-y-2 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)] p-3 text-xs">
                <div>
                  <p className="mb-1 font-semibold text-[var(--color-ink-soft)]">请求内容：</p>
                  <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-5 text-[var(--color-ink)]">
                    {log.request_content || "（空）"}
                  </pre>
                </div>
                {log.response_preview && (
                  <div className="border-t border-[var(--color-line-soft)] pt-2">
                    <p className="mb-1 font-semibold text-[var(--color-ink-soft)]">模型回复预览：</p>
                    <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words font-mono text-[11px] leading-5 text-[var(--color-ink-soft)]">
                      {log.response_preview}
                    </pre>
                  </div>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}

export default function AdminUsersTab({ refreshSignal = 0 }: { refreshSignal?: number }) {
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [users, setUsers] = useState<AdminUserRow[]>([]);
  const [globalLogs, setGlobalLogs] = useState<AdminAiLogItem[]>([]);
  const [searchInput, setSearchInput] = useState("");
  const [sortBy, setSortBy] = useState("last_active");
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState<string | null>(null);

  const [selectedUserId, setSelectedUserId] = useState<number | null>(null);
  const [detail, setDetail] = useState<AdminUserDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailErr, setDetailErr] = useState<string | null>(null);
  const [detailTab, setDetailTab] = useState("portfolio");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setErr(null);
    try {
      const [ov, uResp, logsResp] = await Promise.all([
        adminApi.overview(),
        adminApi.users(searchInput, sortBy),
        adminApi.getLlmLogs({ limit: 30 }),
      ]);
      setOverview(ov);
      setUsers(uResp.users);
      setGlobalLogs(logsResp.items);
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载管理概览失败");
    } finally {
      setLoading(false);
    }
  }, [searchInput, sortBy]);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      loadAll();
    }, 200);
    return () => window.clearTimeout(timer);
  }, [loadAll, refreshSignal]);

  const openUserDetail = useCallback(async (uid: number) => {
    setSelectedUserId(uid);
    setDetailTab("portfolio");
    setDetail(null);
    setDetailErr(null);
    setDetailLoading(true);
    try {
      const res = await adminApi.userDetail(uid);
      setDetail(res);
    } catch (e) {
      setDetailErr(e instanceof ApiError ? e.message : "加载用户详情失败");
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedUserId == null) return;
    function onKeyDown(ev: KeyboardEvent) {
      if (ev.key === "Escape") setSelectedUserId(null);
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [selectedUserId]);

  if (err && !overview) return <ErrorBox message={err} />;

  return (
    <div className="space-y-4">
      {/* 顶部总览指标 */}
      {overview && (
        <Card>
          <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] sm:grid-cols-4">
            <Stat
              label="注册用户"
              value={overview.total_users}
              sub={`当前在线 ${overview.online_users} · 今日活跃 ${overview.active_today_users}`}
            />
            <Stat
              label="今日全站使用时长"
              value={formatDuration(overview.today_active_seconds)}
              sub={`历史累计 ${formatDuration(overview.total_active_seconds)}`}
            />
            <Stat
              label="今日 AI 调用"
              value={overview.ai_calls_today}
              sub={`历史累计 ${overview.ai_calls_total} 次`}
            />
            <Stat
              label="今日 Token 消耗"
              value={overview.ai_tokens_today.toLocaleString()}
              sub={`${overview.llm_provider} · ${overview.llm_model}`}
            />
          </div>
        </Card>
      )}

      {/* 用户注册、时长、持仓与 AI 用量列表 */}
      <Card>
        <CardHead
          title="注册用户与活跃概况"
          desc="点击「查看详情」可透视该账号的实时持仓、交易流水、自选分组、活跃时长趋势及每次 AI 请求内容"
          right={
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative">
                <MagnifyingGlass
                  size={14}
                  className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
                />
                <input
                  type="text"
                  value={searchInput}
                  onChange={(e) => setSearchInput(e.target.value)}
                  placeholder="搜昵称 / 手机 / 邮箱"
                  className="h-9 w-40 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] pl-8 pr-3 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
                />
              </div>
              <select
                value={sortBy}
                onChange={(e) => setSortBy(e.target.value)}
                className="h-9 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-2.5 text-xs text-[var(--color-ink)] focus:border-[var(--color-accent)] focus:outline-none"
              >
                <option value="last_active">按最近活跃排序</option>
                <option value="total_seconds">按累计时长排序</option>
                <option value="ai_calls">按 AI 调用排序</option>
                <option value="holdings">按持仓数量排序</option>
                <option value="created_at">按注册时间排序</option>
              </select>
              <button
                type="button"
                onClick={loadAll}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] px-3 text-xs text-[var(--color-ink)] hover:border-[var(--color-accent)]/50"
              >
                <ArrowClockwise size={14} className={loading ? "animate-spin" : ""} />
                <span>刷新</span>
              </button>
            </div>
          }
        />

        {loading && users.length === 0 ? (
          <Loading label="正在加载用户数据" />
        ) : users.length === 0 ? (
          <EmptyState label="暂无匹配用户" />
        ) : (
          <div className="overflow-x-auto border-t border-[var(--color-line-soft)]">
            <table className="w-full min-w-[820px] border-collapse text-left text-xs">
              <thead>
                <tr className="border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)] text-[var(--color-ink-faint)]">
                  <th className="px-4 py-2.5 font-medium">用户</th>
                  <th className="px-3 py-2.5 font-medium">注册时间</th>
                  <th className="px-3 py-2.5 font-medium">最近活跃</th>
                  <th className="px-3 py-2.5 font-medium">使用时长（今日 / 累计）</th>
                  <th className="px-3 py-2.5 font-medium">持仓与自选</th>
                  <th className="px-3 py-2.5 font-medium">AI 调用 / Token</th>
                  <th className="px-4 py-2.5 text-right font-medium">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-line-soft)]">
                {users.map((u) => (
                  <tr key={u.id} className="hover:bg-[var(--color-surface2)]/50">
                    <td className="px-4 py-3">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span
                          className={`h-2 w-2 shrink-0 rounded-full ${
                            u.online ? "bg-[var(--color-down)]" : "bg-[var(--color-line)]"
                          }`}
                          title={u.online ? "3分钟内活跃" : "离线"}
                        />
                        <span className="font-semibold text-[var(--color-ink)]">
                          {u.display_name && u.display_name !== u.username
                            ? `${u.display_name} (${u.username})`
                            : u.username}
                        </span>
                        {u.is_admin && <Pill tone="accent">管理员</Pill>}
                        {u.online && <Pill tone="down">在线</Pill>}
                        {u.has_phone && (
                          <span
                            title={u.phone_masked || "已绑定手机"}
                            className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-1.5 py-0.5 text-[10px] text-[var(--color-ink-soft)]"
                          >
                            手机
                          </span>
                        )}
                        {u.has_email && (
                          <span
                            title={u.email_masked || "已绑定邮箱"}
                            className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-1.5 py-0.5 text-[10px] text-[var(--color-ink-soft)]"
                          >
                            邮箱
                          </span>
                        )}
                        {u.has_linuxdo && (
                          <span
                            title={u.linuxdo_username ? `@${u.linuxdo_username}` : "已绑定 Linux.do"}
                            className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-1.5 py-0.5 text-[10px] text-[var(--color-ink-soft)]"
                          >
                            Linux.do
                          </span>
                        )}
                      </div>
                      {(u.phone_masked || u.email_masked || u.linuxdo_username) && (
                        <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-[var(--color-ink-faint)]">
                          {u.phone_masked && <span>{u.phone_masked}</span>}
                          {u.email_masked && <span>{u.email_masked}</span>}
                          {u.linuxdo_username && <span>@{u.linuxdo_username}</span>}
                        </div>
                      )}
                    </td>
                    <td className="tnum px-3 py-3 text-[var(--color-ink-faint)]">
                      {u.created_at.slice(0, 16) || "—"}
                    </td>
                    <td className="px-3 py-3">
                      <div className="tnum text-[var(--color-ink-soft)]">
                        {u.last_active_at ? u.last_active_at.slice(5, 16) : "尚无心跳"}
                      </div>
                      {u.last_path && (
                        <div className="text-[11px] text-[var(--color-ink-faint)]">
                          停留：{u.last_path}
                        </div>
                      )}
                    </td>
                    <td className="tnum px-3 py-3">
                      <div className="font-medium text-[var(--color-ink)]">
                        今日 {formatDuration(u.today_seconds)}
                      </div>
                      <div className="text-[11px] text-[var(--color-ink-faint)]">
                        累计 {formatDuration(u.total_seconds)}（{u.active_days} 天）
                      </div>
                    </td>
                    <td className="tnum px-3 py-3">
                      <div className="text-[var(--color-ink)]">
                        股 {u.holdings_count} · 基 {u.fund_count}
                      </div>
                      <div className="text-[11px] text-[var(--color-ink-faint)]">
                        流水 {u.trade_count} · 自选 {u.watchlist_count}
                      </div>
                    </td>
                    <td className="tnum px-3 py-3">
                      <div className="text-[var(--color-ink)]">
                        {u.ai_calls_total} 次（今日 {u.ai_calls_today}）
                      </div>
                      <div className="text-[11px] text-[var(--color-ink-faint)]">
                        {u.ai_tokens_total.toLocaleString()} tokens
                      </div>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => openUserDetail(u.id)}
                        className="inline-flex items-center gap-1 rounded-lg border border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] px-2.5 py-1.5 text-xs font-medium text-[var(--color-accent-strong)] hover:border-[var(--color-accent)]"
                      >
                        <Eye size={13} />
                        <span>查看详情</span>
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* 全站最近 AI 请求日志 */}
      <Card>
        <CardHead
          title="全站最近 AI 请求记录"
          desc="含已登录用户与未登录访客的最近 30 次 AI 调用，点击可展开完整请求内容与回复预览"
        />
        <AiLogList logs={globalLogs} />
      </Card>

      {/* 用户详情侧滑抽屉 */}
      {selectedUserId != null && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div
            className="absolute inset-0 bg-black/50"
            aria-hidden="true"
            onClick={() => setSelectedUserId(null)}
          />
          <div
            role="dialog"
            aria-modal="true"
            aria-label="用户详情透视"
            className="relative z-10 flex h-full w-full max-w-3xl flex-col border-l border-[var(--color-line)] bg-[var(--color-bg)] shadow-[var(--shadow-popover)]"
          >
            <div className="flex items-center justify-between gap-3 border-b border-[var(--color-line)] bg-[var(--color-surface)] px-5 py-4">
              <div className="min-w-0">
                <h2 className="text-base font-semibold text-[var(--color-ink)]">
                  {detail?.user.username ? `账号透视 · ${detail.user.username}` : "账号详情"}
                </h2>
                {detail && (
                  <p className="tnum mt-0.5 text-xs text-[var(--color-ink-faint)]">
                    注册于 {detail.user.created_at} · 累计使用 {formatDuration(detail.user.total_seconds)} · AI 调用 {detail.ai_logs_total} 次
                  </p>
                )}
              </div>
              <button
                type="button"
                aria-label="关闭用户详情"
                onClick={() => setSelectedUserId(null)}
                className="grid h-9 w-9 place-items-center rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
              >
                <X size={18} />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-4 sm:p-5">
              {detailLoading ? (
                <Loading label="正在读取用户持仓与调用记录" />
              ) : detailErr ? (
                <ErrorBox message={detailErr} />
              ) : detail ? (
                <div className="space-y-4">
                  <Tabs
                    label="用户详情页签"
                    active={detailTab}
                    onChange={setDetailTab}
                    wrap
                    tabs={[
                      {
                        id: "portfolio",
                        label: `持仓与自选 (${detail.stock_holdings.rows.length + detail.fund_holdings.length})`,
                      },
                      {
                        id: "ai",
                        label: `AI 调用记录 (${detail.ai_logs_total})`,
                      },
                      {
                        id: "activity",
                        label: `使用时长趋势 (${detail.daily_activity.length}天)`,
                      },
                    ]}
                  />

                  {detailTab === "portfolio" && (
                    <div className="space-y-4">
                      {/* 股票持仓 */}
                      <Card>
                        <CardHead
                          title="股票持仓（只读）"
                          desc={`总市值 ${fmtNum(detail.stock_holdings.summary.market_value)} · 浮盈 ${fmtSignedNum(detail.stock_holdings.summary.pnl)} (${fmtPct(detail.stock_holdings.summary.pnl_pct)}) · 今日参考 ${fmtSignedNum(detail.stock_holdings.summary.today_pnl)}`}
                        />
                        {detail.stock_holdings.rows.length === 0 ? (
                          <EmptyState label="该用户暂无股票持仓" />
                        ) : (
                          <div className="overflow-x-auto border-t border-[var(--color-line-soft)]">
                            <table className="w-full min-w-[600px] border-collapse text-left text-xs">
                              <thead>
                                <tr className="border-b border-[var(--color-line-soft)] bg-[var(--color-surface2)] text-[var(--color-ink-faint)]">
                                  <th className="px-4 py-2 font-medium">标的</th>
                                  <th className="px-3 py-2 text-right font-medium">股数</th>
                                  <th className="px-3 py-2 text-right font-medium">成本 / 现价</th>
                                  <th className="px-3 py-2 text-right font-medium">市值</th>
                                  <th className="px-3 py-2 text-right font-medium">浮动盈亏</th>
                                  <th className="px-4 py-2 text-right font-medium">今日盈亏</th>
                                </tr>
                              </thead>
                              <tbody className="divide-y divide-[var(--color-line-soft)]">
                                {detail.stock_holdings.rows.map((h) => (
                                  <tr key={h.id}>
                                    <td className="px-4 py-2.5">
                                      <StockLink
                                        code={h.code}
                                        name={h.name}
                                        className="font-medium text-[var(--color-accent-strong)] hover:underline"
                                      >
                                        {h.name}
                                      </StockLink>
                                      <div className="tnum text-[11px] text-[var(--color-ink-faint)]">
                                        {h.code}
                                      </div>
                                    </td>
                                    <td className="tnum px-3 py-2.5 text-right text-[var(--color-ink)]">
                                      {h.shares}
                                    </td>
                                    <td className="tnum px-3 py-2.5 text-right">
                                      <div className="text-[var(--color-ink)]">{h.cost.toFixed(2)}</div>
                                      <div className={dirColor(h.change_pct)}>
                                        {h.price ? `${h.price.toFixed(2)} (${fmtPct(h.change_pct)})` : "—"}
                                      </div>
                                    </td>
                                    <td className="tnum px-3 py-2.5 text-right text-[var(--color-ink)]">
                                      {fmtNum(h.market_value)}
                                    </td>
                                    <td className={`tnum px-3 py-2.5 text-right ${dirColor(h.pnl)}`}>
                                      <div>{fmtSignedNum(h.pnl)}</div>
                                      <div className="text-[11px]">{fmtPct(h.pnl_pct)}</div>
                                    </td>
                                    <td className={`tnum px-4 py-2.5 text-right ${dirColor(h.today_pnl)}`}>
                                      {fmtSignedNum(h.today_pnl)}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          </div>
                        )}
                      </Card>

                      {/* 基金持仓 */}
                      <Card>
                        <CardHead title="基金持仓（只读）" />
                        {detail.fund_holdings.length === 0 ? (
                          <EmptyState label="该用户暂无基金持仓" />
                        ) : (
                          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
                            {detail.fund_holdings.map((f) => (
                              <li key={f.id} className="flex flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-xs">
                                <div>
                                  <span className="font-medium text-[var(--color-ink)]">{f.name}</span>
                                  <span className="tnum ml-1.5 text-[var(--color-ink-faint)]">{f.code}</span>
                                </div>
                                <div className="tnum flex items-center gap-3">
                                  <span className="text-[var(--color-ink-soft)]">金额 {fmtNum(f.amount)}</span>
                                  {f.gszzl != null && (
                                    <span className={dirColor(f.gszzl)}>估值 {fmtPct(f.gszzl)}</span>
                                  )}
                                  {f.today_pnl != null && (
                                    <span className={dirColor(f.today_pnl)}>
                                      今日 {fmtSignedNum(f.today_pnl)}
                                    </span>
                                  )}
                                </div>
                              </li>
                            ))}
                          </ul>
                        )}
                      </Card>

                      {/* 自选分组与近期流水 */}
                      <div className="grid gap-4 md:grid-cols-2">
                        <Card>
                          <CardHead title="自选分组与明日关注" />
                          {detail.groups.length === 0 ? (
                            <EmptyState label="暂无自选分组" />
                          ) : (
                            <div className="space-y-3 border-t border-[var(--color-line-soft)] p-4">
                              {detail.groups.map((g) => (
                                <div key={g.id} className="space-y-1.5">
                                  <div className="flex items-center gap-2 text-xs font-semibold text-[var(--color-ink)]">
                                    <span>{g.name}</span>
                                    {g.is_reserved && <Pill tone="gold">系统分组</Pill>}
                                  </div>
                                  {g.stocks.length === 0 ? (
                                    <p className="text-xs text-[var(--color-ink-faint)]">（空）</p>
                                  ) : (
                                    <div className="flex flex-wrap gap-1.5">
                                      {g.stocks.map((s) => (
                                        <StockLink
                                          key={`${g.id}-${s.code}`}
                                          code={s.code}
                                          name={s.name}
                                          className="rounded border border-[var(--color-line)] bg-[var(--color-surface2)] px-2 py-0.5 text-xs text-[var(--color-accent-strong)] hover:border-[var(--color-accent)]"
                                        >
                                          {s.name || s.code} ({s.code})
                                        </StockLink>
                                      ))}
                                    </div>
                                  )}
                                </div>
                              ))}
                            </div>
                          )}
                        </Card>

                        <Card>
                          <CardHead title="近期交易流水" />
                          {detail.trades.length === 0 ? (
                            <EmptyState label="暂无交易流水" />
                          ) : (
                            <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
                              {detail.trades.slice(0, 15).map((t) => (
                                <li key={t.id} className="flex items-center justify-between gap-2 px-4 py-2 text-xs">
                                  <div>
                                    <Pill tone={t.side === "buy" ? "up" : "down"}>
                                      {t.side === "buy" ? "买入" : "卖出"}
                                    </Pill>
                                    <span className="ml-2 font-medium text-[var(--color-ink)]">
                                      {t.name || t.code}
                                    </span>
                                    <span className="tnum ml-1 text-[var(--color-ink-faint)]">
                                      {t.trade_date}
                                    </span>
                                  </div>
                                  <span className="tnum text-[var(--color-ink-soft)]">
                                    {t.price} × {t.shares}
                                  </span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </Card>
                      </div>
                    </div>
                  )}

                  {detailTab === "ai" && (
                    <Card>
                      <CardHead
                        title="该用户的 AI 请求记录"
                        desc="可展开查看每次调用发送给模型的完整请求内容、Token 消耗与响应预览"
                      />
                      <AiLogList logs={detail.ai_logs} />
                    </Card>
                  )}

                  {detailTab === "activity" && (
                    <Card>
                      <CardHead
                        title="近 14 日活跃使用时长"
                        desc="仅统计登录后页面前台可见且有真实操作时的有效停留分钟数"
                      />
                      {detail.daily_activity.length === 0 ? (
                        <EmptyState label="暂无活跃时长记录" />
                      ) : (
                        <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
                          {detail.daily_activity.map((d) => {
                            const maxSec = Math.max(
                              ...detail.daily_activity.map((x) => x.seconds),
                              60
                            );
                            const pct = Math.min(100, Math.round((d.seconds / maxSec) * 100));
                            return (
                              <li key={d.date} className="space-y-1.5 px-4 py-3 text-xs">
                                <div className="tnum flex items-center justify-between gap-2">
                                  <span className="font-medium text-[var(--color-ink)]">{d.date}</span>
                                  <span className="text-[var(--color-ink-soft)]">
                                    {formatDuration(d.seconds)} · {d.heartbeats} 次心跳 · 末次 {d.last_active_at.slice(11, 16)}
                                  </span>
                                </div>
                                <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--color-surface2)]">
                                  <div
                                    style={{ width: `${pct}%` }}
                                    className="h-full rounded-full bg-[var(--color-accent)]"
                                  />
                                </div>
                              </li>
                            );
                          })}
                        </ul>
                      )}
                    </Card>
                  )}
                </div>
              ) : null}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
