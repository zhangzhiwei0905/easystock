import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, EmptyState, Pill } from "../../components/ui";
import { ArrowSquareOut } from "@phosphor-icons/react";

interface Ann {
  title: string;
  type: string;
  date: string;
  url: string;
}

export default function AnnouncementsTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<{ announcements: Ann[] }>(
    `/api/stock/${code}/announcements`
  );
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  const anns = data?.announcements || [];

  return (
    <Card>
      <CardHead title="公司公告" desc="巨潮资讯" />
      {anns.length === 0 ? (
        <EmptyState />
      ) : (
        <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
          {anns.map((a, i) => (
            <li key={i} className="flex items-center gap-3 px-5 py-3">
              <span className="tnum w-20 shrink-0 text-xs text-[var(--color-ink-faint)]">
                {a.date}
              </span>
              {a.type && <Pill>{a.type}</Pill>}
              <a
                href={a.url}
                target="_blank"
                rel="noreferrer"
                className="group flex min-w-0 flex-1 items-center gap-1.5"
              >
                <span className="truncate text-sm text-[var(--color-ink)] group-hover:text-[var(--color-accent-strong)]">
                  {a.title}
                </span>
                <ArrowSquareOut
                  size={13}
                  className="shrink-0 text-[var(--color-ink-faint)] group-hover:text-[var(--color-accent-strong)]"
                />
              </a>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}
