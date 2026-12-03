import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, EmptyState } from "../../components/ui";
import { fmtPct, dirColor } from "../../lib/format";

interface Board {
  name: string;
  code: string;
  change_pct: number | string;
  lead_stock: string;
}
interface SectorsData {
  blocks: { total: number; boards: Board[]; concept_tags: string[] };
  hot_concepts: { concept: string; hit: number }[];
}

export default function SectorsTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<SectorsData>(
    `/api/stock/${code}/sectors`
  );
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const boards = data.blocks?.boards || [];
  const hot = data.hot_concepts || [];

  return (
    <div className="grid gap-4 lg:grid-cols-3">
      <Card className="lg:col-span-2">
        <CardHead title="所属板块" desc={`行业 / 概念 / 地域 · 共 ${boards.length} 个`} />
        {boards.length === 0 ? (
          <EmptyState />
        ) : (
          <div className="grid grid-cols-1 gap-px overflow-hidden border-t border-[var(--color-line-soft)] bg-[var(--color-line-soft)] sm:grid-cols-2">
            {boards.map((b) => {
              const pct = typeof b.change_pct === "string" ? parseFloat(b.change_pct) : b.change_pct;
              return (
                <div
                  key={b.code + b.name}
                  className="flex items-center justify-between bg-[var(--color-surface)] px-4 py-2.5"
                >
                  <div className="min-w-0">
                    <div className="truncate text-sm text-[var(--color-ink)]">{b.name}</div>
                    {b.lead_stock && (
                      <div className="truncate text-xs text-[var(--color-ink-faint)]">
                        龙头 {b.lead_stock}
                      </div>
                    )}
                  </div>
                  <span className={`tnum text-sm ${dirColor(pct)}`}>{fmtPct(pct)}</span>
                </div>
              );
            })}
          </div>
        )}
      </Card>

      <Card>
        <CardHead title="热门概念命中" desc="当下被归入炒作的概念" />
        {hot.length === 0 ? (
          <EmptyState label="暂无热门概念" />
        ) : (
          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {hot.slice(0, 12).map((h, i) => (
              <li key={i} className="flex items-center justify-between px-4 py-2.5 text-sm">
                <span className="text-[var(--color-ink)]">{h.concept}</span>
                <span className="tnum text-xs text-[var(--color-ink-faint)]">
                  热度 {h.hit ?? "-"}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
