import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, EmptyState } from "../../components/ui";
import { ArrowSquareOut } from "@phosphor-icons/react";

interface NewsData {
  news: { title: string; time: string; source: string; url: string }[];
  irm: {
    question: string;
    answer: string | null;
    answerer: string | null;
    ask_time: string;
  }[];
}

export default function NewsTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<NewsData>(`/api/stock/${code}/news`);
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const news = data.news || [];
  const irm = data.irm || [];

  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <Card>
        <CardHead title="个股新闻" desc="东方财富" />
        {news.length === 0 ? (
          <EmptyState />
        ) : (
          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {news.slice(0, 20).map((n, i) => (
              <li key={i} className="px-5 py-3">
                <a
                  href={n.url}
                  target="_blank"
                  rel="noreferrer"
                  className="group flex items-start gap-2"
                >
                  <span className="flex-1 text-sm text-[var(--color-ink)] group-hover:text-[var(--color-accent-strong)]">
                    {n.title}
                  </span>
                  <ArrowSquareOut
                    size={14}
                    className="mt-0.5 shrink-0 text-[var(--color-ink-faint)] group-hover:text-[var(--color-accent-strong)]"
                  />
                </a>
                <div className="mt-1 text-xs text-[var(--color-ink-faint)]">
                  {n.source} · {n.time}
                </div>
              </li>
            ))}
          </ul>
        )}
      </Card>

      <Card>
        <CardHead title="投资者互动" desc="互动易问答" />
        {irm.length === 0 ? (
          <EmptyState label="暂无互动问答" />
        ) : (
          <ul className="divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)]">
            {irm.slice(0, 15).map((q, i) => (
              <li key={i} className="px-5 py-3">
                <p className="text-sm text-[var(--color-ink)]">
                  <span className="mr-1.5 font-semibold text-[var(--color-accent-strong)]">问</span>
                  {q.question}
                </p>
                {q.answer && (
                  <p className="mt-1.5 text-sm text-[var(--color-ink-soft)]">
                    <span className="mr-1.5 font-semibold text-[var(--color-down)]">答</span>
                    {q.answer}
                  </p>
                )}
                <div className="mt-1 text-xs text-[var(--color-ink-faint)]">{q.ask_time}</div>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </div>
  );
}
