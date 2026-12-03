import { useState } from "react";
import { useFetch } from "../../lib/useFetch";
import { Card, Loading, ErrorBox, EmptyState, Tabs } from "../../components/ui";

type Rec = Record<string, string | number>;
interface FinData {
  lrb: Rec[];
  fzb: Rec[];
  llb: Rec[];
  snapshot: Record<string, number>;
}

// 每张表关注的科目（按包含匹配）
const METRICS: Record<string, string[]> = {
  lrb: ["营业总收入", "营业收入", "营业总成本", "营业利润", "利润总额", "净利润", "归属于母公司"],
  fzb: ["资产总计", "负债合计", "所有者权益", "归属于母公司", "货币资金", "存货", "应收"],
  llb: ["经营活动产生的现金流量净额", "投资活动产生的现金流量净额", "筹资活动产生的现金流量净额", "现金及现金等价物净增加额"],
};

function findKey(rec: Rec, name: string): string | null {
  for (const k of Object.keys(rec)) {
    if (k.includes(name) && !k.includes("同比")) return k;
  }
  return null;
}

function StatementTable({ rows, metrics }: { rows: Rec[]; metrics: string[] }) {
  if (!rows?.length) return <EmptyState label="暂无财报数据" />;
  const periods = rows.slice(0, 5);
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="text-left text-xs text-[var(--color-ink-faint)]">
            <th className="sticky left-0 bg-[var(--color-surface)] px-4 py-2 font-normal">科目</th>
            {periods.map((p, i) => (
              <th key={i} className="px-4 py-2 text-right font-normal tnum">
                {String(p["报告期"] ?? "")}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => {
            const sample = findKey(periods[0], m);
            if (!sample) return null;
            return (
              <tr key={m} className="border-t border-[var(--color-line-soft)]">
                <td className="sticky left-0 bg-[var(--color-surface)] px-4 py-2 text-[var(--color-ink-soft)]">
                  {m}
                </td>
                {periods.map((p, i) => {
                  const key = findKey(p, m);
                  return (
                    <td key={i} className="px-4 py-2 text-right tnum text-[var(--color-ink)]">
                      {key ? String(p[key]) : "-"}
                    </td>
                  );
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

export default function FinancialsTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<FinData>(`/api/stock/${code}/financials`);
  const [tab, setTab] = useState("lrb");
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const snap = data.snapshot || {};
  const snapItems = [
    { label: "每股收益", v: snap.eps },
    { label: "每股净资产", v: snap.bvps },
    { label: "净资产收益率", v: snap.roe },
  ].filter((x) => x.v !== undefined);

  return (
    <Card>
      <div className="flex items-center justify-between px-1 pt-1">
        <Tabs
          active={tab}
          onChange={setTab}
          tabs={[
            { id: "lrb", label: "利润表" },
            { id: "fzb", label: "资产负债表" },
            { id: "llb", label: "现金流量表" },
          ]}
        />
        {snapItems.length > 0 && (
          <div className="hidden gap-4 px-4 text-xs text-[var(--color-ink-soft)] md:flex">
            {snapItems.map((s) => (
              <span key={s.label}>
                {s.label} <b className="tnum text-[var(--color-ink)]">{s.v}</b>
              </span>
            ))}
          </div>
        )}
      </div>
      <div className="py-2">
        <StatementTable rows={data[tab as "lrb" | "fzb" | "llb"]} metrics={METRICS[tab]} />
      </div>
    </Card>
  );
}
