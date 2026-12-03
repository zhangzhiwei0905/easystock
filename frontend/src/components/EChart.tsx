import ReactECharts from "echarts-for-react";
import type { EChartsOption } from "echarts";
import type { Theme } from "../lib/theme";

export type EChartEvents = Record<string, (params: unknown) => void>;

export default function EChart({
  option,
  height = 320,
  onEvents,
}: {
  option: EChartsOption;
  height?: number;
  onEvents?: EChartEvents;
}) {
  return (
    <ReactECharts
      option={option}
      style={{ height, width: "100%" }}
      opts={{ renderer: "canvas" }}
      onEvents={onEvents}
      notMerge
    />
  );
}

// A 股语义色：涨红跌绿。强调色只用于 UI 层级。
export const UP = "#c73542";
export const DOWN = "#087f5b";
export const ACCENT = "#2e5bff";

// 图表中性色随主题切换（不依赖 DOM 计算，保证切换即时生效）
const PALETTE = {
  dark: {
    line: "#343336",
    lineSoft: "#28272a",
    inkSoft: "#c2c2c4",
    inkFaint: "#98989b",
    surface: "#1b1a1b",
    ink: "#fcfcfd",
  },
  light: {
    line: "#e0e0df",
    lineSoft: "#f0f0ef",
    inkSoft: "#494949",
    inkFaint: "#606060",
    surface: "#ffffff",
    ink: "#201f20",
  },
};

export function chartTheme(theme: Theme) {
  const c = PALETTE[theme];
  return {
    ...c,
    up: UP,
    down: DOWN,
    accent: ACCENT,
    gold: "#8a6116",
    axis: {
      axisLine: { lineStyle: { color: c.line } },
      axisLabel: { color: c.inkSoft, fontSize: 11 },
      splitLine: { lineStyle: { color: c.lineSoft } },
    },
    tooltip: {
      backgroundColor: c.surface,
      borderColor: c.line,
      textStyle: { color: c.ink, fontSize: 12 },
      extraCssText: "box-shadow:0 12px 32px rgba(20,19,20,.14);border-radius:8px;",
    },
  };
}
