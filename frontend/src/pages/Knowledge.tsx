import { useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import {
  ArrowClockwise,
  ArrowLeft,
  ArrowRight,
  Books,
  Buildings,
  ChartLineUp,
  Clock,
  MagnifyingGlass,
  Question,
  Sparkle,
  TextAa,
} from "@phosphor-icons/react";
import { api, ApiError } from "../api/client";
import Markdown from "../components/Markdown";
import IndustryChainMap from "../components/knowledge/IndustryChainMap";
import StockLink from "../components/StockLink";
import { ErrorBox, Loading, Pill } from "../components/ui";
import { useFetch } from "../lib/useFetch";
import { dirColor, fmtNum, fmtPct } from "../lib/format";
import { firstMentionBlocks } from "../lib/knowledgeMentions";
import {
  nodeCountOf,
  quoteMap,
  stockMentionsOf,
  termMentionsOf,
  topicSearchText,
} from "../knowledge/lookup";
import {
  findKnowledgeTopic,
  knowledgeBundle,
  type GroundedAnswer,
  type KnowledgeSnapshot,
  type KnowledgeTopic,
} from "../knowledge/types";

function formatDate(value: string) {
  if (!value) return "-";
  return new Intl.DateTimeFormat("zh-CN", { year: "numeric", month: "short", day: "numeric" }).format(
    new Date(`${value}T00:00:00`)
  );
}

export function KnowledgeCatalog() {
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("全部");

  const categories = useMemo(() => {
    const list = Array.from(new Set(knowledgeBundle.topics.map((topic) => topic.category)));
    return ["全部", ...list];
  }, []);

  const needle = query.trim().toLowerCase();

  const topics = useMemo(() => {
    return knowledgeBundle.topics.filter((topic) => {
      if (category !== "全部" && topic.category !== category) return false;
      if (!needle) return true;
      return topicSearchText(topic).includes(needle);
    });
  }, [category, needle]);

  const companyHits = useMemo(() => {
    if (!needle) return [];
    const seen = new Set<string>();
    const hits: Array<{ topic: KnowledgeTopic; code: string; name: string; highlight: string }> = [];
    for (const topic of knowledgeBundle.topics) {
      for (const company of topic.companies) {
        const key = `${topic.slug}-${company.code}`;
        if (seen.has(key)) continue;
        if (
          company.name.toLowerCase().includes(needle) ||
          company.code.includes(needle) ||
          company.highlight.toLowerCase().includes(needle)
        ) {
          seen.add(key);
          hits.push({ topic, code: company.code, name: company.name, highlight: company.highlight });
        }
      }
    }
    return hits.slice(0, 6);
  }, [needle]);

  const termHits = useMemo(() => {
    if (!needle) return [];
    return knowledgeBundle.topics
      .flatMap((topic) =>
        topic.glossary
          .filter((entry) =>
            [entry.term, entry.plain, entry.definition || ""].join(" ").toLowerCase().includes(needle)
          )
          .map((entry) => ({ topic, entry }))
      )
      .slice(0, 6);
  }, [needle]);

  const totalNodes = knowledgeBundle.topics.reduce((sum, topic) => sum + nodeCountOf(topic), 0);
  const uniqueCompanies = useMemo(() => {
    const codes = new Set<string>();
    for (const topic of knowledgeBundle.topics) {
      for (const company of topic.companies) codes.add(company.code);
    }
    return codes.size;
  }, []);

  return (
    <div className="space-y-8 pb-10">
      <section className="border-b border-[var(--color-line-soft)] pb-8">
        <div className="grid items-end gap-6 lg:grid-cols-[minmax(0,1fr)_minmax(320px,460px)]">
          <div>
            <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
              <Books size={18} /> 投资者行业科普
            </div>
            <h1 className="mt-3 text-3xl font-semibold leading-tight text-[var(--color-ink)] sm:text-4xl">
              行业知识库
            </h1>
            <p className="mt-3 max-w-[60ch] text-pretty text-sm leading-7 text-[var(--color-ink-soft)] sm:text-base">
              每篇文章 10 分钟讲清一个行业的底层逻辑、产业链上下游分工、核心跟踪指标与各环节龙头企业。
            </p>
          </div>

          <div>
            <label htmlFor="knowledge-search" className="text-sm font-medium text-[var(--color-ink-soft)]">
              搜索行业、龙头公司或专业术语
            </label>
            <div className="relative mt-2">
              <MagnifyingGlass
                size={18}
                className="pointer-events-none absolute left-4 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
              />
              <input
                id="knowledge-search"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="例如：半导体、HBM、紫金矿业、CXO、特高压"
                className="h-12 w-full rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-3 pl-12 pr-4 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-sm placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm"
              />
            </div>
            <div className="mt-5 grid grid-cols-3 gap-3 border-t border-[var(--color-line-soft)] pt-5">
              <CatalogStat value={knowledgeBundle.topics.length} label="行业专题" />
              <CatalogStat value={totalNodes} label="产业链环节" />
              <CatalogStat value={uniqueCompanies} label="A 股龙头" />
            </div>
          </div>
        </div>
      </section>

      <section aria-labelledby="topic-list-title">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
          <div>
            <h2 id="topic-list-title" className="text-2xl font-semibold text-[var(--color-ink)]">
              行业专题
            </h2>
            <p className="mt-1 text-xs text-[var(--color-ink-faint)]">
              按行业大类浏览，或直接搜索公司名和行话
            </p>
          </div>
          <div className="flex flex-wrap gap-2" role="group" aria-label="按行业分类筛选">
            {categories.map((item) => {
              const active = category === item;
              return (
                <button
                  key={item}
                  type="button"
                  onClick={() => setCategory(item)}
                  aria-pressed={active}
                  className={`rounded-full border px-3.5 py-1.5 text-xs font-medium transition-colors ${
                    active
                      ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
                      : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                  }`}
                >
                  {item}
                </button>
              );
            })}
          </div>
        </div>

        {(companyHits.length > 0 || termHits.length > 0) && (
          <div className="mt-5 grid gap-4 lg:grid-cols-2">
            {companyHits.length > 0 && (
              <div className="rounded-lg border border-[var(--color-accent)]/25 bg-[var(--color-surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
                  <Buildings size={15} /> 匹配的龙头企业
                </div>
                <div className="mt-3 space-y-2">
                  {companyHits.map((hit) => (
                    <div
                      key={`${hit.topic.slug}-${hit.code}`}
                      className="flex items-start justify-between gap-3 rounded-md border border-[var(--color-line-soft)] px-3 py-2"
                    >
                      <div className="min-w-0">
                        <StockLink
                          code={hit.code}
                          name={hit.name}
                          className="text-sm font-semibold text-[var(--color-ink)] hover:text-[var(--color-accent-strong)]"
                        >
                          {hit.name} <span className="tnum text-xs font-normal text-[var(--color-ink-faint)]">{hit.code}</span>
                        </StockLink>
                        <p className="mt-0.5 line-clamp-1 text-xs text-[var(--color-ink-soft)]">{hit.highlight}</p>
                      </div>
                      <Link
                        to={`/knowledge/${hit.topic.slug}#industry-chain`}
                        className="shrink-0 text-xs text-[var(--color-accent-strong)] hover:underline"
                      >
                        {hit.topic.title} →
                      </Link>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {termHits.length > 0 && (
              <div className="rounded-lg border border-[var(--color-accent)]/25 bg-[var(--color-surface)] p-4">
                <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
                  <TextAa size={15} /> 相关专业术语
                </div>
                <div className="mt-3 space-y-2">
                  {termHits.map(({ topic, entry }) => (
                    <Link
                      key={`${topic.slug}-${entry.term}`}
                      to={`/knowledge/${topic.slug}#glossary-list`}
                      className="group block rounded-md border border-[var(--color-line-soft)] px-3 py-2 transition-colors hover:border-[var(--color-accent)]/50"
                    >
                      <div className="flex items-center justify-between gap-3">
                        <span className="text-sm font-semibold text-[var(--color-ink)] group-hover:text-[var(--color-accent-strong)]">
                          {entry.term}
                        </span>
                        <span className="shrink-0 text-[11px] text-[var(--color-ink-faint)]">{topic.title}</span>
                      </div>
                      <p className="mt-0.5 line-clamp-2 text-xs leading-5 text-[var(--color-ink-soft)]">
                        {entry.plain}
                      </p>
                    </Link>
                  ))}
                </div>
              </div>
            )}
          </div>
        )}

        {topics.length > 0 ? (
          <div className="mt-5 grid gap-5 lg:grid-cols-2">
            {topics.map((topic) => (
              <TopicCard key={topic.slug} topic={topic} />
            ))}
          </div>
        ) : (
          <div className="mt-5 rounded-lg border border-dashed border-[var(--color-line)] px-6 py-12 text-center">
            <p className="text-sm text-[var(--color-ink-faint)]">没有找到匹配的行业文章，试试换个关键词或切换分类。</p>
            {(query || category !== "全部") && (
              <button
                type="button"
                onClick={() => {
                  setQuery("");
                  setCategory("全部");
                }}
                className="mt-4 rounded-lg border border-[var(--color-line)] px-4 py-2 text-xs font-medium text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)]"
              >
                重置筛选
              </button>
            )}
          </div>
        )}
      </section>
    </div>
  );
}

function CatalogStat({ value, label }: { value: string | number; label: string }) {
  return (
    <div>
      <div className="tnum text-lg font-semibold text-[var(--color-ink)]">{value}</div>
      <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">{label}</div>
    </div>
  );
}

function TopicCard({ topic }: { topic: KnowledgeTopic }) {
  const nodesCount = nodeCountOf(topic);
  return (
    <Link
      to={`/knowledge/${topic.slug}`}
      className="group flex flex-col rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)] p-5 shadow-[var(--shadow-card)] transition-colors duration-200 hover:border-[var(--color-accent)]/55 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[var(--color-accent)] sm:p-6"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <Pill tone="accent">{topic.category}</Pill>
          <span className="flex items-center gap-1 text-xs text-[var(--color-ink-faint)]">
            <Clock size={13} /> 约 {topic.reading_minutes} 分钟
          </span>
        </div>
        <span className="tnum text-xs text-[var(--color-ink-faint)]">
          {nodesCount} 环节 · {topic.companies.length} 家龙头
        </span>
      </div>

      <h3 className="mt-4 text-2xl font-semibold text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
        {topic.title}
      </h3>
      <p className="mt-2 text-pretty text-sm leading-7 text-[var(--color-ink-soft)]">{topic.subtitle}</p>

      <div className="mt-4 flex flex-wrap gap-1.5">
        {topic.companies.slice(0, 6).map((company) => (
          <span
            key={company.code}
            className="rounded border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/70 px-2 py-0.5 text-xs text-[var(--color-ink-soft)]"
          >
            {company.name}
          </span>
        ))}
        {topic.companies.length > 6 && (
          <span className="px-1 py-0.5 text-xs text-[var(--color-ink-faint)]">
            +{topic.companies.length - 6} 家
          </span>
        )}
      </div>

      <div className="mt-auto pt-5">
        <div className="flex items-center justify-between gap-4 border-t border-[var(--color-line-soft)] pt-4">
          <div className="flex flex-wrap gap-2">
            {topic.tags.slice(0, 3).map((tag) => (
              <span key={tag} className="text-xs text-[var(--color-ink-faint)]">
                #{tag}
              </span>
            ))}
          </div>
          <span className="flex shrink-0 items-center gap-1.5 text-sm font-medium text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
            开始阅读 <ArrowRight size={15} weight="bold" />
          </span>
        </div>
      </div>
    </Link>
  );
}

export function KnowledgeArticle() {
  const { slug } = useParams();
  const topic = findKnowledgeTopic(slug);
  const [searchParams] = useSearchParams();
  const snapshotState = useFetch<KnowledgeSnapshot>(
    topic ? `/api/knowledge/${topic.slug}/snapshot` : null,
    { staleTime: 30_000, persist: true }
  );
  const routeStateRef = useRef({ slug: slug || "", search: searchParams.toString() });
  routeStateRef.current = { slug: slug || "", search: searchParams.toString() };

  useEffect(() => {
    if (!slug) return;
    const mounted = routeStateRef.current;
    const key = `knowledge-scroll:${mounted.slug}:${mounted.search}`;
    const saved = Number(sessionStorage.getItem(key));
    if (Number.isFinite(saved) && saved > 0) requestAnimationFrame(() => window.scrollTo({ top: saved }));
    return () => {
      const current = routeStateRef.current;
      sessionStorage.setItem(`knowledge-scroll:${current.slug}:${current.search}`, String(window.scrollY));
    };
  }, [slug]);

  const mentionsByBlock = useMemo(() => {
    if (!topic) return { lead: undefined, sections: [] as Array<ReturnType<typeof stockMentionsOf> | undefined> };
    const stocks = stockMentionsOf(topic);
    const terms = termMentionsOf(topic);
    const allBodies = [...(topic.lead ? [topic.lead] : []), ...topic.sections.map((section) => section.body)];
    const owners = firstMentionBlocks(allBodies, terms);

    let offset = 0;
    const leadMentions = topic.lead
      ? [...stocks, ...terms.filter((term) => owners.get(term.key) === 0)]
      : undefined;
    if (topic.lead) offset = 1;

    const sectionMentions = topic.sections.map((_, index) => [
      ...stocks,
      ...terms.filter((term) => owners.get(term.key) === index + offset),
    ]);
    return { lead: leadMentions, sections: sectionMentions };
  }, [topic]);

  if (!topic) return <KnowledgeNotFound />;

  const snapshot = snapshotState.data;
  const industry = snapshot?.industry;
  const sectionMap = new Map(topic.sections.map((section) => [section.id, section.title]));

  const tocItems = [
    { id: "industry-chain", label: "产业链与各环节龙头", index: "图" },
    ...topic.sections.map((section, idx) => ({
      id: section.id,
      label: section.title,
      index: String(idx + 1).padStart(2, "0"),
    })),
    { id: "leader-quotes", label: "核心龙头实时行情", index: "行" },
    ...(topic.glossary.length > 0 ? [{ id: "glossary-list", label: "专业术语速查", index: "词" }] : []),
    { id: "ask-ai", label: "基于本文问 AI", index: "问" },
  ];

  return (
    <article className="relative pb-20">
      <div className="fixed left-0 right-0 top-16 z-30 h-0.5 bg-[var(--color-line-soft)] lg:left-[232px]" aria-hidden="true">
        <div className="knowledge-scroll-progress h-full origin-left bg-[var(--color-accent)]" />
      </div>

      <Link
        to="/knowledge"
        className="inline-flex items-center gap-2 text-sm text-[var(--color-ink-soft)] transition-colors hover:text-[var(--color-accent-strong)]"
      >
        <ArrowLeft size={16} weight="bold" /> 返回行业知识库
      </Link>

      <header className="mt-6 rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)] p-6 shadow-[var(--shadow-card)] sm:p-8">
        <div className="grid gap-8 xl:grid-cols-[minmax(0,1.2fr)_minmax(0,0.8fr)]">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <Pill tone="accent">{topic.category}</Pill>
              <span className="flex items-center gap-1 text-xs text-[var(--color-ink-faint)]">
                <Clock size={13} /> 约 {topic.reading_minutes} 分钟
              </span>
              <span className="text-xs text-[var(--color-ink-faint)]">更新于 {formatDate(topic.updated_at)}</span>
              {industry && (
                <Pill tone={(industry.change_pct ?? 0) >= 0 ? "up" : "down"}>
                  {industry.name} {fmtPct(industry.change_pct)}
                </Pill>
              )}
            </div>

            <h1 className="mt-4 text-balance text-3xl font-semibold leading-tight text-[var(--color-ink)] sm:text-4xl">
              {topic.title}
            </h1>
            <p className="mt-3 max-w-[58ch] text-pretty text-sm leading-7 text-[var(--color-ink-soft)] sm:text-base">
              {topic.subtitle}
            </p>

            <div className="mt-6 flex flex-wrap gap-2">
              <a
                href="#industry-chain"
                className="inline-flex items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-xs font-medium text-white transition-colors hover:bg-[color-mix(in_srgb,var(--color-accent)_88%,black)]"
              >
                看产业链与各环节龙头 <ArrowRight size={13} weight="bold" />
              </a>
              <a
                href="#leader-quotes"
                className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-line)] px-4 py-2 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)]"
              >
                <ChartLineUp size={14} /> 龙头实时行情（{topic.companies.length} 家）
              </a>
            </div>
          </div>

          <div className="min-w-0 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/60 p-5">
            <div className="text-xs font-semibold text-[var(--color-accent-strong)]">30 秒速览 · 核心看点</div>
            <ol className="mt-3 space-y-3">
              {topic.key_takeaways.map((point, index) => (
                <li key={point} className="flex gap-2.5 text-sm leading-6 text-[var(--color-ink-soft)]">
                  <span className="tnum mt-0.5 shrink-0 font-semibold text-[var(--color-accent-strong)]">
                    0{index + 1}
                  </span>
                  <span>{point}</span>
                </li>
              ))}
            </ol>
          </div>
        </div>
      </header>

      <details className="mt-6 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4 lg:hidden">
        <summary className="cursor-pointer text-sm font-semibold text-[var(--color-ink)]">
          展开文章目录 · {topic.sections.length} 章
        </summary>
        <nav className="mt-3 grid gap-1 border-l border-[var(--color-line)]" aria-label="移动端文章目录">
          {tocItems.map((item) => (
            <a
              key={item.id}
              href={`#${item.id}`}
              className="py-1.5 pl-4 text-sm text-[var(--color-ink-soft)] hover:text-[var(--color-accent-strong)]"
            >
              <span className="tnum mr-2 text-[10px] text-[var(--color-ink-faint)]">{item.index}</span>
              {item.label}
            </a>
          ))}
        </nav>
      </details>

      <div className="mx-auto mt-10 grid max-w-[82rem] items-start gap-10 lg:grid-cols-[15rem_minmax(0,1fr)] xl:gap-14">
        <aside className="hidden lg:sticky lg:top-24 lg:block" aria-label="文章目录">
          <div className="flex items-center justify-between text-xs font-medium text-[var(--color-ink-faint)]">
            <span>阅读导航</span>
            <span className="tnum">{topic.sections.length} 章</span>
          </div>
          <nav className="mt-3 space-y-1 border-l border-[var(--color-line)]">
            {tocItems.map((item) => (
              <a
                key={item.id}
                href={`#${item.id}`}
                className="block border-l border-transparent py-1.5 pl-3.5 text-sm text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)] hover:text-[var(--color-ink)]"
              >
                <span className="tnum mr-2 text-[10px] text-[var(--color-ink-faint)]">{item.index}</span>
                {item.label}
              </a>
            ))}
          </nav>
        </aside>

        <div className="min-w-0 space-y-14">
          <IndustryChainMap topic={topic} snapshot={snapshot} />

          <div className="border-t border-[var(--color-line)] pt-12">
            {topic.lead && (
              <div className="knowledge-prose mb-12 rounded-lg border-l-2 border-[var(--color-accent)] bg-[var(--color-surface)] px-5 py-4">
                <Markdown variant="article" mentions={mentionsByBlock.lead} glossary={topic.glossary}>
                  {topic.lead}
                </Markdown>
              </div>
            )}

            <div className="space-y-14">
              {topic.sections.map((section, index) => (
                <section
                  id={section.id}
                  key={section.id}
                  className="scroll-mt-24 border-t border-[var(--color-line-soft)] pt-10 first:border-t-0 first:pt-0"
                >
                  <div className="tnum text-xs font-medium text-[var(--color-accent-strong)]">
                    第 {String(index + 1).padStart(2, "0")} 节
                  </div>
                  <h2 className="mt-1.5 text-balance text-2xl font-semibold text-[var(--color-ink)] sm:text-3xl">
                    {section.title}
                  </h2>
                  <div className="knowledge-prose mt-6">
                    <Markdown
                      variant="article"
                      mentions={mentionsByBlock.sections[index]}
                      glossary={topic.glossary}
                    >
                      {section.body}
                    </Markdown>
                  </div>
                </section>
              ))}
            </div>
          </div>

          <LeaderQuotePanel topic={topic} state={snapshotState} />

          {topic.glossary.length > 0 && <GlossarySection topic={topic} />}

          <AskPanel topic={topic} sectionMap={sectionMap} />

          <footer className="border-t border-[var(--color-line)] pt-6 text-xs leading-6 text-[var(--color-ink-faint)]">
            <p>以上内容仅作行业科普与产业链梳理，不构成任何投资建议。点击任意 A 股龙头可随时查看最新行情与基本面。</p>
          </footer>
        </div>
      </div>
    </article>
  );
}

function LeaderQuotePanel({
  topic,
  state,
}: {
  topic: KnowledgeTopic;
  state: ReturnType<typeof useFetch<KnowledgeSnapshot>>;
}) {
  const { data, loading, refreshing, error, reload } = state;
  const [refreshMessage, setRefreshMessage] = useState("");
  const quotes = quoteMap(data);

  async function refresh() {
    if (refreshing) return;
    setRefreshMessage("");
    const previousAsOf = data?.as_of;
    const next = await reload();
    if (!next) setRefreshMessage("刷新失败，已保留当前数据");
    else if (previousAsOf && next.as_of === previousAsOf) setRefreshMessage("当前已是最新");
    else setRefreshMessage("行情已更新");
  }

  return (
    <section
      id="leader-quotes"
      aria-labelledby="leader-quotes-title"
      className="scroll-mt-24 overflow-hidden rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)]"
    >
      <div className="flex flex-wrap items-end justify-between gap-4 border-b border-[var(--color-line)] px-5 py-5 sm:px-6">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
            <ChartLineUp size={16} /> 实时行情联动
          </div>
          <h2 id="leader-quotes-title" className="mt-1.5 text-xl font-semibold text-[var(--color-ink)] sm:text-2xl">
            行业板块与核心龙头行情
          </h2>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          {data?.as_of && (
            <span className="tnum text-xs text-[var(--color-ink-faint)]">
              更新 {new Date(data.as_of).toLocaleString("zh-CN")}
            </span>
          )}
          <button
            type="button"
            onClick={refresh}
            disabled={refreshing || loading}
            className="inline-flex items-center gap-1.5 rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] hover:border-[var(--color-accent)] hover:text-[var(--color-accent-strong)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            <ArrowClockwise size={14} className={refreshing ? "animate-spin" : ""} />
            {refreshing ? "正在更新" : "刷新行情"}
          </button>
        </div>
      </div>

      {loading && !data && <Loading label="正在获取行业与龙头实时行情" />}
      {error && !data && (
        <div className="p-5 sm:p-6">
          <ErrorBox message={`${error}。科普正文不受影响。`} />
        </div>
      )}

      {data && (
        <div className="p-5 sm:p-6">
          {(refreshing || refreshMessage || error) && (
            <p className={`mb-4 text-xs ${error ? "text-[var(--color-gold)]" : "text-[var(--color-ink-faint)]"}`}>
              {refreshing ? "正在后台更新，当前数据继续可用" : refreshMessage || `${error}，已保留上一次数据`}
            </p>
          )}

          {data.industry && (
            <div className="mb-6 grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] rounded-lg border border-[var(--color-line-soft)] sm:grid-cols-4 sm:divide-y-0">
              <div className="p-3.5">
                <div className="text-xs text-[var(--color-ink-faint)]">{data.industry.name}</div>
                <div className={`tnum mt-1.5 text-lg font-semibold ${dirColor(data.industry.change_pct ?? 0)}`}>
                  {fmtPct(data.industry.change_pct)}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--color-ink-faint)]">板块当日涨跌</div>
              </div>
              <div className="p-3.5">
                <div className="text-xs text-[var(--color-ink-faint)]">上涨 / 下跌</div>
                <div className="tnum mt-1.5 text-lg font-semibold text-[var(--color-ink)]">
                  {data.industry.up_count ?? "-"} / {data.industry.down_count ?? "-"}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--color-ink-faint)]">{data.industry.source}</div>
              </div>
              <div className="p-3.5">
                <div className="text-xs text-[var(--color-ink-faint)]">当日领涨</div>
                <div className="mt-1.5 truncate text-lg font-semibold text-[var(--color-ink)]">
                  {data.industry.leader || "-"}
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--color-ink-faint)]">板块领涨股</div>
              </div>
              <div className="p-3.5">
                <div className="text-xs text-[var(--color-ink-faint)]">收录龙头</div>
                <div className="tnum mt-1.5 text-lg font-semibold text-[var(--color-ink)]">
                  {topic.companies.length} 家
                </div>
                <div className="mt-0.5 text-[11px] text-[var(--color-ink-faint)]">点击行内公司看详情</div>
              </div>
            </div>
          )}

          <div className="overflow-x-auto">
            <table className="w-full min-w-[38rem] text-sm">
              <thead className="border-b border-[var(--color-line-soft)] text-left text-xs text-[var(--color-ink-faint)]">
                <tr>
                  <th className="pb-3 font-medium">公司</th>
                  <th className="pb-3 font-medium">所属环节</th>
                  <th className="pb-3 text-right font-medium">现价</th>
                  <th className="pb-3 text-right font-medium">今日涨跌</th>
                  <th className="pb-3 text-right font-medium">总市值</th>
                  <th className="pb-3 text-right font-medium">成交额</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[var(--color-line-soft)]">
                {topic.companies.map((company) => {
                  const quote = quotes.get(company.code);
                  return (
                    <tr key={company.code}>
                      <td className="py-3 pr-3">
                        <StockLink
                          code={company.code}
                          name={company.name}
                          className="font-medium text-[var(--color-ink)] hover:text-[var(--color-accent-strong)]"
                        >
                          {company.name}{" "}
                          <span className="tnum text-xs font-normal text-[var(--color-ink-faint)]">
                            {company.code}
                          </span>
                        </StockLink>
                      </td>
                      <td className="py-3 pr-3 text-xs text-[var(--color-ink-soft)]">
                        {company.node_names.join(" / ")}
                      </td>
                      <td className="tnum py-3 text-right text-[var(--color-ink-soft)]">
                        {quote ? fmtNum(quote.price) : "-"}
                      </td>
                      <td className={`tnum py-3 text-right font-medium ${dirColor(quote?.change_pct ?? 0)}`}>
                        {quote ? fmtPct(quote.change_pct) : "-"}
                      </td>
                      <td className="tnum py-3 text-right text-[var(--color-ink-soft)]">
                        {quote?.mcap_yi == null ? "-" : `${fmtNum(quote.mcap_yi, 0)}亿`}
                      </td>
                      <td className="tnum py-3 text-right text-[var(--color-ink-soft)]">
                        {quote?.amount_wan == null
                          ? "-"
                          : quote.amount_wan >= 10000
                            ? `${fmtNum(quote.amount_wan / 10000)}亿`
                            : `${fmtNum(quote.amount_wan, 0)}万`}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>

          {data.warnings.length > 0 && (
            <div className="mt-4 space-y-1 text-xs text-[var(--color-gold)]">
              {data.warnings.map((warning) => (
                <p key={warning}>· {warning}</p>
              ))}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function GlossarySection({ topic }: { topic: KnowledgeTopic }) {
  return (
    <section
      id="glossary-list"
      aria-labelledby="glossary-list-title"
      className="scroll-mt-24 rounded-xl border border-[var(--color-line)] bg-[var(--color-surface)] p-5 sm:p-6"
    >
      <details open>
        <summary className="flex cursor-pointer list-none items-center justify-between gap-4">
          <div>
            <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
              <TextAa size={15} /> 专业术语速查
            </div>
            <h2 id="glossary-list-title" className="mt-1 text-xl font-semibold text-[var(--color-ink)]">
              读懂{topic.title}必知行话
            </h2>
          </div>
          <span className="tnum text-xs text-[var(--color-ink-faint)]">{topic.glossary.length} 个词条</span>
        </summary>

        <dl className="mt-5 grid gap-3 sm:grid-cols-2">
          {topic.glossary.map((entry) => (
            <div
              key={entry.term}
              className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/45 p-3.5"
            >
              <dt className="text-sm font-semibold text-[var(--color-ink)]">{entry.term}</dt>
              <dd className="mt-1.5 text-xs leading-6 text-[var(--color-ink-soft)]">{entry.plain}</dd>
              {entry.definition && (
                <dd className="mt-1 text-[11px] leading-5 text-[var(--color-ink-faint)]">{entry.definition}</dd>
              )}
            </div>
          ))}
        </dl>
      </details>
    </section>
  );
}

function AskPanel({ topic, sectionMap }: { topic: KnowledgeTopic; sectionMap: Map<string, string> }) {
  const [question, setQuestion] = useState("");
  const [loading, setLoading] = useState(false);
  const [answer, setAnswer] = useState<GroundedAnswer | null>(null);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const value = question.trim();
    if (value.length < 2) return;
    setLoading(true);
    setAnswer(null);
    try {
      setAnswer(await api.post<GroundedAnswer>(`/api/knowledge/${topic.slug}/ask`, { question: value }));
    } catch (error) {
      setAnswer({
        ok: false,
        error: error instanceof ApiError ? error.message : "提问失败",
        generated_at: new Date().toISOString(),
      });
    } finally {
      setLoading(false);
    }
  }

  return (
    <section
      id="ask-ai"
      aria-labelledby="ask-title"
      className="scroll-mt-24 grid gap-6 rounded-xl border border-[var(--color-line)] bg-[var(--color-surface2)]/60 p-5 sm:p-6 lg:grid-cols-[0.72fr_1.28fr]"
    >
      <div>
        <div className="flex items-center gap-2 text-xs font-medium text-[var(--color-accent-strong)]">
          <Question size={16} /> 智能伴读
        </div>
        <h2 id="ask-title" className="mt-1.5 text-xl font-semibold text-[var(--color-ink)]">
          哪里没看懂，直接问
        </h2>
        <p className="mt-2 text-xs leading-6 text-[var(--color-ink-soft)]">
          优先基于本文的行业知识与产业链龙头资料回答；超出文章范围时会标记为“扩展生成”。
        </p>
      </div>

      <div className="min-w-0">
        <form onSubmit={submit} className="flex flex-col gap-3 sm:flex-row">
          <label htmlFor="knowledge-question" className="sr-only">
            关于{topic.title}的问题
          </label>
          <input
            id="knowledge-question"
            maxLength={500}
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
            placeholder={`例如：${topic.title}产业链里哪个环节壁垒最高？`}
            className="min-w-0 flex-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-4 py-2.5 text-sm text-[var(--color-ink)] outline-none placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]"
          />
          <button
            type="submit"
            disabled={loading || question.trim().length < 2}
            className="inline-flex shrink-0 items-center justify-center gap-2 rounded-lg bg-[var(--color-accent)] px-5 py-2.5 text-sm font-medium text-white transition-transform active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-45"
          >
            <Sparkle size={15} weight="fill" />
            {loading ? "思考中" : "基于本文回答"}
          </button>
        </form>

        {answer && (
          <div className="mt-4 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4">
            {answer.ok && answer.answer ? (
              <>
                <div className="mb-3 flex flex-wrap items-center gap-2">
                  <Pill tone={answer.grounding === "knowledge" ? "accent" : "gold"}>
                    {answer.grounding === "knowledge" ? "基于本文内容" : "扩展生成"}
                  </Pill>
                  {answer.section_ids?.map((id) => (
                    <a key={id} href={`#${id}`} className="text-xs text-[var(--color-accent-strong)] hover:underline">
                      参考：{sectionMap.get(id) || id}
                    </a>
                  ))}
                </div>
                <Markdown>{answer.answer}</Markdown>
              </>
            ) : (
              <ErrorBox message={answer.error || "暂时无法回答"} />
            )}
          </div>
        )}
      </div>
    </section>
  );
}

function KnowledgeNotFound() {
  return (
    <div className="mx-auto max-w-2xl py-24 text-center">
      <div className="mx-auto grid h-14 w-14 place-items-center rounded-lg bg-[var(--color-surface2)] text-[var(--color-accent-strong)]">
        <Books size={28} />
      </div>
      <h1 className="mt-6 text-3xl font-semibold text-[var(--color-ink)]">这个行业专题还没有收录</h1>
      <p className="mt-3 text-sm leading-7 text-[var(--color-ink-soft)]">
        返回行业知识库浏览已发布的行业科普与各环节龙头梳理。
      </p>
      <Link
        to="/knowledge"
        className="mt-7 inline-flex items-center gap-2 rounded-lg bg-[var(--color-accent)] px-5 py-3 text-sm font-medium text-white"
      >
        <ArrowLeft size={15} /> 返回行业知识库
      </Link>
    </div>
  );
}
