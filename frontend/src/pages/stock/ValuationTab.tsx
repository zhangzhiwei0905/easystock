import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, Stat, Pill } from "../../components/ui";
import { fmtNum } from "../../lib/format";

interface ValData {
  name: string;
  price: number;
  pe_ttm: number;
  pb: number;
  eps_cur: number | null;
  eps_next: number | null;
  pe_fwd: number | null;
  cagr_pct: number | null;
  peg: number | null;
  digest_years: number;
  analyst_count: number;
}

function pegTone(peg: number | null): { label: string; cls: string } {
  if (peg === null) return { label: "数据不足", cls: "text-[var(--color-ink-faint)]" };
  if (peg < 1) return { label: "偏低", cls: "text-[var(--color-down)]" };
  if (peg <= 1.5) return { label: "合理", cls: "text-[var(--color-flat)]" };
  return { label: "偏高", cls: "text-[var(--color-up)]" };
}

export default function ValuationTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<ValData>(`/api/stock/${code}/valuation`);
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const peg = pegTone(data.peg);
  const noCoverage = data.analyst_count < 3;

  return (
    <div className="space-y-4">
      <Card>
        <CardHead
          title="估值框架"
          desc="前向PE / PEG / PE消化（锚定 30x 成长股估值线）"
          right={
            <Pill tone={noCoverage ? "default" : "accent"}>
              机构覆盖 {data.analyst_count} 家
            </Pill>
          }
        />
        <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)] md:grid-cols-4">
          <Stat label="市盈率 TTM" value={fmtNum(data.pe_ttm)} />
          <Stat label="前向 PE" value={data.pe_fwd ?? "-"} />
          <Stat
            label="PEG"
            value={data.peg ?? "-"}
            valueClass={peg.cls}
            sub={peg.label}
          />
          <Stat
            label="PE 消化年数"
            value={data.digest_years ? `${data.digest_years} 年` : "已合理"}
          />
          <Stat label="今年一致预期 EPS" value={data.eps_cur ?? "-"} />
          <Stat label="明年一致预期 EPS" value={data.eps_next ?? "-"} />
          <Stat
            label="预期增速 CAGR"
            value={data.cagr_pct !== null ? `${data.cagr_pct}%` : "-"}
          />
          <Stat label="市净率 PB" value={fmtNum(data.pb)} />
        </div>
      </Card>
      {noCoverage && (
        <p className="px-1 text-xs text-[var(--color-ink-faint)]">
          注：机构覆盖少于 3 家，一致预期参考价值有限。
        </p>
      )}
    </div>
  );
}
