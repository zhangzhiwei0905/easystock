import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, EmptyState, Pill } from "../../components/ui";
import { FilePdf } from "@phosphor-icons/react";

interface Report {
  title: string;
  date: string;
  org: string;
  rating: string;
  eps_this: number | null;
  eps_next: number | null;
  pdf_url: string;
}

export default function ReportsTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<{ reports: Report[] }>(
    `/api/stock/${code}/reports`
  );
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  const reports = data?.reports || [];

  return (
    <Card>
      <CardHead title="机构研报" desc={`共 ${reports.length} 篇`} />
      {reports.length === 0 ? (
        <EmptyState label="暂无研报" />
      ) : (
        <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
          {reports.slice(0, 40).map((r, i) => (
            <li key={i} className="flex items-start gap-3 px-5 py-3">
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <span className="tnum text-xs text-[var(--color-ink-faint)]">{r.date}</span>
                  <span className="text-xs text-[var(--color-ink-soft)]">{r.org}</span>
                  {r.rating && <Pill tone="accent">{r.rating}</Pill>}
                </div>
                <div className="mt-1 truncate text-sm text-[var(--color-ink)]">{r.title}</div>
                {(r.eps_this || r.eps_next) && (
                  <div className="mt-1 text-xs text-[var(--color-ink-faint)]">
                    EPS 预测 今年 {r.eps_this ?? "-"} / 明年 {r.eps_next ?? "-"}
                  </div>
                )}
              </div>
              {r.pdf_url && (
                <a
                  href={r.pdf_url}
                  target="_blank"
                  rel="noreferrer"
                  className="mt-0.5 flex shrink-0 items-center gap-1 rounded-md border border-[var(--color-line)] px-2 py-1 text-xs text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)]"
                >
                  <FilePdf size={14} /> PDF
                </a>
              )}
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
