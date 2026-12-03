import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BellRinging } from "@phosphor-icons/react";
import { api } from "../../api/client";
import { useFetch } from "../../lib/useFetch";
import { isTradingHours } from "../../lib/trading";
import type {
  Quote,
  StockKLineResponse,
  StockProfileResponse,
} from "../../api/client";
import { Card, CardHead, Loading, ErrorBox, Stat } from "../../components/ui";
import KLineChart from "../../components/charts/KLineChart";
import MinuteChart, { type IntradayData } from "../../components/charts/MinuteChart";
import { fmtNum, fmtPct, dirColor } from "../../lib/format";

export default function OverviewTab({
  code,
  quote,
  isFund = false,
}: {
  code: string;
  quote?: Partial<Quote>;
  isFund?: boolean;
}) {
  const klineState = useFetch<StockKLineResponse>(
    `/api/stock/${code}/kline`
  );
  const profileState = useFetch<StockProfileResponse>(
    `/api/stock/${code}/profile`
  );
  const kline = klineState.data?.kline;
  const info = profileState.data?.info;
  const q = quote || {};
  const industry =
    info?.industry && info.industry !== "-" ? info.industry : null;

  const [minute, setMinute] = useState<IntradayData | null>(null);
  const [minuteError, setMinuteError] = useState<string | null>(null);

  // 分时盯盘：交易时段 15s 轮询，页面隐藏时暂停、切回前台立刻补一次
  useEffect(() => {
    let stopped = false;
    const load = async () => {
      try {
        const d = await api.get<IntradayData>(`/api/stock/${code}/intraday`);
        if (stopped) return;
        // 腾讯源带深市盘后定价交易（15:05-15:30）分钟点，盯盘分时裁掉
        const pts = (d.points || []).filter((p) => p.time <= "15:00");
        setMinute(pts.length ? { ...d, points: pts } : d);
        setMinuteError(null);
      } catch {
        if (!stopped) setMinuteError("分时数据加载失败，下次轮询自动重试");
      }
    };
    load();
    const id = window.setInterval(() => {
      if (isTradingHours() && document.visibilityState === "visible") load();
    }, 15000);
    const onVisible = () => {
      if (document.visibilityState === "visible" && isTradingHours()) load();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      stopped = true;
      window.clearInterval(id);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [code]);

  const lastPoint = minute?.points?.length
    ? minute.points[minute.points.length - 1]
    : null;
  const lastPct =
    lastPoint && minute?.prev_close
      ? (lastPoint.price / minute.prev_close - 1) * 100
      : null;

  const stats: { label: string; value: string; cls?: string }[] = isFund
    ? [
        {
          label: "IOPV 参考净值",
          value: fmtNum(q.iopv || undefined, 4),
          cls: "text-[var(--color-accent-strong)]",
        },
        {
          label: "溢折价率",
          value: fmtPct(q.iopv ? q.premium_pct : undefined),
          cls: dirColor(q.iopv ? q.premium_pct : undefined),
        },
        { label: "最新单位净值", value: fmtNum(q.nav || undefined, 4) },
        { label: "基金规模", value: `${fmtNum(q.mcap_yi)} 亿` },
        { label: "换手率", value: `${fmtNum(q.turnover_pct)}%` },
        { label: "量比", value: fmtNum(q.vol_ratio) },
        { label: "振幅", value: `${fmtNum(q.amplitude_pct)}%` },
        { label: "今开", value: fmtNum(q.open) },
        { label: "最高", value: fmtNum(q.high), cls: "text-[var(--color-up)]" },
        { label: "最低", value: fmtNum(q.low), cls: "text-[var(--color-down)]" },
        {
          label: "涨停 / 跌停",
          value: `${fmtNum(q.limit_up)} / ${fmtNum(q.limit_down)}`,
        },
        { label: "成交额", value: `${fmtNum((q.amount_wan ?? NaN) / 1e4)} 亿` },
      ]
    : [
        { label: "市盈率 TTM", value: fmtNum(q.pe_ttm) },
        { label: "市净率 PB", value: fmtNum(q.pb) },
        { label: "总市值", value: `${fmtNum(q.mcap_yi)} 亿` },
        { label: "流通市值", value: `${fmtNum(q.float_mcap_yi)} 亿` },
        { label: "换手率", value: `${fmtNum(q.turnover_pct)}%` },
        { label: "量比", value: fmtNum(q.vol_ratio) },
        { label: "振幅", value: `${fmtNum(q.amplitude_pct)}%` },
        { label: "今开", value: fmtNum(q.open) },
        { label: "最高", value: fmtNum(q.high), cls: "text-[var(--color-up)]" },
        { label: "最低", value: fmtNum(q.low), cls: "text-[var(--color-down)]" },
        {
          label: "涨停 / 跌停",
          value: `${fmtNum(q.limit_up)} / ${fmtNum(q.limit_down)}`,
        },
        { label: "成交额", value: `${fmtNum((q.amount_wan ?? NaN) / 1e4)} 亿` },
      ];

  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <div className="min-w-0 space-y-4 lg:col-span-2">
        <Card>
          <CardHead
            title="当日分时"
            desc={
              minute?.date
                ? `${minute.date}${isTradingHours() ? " · 交易时段每15秒自动刷新" : " · 已收盘"}`
                : "交易时段每15秒自动刷新"
            }
            right={
              <div className="flex items-center gap-2">
                {lastPoint && lastPct != null && (
                  <span className={`tnum text-sm font-semibold ${dirColor(lastPct)}`}>
                    {lastPoint.price.toFixed(2)}{" "}
                    <span className="text-xs">
                      {lastPct >= 0 ? "+" : ""}
                      {lastPct.toFixed(2)}%
                    </span>
                  </span>
                )}
                <Link
                  to={`/alerts?code=${code}`}
                  title="设盯盘：添加价位预警与涨跌幅提醒"
                  aria-label="设盯盘"
                  className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                >
                  <BellRinging size={15} weight="bold" />
                </Link>
              </div>
            }
          />
          <div className="px-2 pb-3">
            {minute ? (
              <MinuteChart data={minute} />
            ) : minuteError ? (
              <div className="px-3 pb-3">
                <ErrorBox message={minuteError} />
              </div>
            ) : (
              <Loading label="分时加载中" />
            )}
          </div>
        </Card>

        <Card>
          <CardHead title="日K线" desc="前复权 · MA5/10/20 · 滚轮缩放" />
          <div className="px-2 pb-3">
            {klineState.loading ? (
              <Loading label="K线加载中" />
            ) : klineState.error ? (
              <div className="px-3 pb-3">
                <ErrorBox message={klineState.error} />
              </div>
            ) : kline ? (
              <KLineChart data={kline} />
            ) : (
              <KLineChart data={{ keys: [], rows: [] }} />
            )}
          </div>
        </Card>
      </div>

      <div className="min-w-0 space-y-4">
        <Card>
          <CardHead
            title="关键指标"
            right={
              <span className="text-xs text-[var(--color-ink-faint)]">
                {profileState.loading
                  ? "行业加载中"
                  : industry || (isFund ? q.instrument_type || "场内基金" : "行业暂缺")}
              </span>
            }
          />
          <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {stats.map((s) => (
              <Stat key={s.label} label={s.label} value={s.value} valueClass={s.cls} />
            ))}
          </div>
        </Card>
        <Card className="px-4 py-3.5">
          <div className="flex items-center justify-between text-xs text-[var(--color-ink-soft)]">
            <span>上市日期</span>
            <span
              className="tnum"
              title={profileState.error || undefined}
            >
              {profileState.loading ? "加载中" : fmtListDate(info?.list_date)}
            </span>
          </div>
          {isFund && (
            <div className="mt-2 flex items-center justify-between text-xs text-[var(--color-ink-soft)]">
              <span>基金类型</span>
              <span className="tnum">
                {profileState.loading ? "加载中" : q.instrument_type || "场内基金"}
              </span>
            </div>
          )}
          <div className="mt-2 flex items-center justify-between text-xs text-[var(--color-ink-soft)]">
            <span>较昨收</span>
            <span className={`tnum ${dirColor(q.change_pct)}`}>
              {fmtPct(q.change_pct)}
            </span>
          </div>
        </Card>
      </div>
    </div>
  );
}

function fmtListDate(d?: string): string {
  if (!d || d.length < 8) return "-";
  return `${d.slice(0, 4)}-${d.slice(4, 6)}-${d.slice(6, 8)}`;
}
