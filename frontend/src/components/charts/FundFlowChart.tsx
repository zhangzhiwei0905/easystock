import type { EChartsOption } from "echarts";
import EChart, { chartTheme, UP, DOWN, ACCENT } from "../EChart";
import { EmptyState } from "../ui";
import { useTheme } from "../../lib/theme";

interface DayFlow {
  date: string;
  main_net: number;
  super_net: number;
  large_net: number;
  mid_net: number;
  small_net: number;
}

// 主力净流入（柱）+ 累计（线），单位换算为万元
export default function FundFlowChart({ data, take = 60 }: { data: DayFlow[]; take?: number }) {
  const { theme } = useTheme();
  const c = chartTheme(theme);
  const rows = (data || []).slice(-take);
  if (!rows.length) return <EmptyState label="暂无资金流数据" />;

  const dates = rows.map((r) => r.date.slice(5));
  const mainWan = rows.map((r) => +(r.main_net / 1e4).toFixed(0));
  let acc = 0;
  const cumYi = rows.map((r) => {
    acc += r.main_net;
    return +(acc / 1e8).toFixed(2);
  });

  const option: EChartsOption = {
    backgroundColor: "transparent",
    animation: false,
    tooltip: { trigger: "axis", ...c.tooltip },
    legend: {
      data: ["主力净流入(万)", "累计(亿)"],
      textStyle: { color: c.inkSoft, fontSize: 11 },
      top: 0,
      right: 10,
    },
    grid: { left: 56, right: 56, top: 28, bottom: 28 },
    xAxis: { type: "category", data: dates, ...c.axis },
    yAxis: [
      { type: "value", name: "万", ...c.axis, nameTextStyle: { color: c.inkFaint } },
      {
        type: "value",
        name: "亿",
        position: "right",
        axisLabel: { color: c.inkSoft, fontSize: 11 },
        splitLine: { show: false },
        nameTextStyle: { color: c.inkFaint },
      },
    ],
    series: [
      {
        name: "主力净流入(万)",
        type: "bar",
        data: mainWan.map((v) => ({
          value: v,
          itemStyle: { color: v >= 0 ? UP + "cc" : DOWN + "cc" },
        })),
      },
      {
        name: "累计(亿)",
        type: "line",
        yAxisIndex: 1,
        data: cumYi,
        smooth: true,
        showSymbol: false,
        lineStyle: { color: ACCENT, width: 2 },
      },
    ],
  };

  return <EChart option={option} height={300} />;
}
