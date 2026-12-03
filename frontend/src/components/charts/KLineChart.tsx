import type { EChartsOption } from "echarts";
import EChart, { chartTheme, UP, DOWN } from "../EChart";
import { EmptyState } from "../ui";
import { useTheme } from "../../lib/theme";

interface KLine {
  keys: string[];
  rows: Record<string, string>[];
}

export interface TradeMarker {
  side: "buy" | "sell";
  price: number;
  shares: number;
  trade_date: string;
  note?: string;
  realized_pnl?: number;
}

interface TradePoint {
  value: [string, number];
  trade: TradeMarker;
  displayDate: string;
  originalDate: string;
  dateIndex: number;
  symbol: string;
  symbolSize: number;
  symbolRotate?: number;
  itemStyle: { color: string; borderColor: string; borderWidth: number };
  label: {
    show: boolean;
    formatter: string;
    color: string;
    fontSize: number;
    fontWeight: number;
    position: "top" | "bottom";
    distance: number;
    backgroundColor: string;
    borderRadius: number;
    padding: [number, number];
  };
}

const MA_COLORS: Record<string, string> = {
  ma5avgprice: "#d6a84f",
  ma10avgprice: "#36b7ff",
  ma20avgprice: "#8aa1bd",
};

const fmtVol = (v: number): string => {
  const a = Math.abs(v);
  if (a >= 1e8) return (v / 1e8).toFixed(2) + "亿";
  if (a >= 1e4) return (v / 1e4).toFixed(2) + "万";
  return String(v);
};

const tradeDate = (v: string) => v.slice(0, 10);
const shortDate = (v: string) => (v.length > 5 ? v.slice(5) : v);

function nearestDateIndex(dates: string[], date: string) {
  const target = tradeDate(date);
  if (!target) return -1;
  const exact = dates.findIndex((d) => d === target);
  if (exact >= 0) return exact;
  const next = dates.findIndex((d) => d >= target);
  return next >= 0 ? next : dates.length - 1;
}

export default function KLineChart({
  data,
  take = 120,
  tradeMarkers = [],
}: {
  data: KLine;
  take?: number;
  tradeMarkers?: TradeMarker[];
}) {
  const { theme } = useTheme();
  const c = chartTheme(theme);
  const allRows = data?.rows || [];
  if (!allRows.length) return <EmptyState label="暂无K线数据" />;

  const pick = (names: string[]) =>
    data.keys.find((k) => names.includes(k.toLowerCase())) || "";
  // 百度同时返回 timestamp(unix 秒) 与 time(YYYY-MM-DD)，且 timestamp 在前；
  // pick 按 keys 顺序取，会误取 timestamp，故优先取可读日期字段。
  const kTime = pick(["time", "date"]) || pick(["timestamp"]);
  const kOpen = pick(["open"]);
  const kClose = pick(["close"]);
  const kLow = pick(["low"]);
  const kHigh = pick(["high"]);
  const kVol = pick(["volume", "vol"]);

  const allDates = allRows.map((r) => (r[kTime] || "").slice(0, 10));
  const baseStart = Math.max(0, allRows.length - take);
  const matchedTradeIndexes = tradeMarkers
    .map((m) => nearestDateIndex(allDates, m.trade_date))
    .filter((idx) => idx >= 0);
  const earliestTradeIndex = matchedTradeIndexes.length ? Math.min(...matchedTradeIndexes) : -1;
  const startIndex = earliestTradeIndex >= 0 ? Math.min(baseStart, Math.max(0, earliestTradeIndex - 8)) : baseStart;
  const rows = allRows.slice(startIndex);

  const fullDates = rows.map((r) => (r[kTime] || "").slice(0, 10));
  const candle = rows.map((r) => [+r[kOpen], +r[kClose], +r[kLow], +r[kHigh]]);
  const vols = rows.map((r, i) => ({
    value: +r[kVol],
    itemStyle: { color: candle[i][1] >= candle[i][0] ? UP + "99" : DOWN + "99" },
  }));

  const maSeries = Object.keys(MA_COLORS)
    .filter((mk) => data.keys.includes(mk))
    .map((mk) => ({
      name: mk.replace("avgprice", "").toUpperCase(),
      type: "line" as const,
      data: rows.map((r) => (r[mk] ? +r[mk] : null)),
      smooth: true,
      showSymbol: false,
      lineStyle: { width: 1, color: MA_COLORS[mk] },
    }));

  const markerData = tradeMarkers
    .map<TradePoint | null>((m) => {
      const idx = nearestDateIndex(fullDates, m.trade_date);
      if (idx < 0) return null;
      const displayDate = fullDates[idx];
      const isBuy = m.side === "buy";
      return {
        value: [displayDate, m.price],
        trade: m,
        displayDate,
        originalDate: tradeDate(m.trade_date),
        dateIndex: idx,
        symbol: isBuy ? "triangle" : "pin",
        symbolSize: isBuy ? 20 : 22,
        symbolRotate: isBuy ? 0 : 180,
        itemStyle: { color: isBuy ? UP : DOWN, borderColor: "#fff", borderWidth: 1 },
        label: {
          show: true,
          formatter: `${isBuy ? "买" : "卖"} ${shortDate(displayDate)}`,
          color: "#fff",
          fontSize: 10,
          fontWeight: 600,
          position: isBuy ? "bottom" : "top",
          distance: 8,
          backgroundColor: isBuy ? UP : DOWN,
          borderRadius: 4,
          padding: [2, 5],
        },
      };
    })
    .filter((m): m is TradePoint => m != null);

  const buyMarkers = markerData.filter((m) => m.trade.side === "buy");
  const sellMarkers = markerData.filter((m) => m.trade.side === "sell");
  const tradeLineDates = Array.from(new Set(markerData.map((m) => m.displayDate)));
  const earliestVisibleTradeIndex = markerData.length ? Math.min(...markerData.map((m) => m.dateIndex)) : -1;
  const dataZoomStart = earliestVisibleTradeIndex >= 0
    ? Math.max(0, ((earliestVisibleTradeIndex - 5) / Math.max(fullDates.length - 1, 1)) * 100)
    : 40;

  const option: EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    legend: {
      data: maSeries
        .map((s) => s.name)
        .concat(buyMarkers.length ? ["买入"] : [])
        .concat(sellMarkers.length ? ["卖出"] : []),
      textStyle: { color: c.inkSoft, fontSize: 11 },
      right: 10,
      top: 0,
    },
    tooltip: {
      trigger: "axis",
      axisPointer: { type: "cross" },
      ...c.tooltip,
      formatter: (params: unknown) => {
        const arr = (Array.isArray(params) ? params : [params]) as Array<{
          seriesName?: string;
          name?: string;
          value?: unknown;
          data?: { trade?: TradeMarker; displayDate?: string; originalDate?: string };
          marker?: string;
        }>;
        if (!arr.length) return "";
        const title = arr[0].name || "";
        const lines: string[] = [];
        for (const p of arr) {
          const name = p.seriesName || "";
          const v = p.value;
          if (name === "K线" && Array.isArray(v)) {
            // ECharts candlestick tooltip: value = [index, open, close, low, high]
            lines.push(`${p.marker}开/收：${(+v[1]).toFixed(2)} / ${(+v[2]).toFixed(2)}`);
            lines.push(`高/低：${(+v[4]).toFixed(2)} / ${(+v[3]).toFixed(2)}`);
          } else if (name === "成交量") {
            lines.push(`${p.marker}成交量：${fmtVol(Number(v))}`);
          } else if (name === "买入" || name === "卖出") {
            const t = p.data?.trade;
            if (t) {
              const side = t.side === "buy" ? "买入" : "卖出";
              const displayDate = p.data?.displayDate || "";
              const originalDate = p.data?.originalDate || tradeDate(t.trade_date);
              const mapped = displayDate && originalDate && displayDate !== originalDate
                ? `（显示在 ${displayDate}）`
                : "";
              lines.push(`${p.marker}${side}：${t.price} × ${t.shares}`);
              lines.push(`日期：${originalDate}${mapped}`);
              if (t.side === "sell" && t.realized_pnl != null)
                lines.push(`已实现盈亏：${t.realized_pnl.toFixed(2)}`);
              if (t.note) lines.push(`备注：${t.note}`);
            }
          } else if (typeof v === "number" && v != null) {
            lines.push(`${p.marker}${name}：${v.toFixed(2)}`);
          }
        }
        return (
          `<div style="font-weight:600;margin-bottom:4px">${title}</div>` + lines.join("<br/>")
        );
      },
    },
    grid: [
      { left: 48, right: 16, top: 28, height: "56%" },
      { left: 48, right: 16, top: "70%", bottom: 28 },
    ],
    xAxis: [
      {
        type: "category",
        data: fullDates,
        boundaryGap: true,
        axisLabel: { show: false },
        axisLine: { lineStyle: { color: c.line } },
      },
      {
        type: "category",
        gridIndex: 1,
        data: fullDates,
        boundaryGap: true,
        axisLabel: {
          color: c.inkFaint,
          fontSize: 10,
          hideOverlap: true,
          showMinLabel: false,
          showMaxLabel: false,
          formatter: (v: string) => (v.length > 5 ? v.slice(5) : v),
        },
        axisLine: { lineStyle: { color: c.line } },
        axisTick: { show: false },
      },
    ],
    yAxis: [
      { scale: true, ...c.axis },
      {
        gridIndex: 1,
        scale: true,
        axisLabel: { show: false },
        axisLine: { show: false },
        axisTick: { show: false },
        splitLine: { show: false },
      },
    ],
    dataZoom: [{ type: "inside", xAxisIndex: [0, 1], start: dataZoomStart, end: 100 }],
    series: [
      {
        name: "K线",
        type: "candlestick",
        data: candle,
        itemStyle: { color: UP, color0: DOWN, borderColor: UP, borderColor0: DOWN },
        markLine: tradeLineDates.length
          ? {
              silent: true,
              symbol: "none",
              label: { show: false },
              lineStyle: { color: c.inkFaint, type: "dashed", width: 1, opacity: 0.55 },
              data: tradeLineDates.map((d) => ({ xAxis: d })),
            }
          : undefined,
      },
      ...maSeries,
      ...(buyMarkers.length
        ? [
            {
              name: "买入",
              type: "scatter" as const,
              data: buyMarkers,
              z: 10,
            },
          ]
        : []),
      ...(sellMarkers.length
        ? [
            {
              name: "卖出",
              type: "scatter" as const,
              data: sellMarkers,
              z: 10,
            },
          ]
        : []),
      { name: "成交量", type: "bar", xAxisIndex: 1, yAxisIndex: 1, data: vols },
    ],
  };

  return <EChart option={option} height={380} />;
}
