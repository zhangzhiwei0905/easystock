import { useMemo } from "react";
import type { EChartsOption } from "echarts";
import EChart, { chartTheme, UP, DOWN } from "../EChart";
import { EmptyState } from "../ui";
import { useTheme } from "../../lib/theme";

export interface IntradayPoint {
  time: string;
  price: number;
  vol: number;
  avg: number;
}

export interface IntradayData {
  date: string;
  prev_close: number;
  points: IntradayPoint[];
}

export interface MinuteLevelLine {
  label: string;
  price: number;
  kind?: "buy" | "add" | "reduce" | "stop" | "cost" | "custom" | "reference";
  color?: string;
  dashed?: boolean;
}

export interface MinutePriceBand {
  lo: number;
  hi: number;
  label?: string;
}

// 时间轴只标整点刻度，11:30/13:00 午休边界各标一次
const TICKS = ["09:30", "10:00", "10:30", "11:00", "11:30", "13:30", "14:00", "14:30", "15:00"];

function fmtVol(v: number): string {
  if (v >= 1e8) return `${(v / 1e8).toFixed(2)} 亿手`;
  if (v >= 1e4) return `${(v / 1e4).toFixed(2)} 万手`;
  return `${Math.round(v)} 手`;
}

function resolveLevelColor(
  line: MinuteLevelLine,
  c: ReturnType<typeof chartTheme>,
): string {
  if (line.color && !line.color.startsWith("var(")) return line.color;
  switch (line.kind) {
    case "stop":
      return c.up;
    case "reduce":
      return c.gold;
    case "cost":
      return c.down;
    case "buy":
    case "add":
      return c.accent;
    case "reference":
      return c.inkFaint;
    default:
      return c.inkSoft;
  }
}

export default function MinuteChart({
  data,
  levels,
  band,
  height = 290,
}: {
  data: IntradayData | null;
  levels?: MinuteLevelLine[];
  band?: MinutePriceBand | null;
  height?: number;
}) {
  const { theme } = useTheme();
  const c = chartTheme(theme);

  const option = useMemo<EChartsOption>(() => {
    const pts = data?.points ?? [];
    const pc = data?.prev_close || 0;
    const times = pts.map((p) => p.time);
    const prices = pts.map((p) => p.price);
    const avgs = pts.map((p) => p.avg);
    const vols = pts.map((p, i) => ({
      value: p.vol,
      // 分钟量柱颜色跟随该分钟价格方向（首分钟对昨收）
      itemStyle: {
        color: (i === 0 ? p.price >= pc : p.price >= pts[i - 1].price) ? UP + "80" : DOWN + "80",
      },
    }));

    // 价格轴围绕分时与合理范围内的关键线位取范围，防止极端挂单价把分时线压扁
    let lo = Math.min(...prices, ...(pc > 0 ? [pc] : []));
    let hi = Math.max(...prices, ...(pc > 0 ? [pc] : []));
    if (!isFinite(lo) || !isFinite(hi)) {
      lo = pc * 0.99 || 0;
      hi = pc * 1.01 || 1;
    }
    const baseLo = lo;
    const baseHi = hi;
    const inReasonableRange = (v: number) => {
      if (!Number.isFinite(v) || v <= 0) return false;
      if (pc > 0) return Math.abs(v / pc - 1) <= 0.15;
      return v >= baseLo * 0.85 && v <= baseHi * 1.15;
    };

    const validLevels = (levels ?? []).filter(
      (l) => Number.isFinite(l.price) && l.price > 0,
    );
    for (const l of validLevels) {
      if (inReasonableRange(l.price)) {
        lo = Math.min(lo, l.price);
        hi = Math.max(hi, l.price);
      }
    }
    const validBand =
      band &&
      Number.isFinite(band.lo) &&
      Number.isFinite(band.hi) &&
      band.lo > 0 &&
      band.hi > 0
        ? {
            lo: Math.min(band.lo, band.hi),
            hi: Math.max(band.lo, band.hi),
            label: band.label,
          }
        : null;
    if (validBand) {
      if (inReasonableRange(validBand.lo)) lo = Math.min(lo, validBand.lo);
      if (inReasonableRange(validBand.hi)) hi = Math.max(hi, validBand.hi);
    }

    if (!isFinite(lo) || !isFinite(hi) || lo === hi) {
      lo = (pc || lo || 1) * 0.99;
      hi = (pc || hi || 1) * 1.01;
    }
    const pad = (hi - lo) * 0.08 || 0.01;
    lo -= pad;
    hi += pad;

    const lastUp = pts.length ? pts[pts.length - 1].price >= pc : true;
    const lineColor = lastUp ? UP : DOWN;

    const volHeight = height >= 280 ? 36 : 32;
    const topPad = 10;
    const gap = 18;
    const bottomPad = 20;
    const mainHeight = Math.max(120, height - topPad - gap - volHeight - bottomPad);
    const volTop = topPad + mainHeight + gap;

    const markLineData: Array<Record<string, unknown>> = [];
    if (pc > 0) {
      markLineData.push({
        yAxis: pc,
        lineStyle: { type: "dashed", color: c.inkFaint, width: 1 },
        label: { show: false },
      });
    }
    for (const l of validLevels) {
      if (l.price < lo || l.price > hi) continue;
      const color = resolveLevelColor(l, c);
      markLineData.push({
        yAxis: l.price,
        lineStyle: {
          type: l.dashed === false ? "solid" : "dashed",
          color,
          width: 1.1,
        },
        label: {
          show: true,
          position: "insideEndTop",
          formatter: `${l.label} ${l.price.toFixed(2)}`,
          color,
          fontSize: 10,
          backgroundColor: c.surface + "cc",
          padding: [1, 4],
          borderRadius: 3,
        },
      });
    }

    return {
      backgroundColor: "transparent",
      animation: false,
      tooltip: {
        trigger: "axis",
        axisPointer: { type: "cross" },
        ...c.tooltip,
        formatter: (params: unknown) => {
          const arr = (Array.isArray(params) ? params : [params]) as Array<{
            seriesName?: string;
            name?: string;
            value?: unknown;
            marker?: string;
          }>;
          if (!arr.length) return "";
          const first = pts.find((p) => p.time === arr[0].name);
          if (!first) return "";
          const pct = pc ? ((first.price / pc - 1) * 100).toFixed(2) : "-";
          const lines = [
            `${arr[0].marker}价格：${first.price.toFixed(2)}（${pct >= "0" ? "+" : ""}${pct}%）`,
          ];
          const avgSeries = arr.find((a) => a.seriesName === "均价");
          if (avgSeries) lines.push(`${avgSeries.marker}均价：${Number(avgSeries.value).toFixed(2)}`);
          const volSeries = arr.find((a) => a.seriesName === "成交量");
          if (volSeries) lines.push(`${volSeries.marker}成交量：${fmtVol(Number(volSeries.value))}`);
          return `<div style="font-weight:600;margin-bottom:4px">${first.time}</div>` + lines.join("<br/>");
        },
      },
      axisPointer: { link: [{ xAxisIndex: "all" }] },
      grid: [
        { left: 56, right: 52, top: topPad, height: mainHeight },
        { left: 56, right: 52, top: volTop, height: volHeight },
      ],
      xAxis: [
        {
          type: "category",
          data: times,
          gridIndex: 0,
          boundaryGap: false,
          axisLabel: { show: false },
          axisTick: { show: false },
          axisLine: { lineStyle: { color: c.line } },
        },
        {
          type: "category",
          data: times,
          gridIndex: 1,
          boundaryGap: false,
          axisLine: { lineStyle: { color: c.line } },
          axisTick: { show: false },
          axisLabel: {
            color: c.inkFaint,
            fontSize: 10,
            interval: (index: number, value: string) => TICKS.includes(value) || index === times.length - 1,
          },
        },
      ],
      yAxis: [
        {
          gridIndex: 0,
          min: lo,
          max: hi,
          axisLabel: { color: c.inkSoft, fontSize: 10 },
          splitLine: { lineStyle: { color: c.lineSoft } },
        },
        {
          gridIndex: 0,
          position: "right",
          min: pc ? (lo / pc - 1) * 100 : 0,
          max: pc ? (hi / pc - 1) * 100 : 1,
          axisLabel: {
            color: c.inkFaint,
            fontSize: 10,
            formatter: (v: number) => `${v.toFixed(1)}%`,
          },
          splitLine: { show: false },
        },
        {
          gridIndex: 1,
          scale: true,
          axisLabel: { show: false },
          splitLine: { show: false },
          splitNumber: 2,
        },
      ],
      series: [
        {
          name: "价格",
          type: "line",
          data: prices,
          xAxisIndex: 0,
          yAxisIndex: 0,
          showSymbol: false,
          symbol: "circle",
          symbolSize: 4,
          lineStyle: { width: 1.2, color: lineColor },
          itemStyle: { color: lineColor },
          emphasis: { disabled: true },
          markLine: markLineData.length
            ? {
                symbol: "none",
                silent: true,
                data: markLineData as never,
              }
            : undefined,
          markArea:
            validBand && validBand.hi >= lo && validBand.lo <= hi
              ? {
                  silent: true,
                  itemStyle: {
                    color: c.accent + "1f",
                    borderColor: c.accent + "55",
                    borderWidth: 1,
                  },
                  data: [
                    [
                      { yAxis: Math.max(lo, validBand.lo) },
                      { yAxis: Math.min(hi, validBand.hi) },
                    ],
                  ],
                }
              : undefined,
        },
        {
          name: "均价",
          type: "line",
          data: avgs,
          xAxisIndex: 0,
          yAxisIndex: 0,
          showSymbol: false,
          lineStyle: { width: 1.2, color: c.gold },
          itemStyle: { color: c.gold },
          emphasis: { disabled: true },
        },
        {
          name: "成交量",
          type: "bar",
          data: vols,
          xAxisIndex: 1,
          yAxisIndex: 2,
          barWidth: "55%",
        },
      ],
    };
  }, [data, levels, band, height, c]);

  if (!data || !data.points?.length) return <EmptyState label="暂无分时数据" />;
  return <EChart option={option} height={height} />;
}
