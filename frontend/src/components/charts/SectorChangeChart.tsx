import type { EChartsOption } from "echarts";
import EChart, { DOWN, UP, chartTheme } from "../EChart";
import { useStockDrawer } from "../StockDrawerProvider";
import { useTheme } from "../../lib/theme";

// 板块龙头页图表视图的输入行（页面把行情拍平后传入，组件不依赖页面类型）
export interface SectorAvgRow {
  name: string;
  avg: number | null;
  up: number;
  down: number;
}

export interface StockChangeRow {
  code: string;
  name: string;
  sector: string;
  /** 板块序号：图表按它分组排序，保持同板块相邻 */
  order: number;
  changePct: number;
  price: number;
  changeAmt: number;
  amountYi: number | null;
  turnoverPct: number | null;
}

/** 板块均值横条图：红涨绿跌，一板一条 */
export function SectorAvgChart({ rows }: { rows: SectorAvgRow[] }) {
  const { theme } = useTheme();
  const c = chartTheme(theme);
  const data = [...rows].sort((a, b) => (b.avg ?? -99) - (a.avg ?? -99));
  const option: EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "item",
      ...c.tooltip,
      formatter: (p: unknown) => {
        const { name } = p as { name: string };
        const row = data.find((r) => r.name === name);
        if (!row) return "";
        const avg = row.avg == null ? "—" : `${row.avg > 0 ? "+" : ""}${row.avg.toFixed(2)}%`;
        return `<b>${row.name}</b><br/>均值 ${avg} · 涨${row.up}/跌${row.down}`;
      },
    },
    grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
    xAxis: {
      type: "value",
      axisLabel: { ...c.axis.axisLabel, formatter: "{value}%" },
      axisLine: c.axis.axisLine,
      splitLine: c.axis.splitLine,
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: data.map((r) => r.name),
      axisLine: c.axis.axisLine,
      axisLabel: { ...c.axis.axisLabel, fontSize: 12 },
      splitLine: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 18,
        data: data.map((r) => ({
          value: r.avg ?? 0,
          itemStyle: {
            color: r.avg == null ? c.inkFaint : r.avg >= 0 ? UP + "d9" : DOWN + "d9",
          },
          label: {
            show: true,
            position: (r.avg ?? 0) >= 0 ? "right" : "left",
            color: r.avg == null ? c.inkFaint : r.avg >= 0 ? UP : DOWN,
            fontSize: 11,
            formatter: () =>
              r.avg == null ? "—" : `${r.avg > 0 ? "+" : ""}${r.avg.toFixed(2)}%`,
          },
        })),
      },
    ],
  };
  return <EChart option={option} height={Math.max(data.length * 30 + 24, 120)} />;
}

/** 个股涨跌幅横条图：按板块分组排序，点柱在当前页打开个股抽屉 */
export function StockChangeChart({ rows }: { rows: StockChangeRow[] }) {
  const { theme } = useTheme();
  const c = chartTheme(theme);
  const { open } = useStockDrawer();
  // 板块间按首只排序保持分组视觉连续，组内按涨跌幅降序
  const ordered = [...rows].sort((a, b) => a.order - b.order || b.changePct - a.changePct);
  const option: EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: {
      trigger: "item",
      ...c.tooltip,
      formatter: (p: unknown) => {
        const { dataIndex } = p as { dataIndex: number };
        const r = ordered[dataIndex];
        if (!r) return "";
        return [
          `<b>${r.name}</b> <span style="color:${c.inkFaint}">${r.code} · ${r.sector}</span>`,
          `现价 ${r.price.toFixed(2)}（${r.changeAmt > 0 ? "+" : ""}${r.changeAmt.toFixed(2)}）`,
          `成交额 ${r.amountYi == null ? "—" : `${r.amountYi.toFixed(2)}亿`} · 换手 ${
            r.turnoverPct == null ? "—" : `${r.turnoverPct.toFixed(2)}%`
          }`,
        ].join("<br/>");
      },
    },
    grid: { left: 8, right: 56, top: 8, bottom: 8, containLabel: true },
    xAxis: {
      type: "value",
      axisLabel: { ...c.axis.axisLabel, formatter: "{value}%" },
      axisLine: c.axis.axisLine,
      splitLine: c.axis.splitLine,
    },
    yAxis: {
      type: "category",
      inverse: true,
      data: ordered.map((r) => r.name),
      axisLine: c.axis.axisLine,
      axisLabel: { ...c.axis.axisLabel, fontSize: 11 },
      splitLine: { show: false },
    },
    series: [
      {
        type: "bar",
        barMaxWidth: 14,
        cursor: "pointer",
        data: ordered.map((r) => ({
          value: r.changePct,
          itemStyle: { color: r.changePct >= 0 ? UP + "cc" : DOWN + "cc" },
          label: {
            show: true,
            position: r.changePct >= 0 ? "right" : "left",
            color: r.changePct >= 0 ? UP : DOWN,
            fontSize: 10,
            formatter: () => `${r.changePct > 0 ? "+" : ""}${r.changePct.toFixed(2)}%`,
          },
        })),
      },
    ],
  };
  return (
    <EChart
      option={option}
      height={Math.max(ordered.length * 17 + 24, 160)}
      onEvents={{
        click: (p: unknown) => {
          const { componentType, dataIndex } = p as {
            componentType: string;
            dataIndex: number;
          };
          if (componentType !== "series") return;
          const r = ordered[dataIndex];
          if (r) open(r.code, r.name);
        },
      }}
    />
  );
}
