import { useState } from "react";
import { ArrowDown, Buildings, Crown, GlobeHemisphereEast, Lightbulb } from "@phosphor-icons/react";
import StockLink from "../StockLink";
import { Pill, Tabs } from "../ui";
import { dirColor, fmtPct } from "../../lib/format";
import { nodeCountOf, quoteMap } from "../../knowledge/lookup";
import type {
  ChainLeader,
  ChainNode,
  ChainStage,
  KnowledgeCompanyQuote,
  KnowledgeSnapshot,
  KnowledgeTopic,
} from "../../knowledge/types";

type ViewMode = "map" | "table";
type Quotes = Map<string, KnowledgeCompanyQuote>;

const VIEW_TABS = [
  { key: "map", label: "产业链图谱" },
  { key: "table", label: "龙头速查表" },
];

/** 阶段徽标色调：按上中下游依次区分，保持清爽克制。 */
function stageTone(index: number): "accent" | "gold" | "default" {
  if (index === 0) return "accent";
  if (index === 1) return "gold";
  return "default";
}

function LeaderCardItem({ leader, quotes }: { leader: ChainLeader; quotes: Quotes }) {
  const quote = quotes.get(leader.code);
  return (
    <StockLink
      code={leader.code}
      name={leader.name}
      className="group block rounded-md border border-[var(--color-line)] bg-[var(--color-surface2)]/60 px-3 py-2.5 transition-colors hover:border-[var(--color-accent)]/60 hover:bg-[var(--color-surface2)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
    >
      <div className="flex flex-wrap items-baseline justify-between gap-x-2 gap-y-1">
        <div className="flex min-w-0 items-baseline gap-1.5">
          <span className="text-sm font-semibold text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
            {leader.name}
          </span>
          <span className="tnum text-[11px] text-[var(--color-ink-faint)]">{leader.code}</span>
        </div>
        {quote?.change_pct != null && (
          <span className={`tnum text-xs font-medium ${dirColor(quote.change_pct)}`}>
            {fmtPct(quote.change_pct)}
          </span>
        )}
      </div>
      <p className="mt-1 text-xs leading-5 text-[var(--color-ink-soft)]">{leader.highlight}</p>
    </StockLink>
  );
}

function NodeCard({ node, quotes }: { node: ChainNode; quotes: Quotes }) {
  return (
    <div className="flex min-w-0 flex-col rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4 sm:p-5">
      <div className="flex items-start justify-between gap-3">
        <h4 className="text-base font-semibold text-[var(--color-ink)]">{node.name}</h4>
        {node.leaders.length > 0 && (
          <span className="tnum shrink-0 text-[11px] text-[var(--color-ink-faint)]">
            {node.leaders.length} 家 A 股龙头
          </span>
        )}
      </div>
      <p className="mt-2 text-sm leading-6 text-[var(--color-ink-soft)]">{node.summary}</p>

      <div className="mt-3 flex items-start gap-2 rounded-md bg-[var(--color-surface2)]/70 px-3 py-2 text-xs leading-5 text-[var(--color-ink-soft)]">
        <Lightbulb size={15} className="mt-0.5 shrink-0 text-[var(--color-gold)]" weight="duotone" />
        <span>{node.key_logic}</span>
      </div>

      {node.leaders.length > 0 ? (
        <div className="mt-4">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--color-ink-faint)]">
            <Buildings size={13} /> A 股核心龙头（点击看行情）
          </div>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {node.leaders.map((leader) => (
              <LeaderCardItem key={leader.code} leader={leader} quotes={quotes} />
            ))}
          </div>
        </div>
      ) : (
        <p className="mt-4 text-xs text-[var(--color-ink-faint)]">该环节以需求拉动为主，核心观察上游供需变化。</p>
      )}

      {node.global_leaders.length > 0 && (
        <div className="mt-4 border-t border-[var(--color-line-soft)] pt-3">
          <div className="flex items-center gap-1.5 text-[11px] font-medium text-[var(--color-ink-faint)]">
            <GlobeHemisphereEast size={13} /> 全球对标
          </div>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            {node.global_leaders.map((name) => (
              <span
                key={name}
                className="rounded border border-[var(--color-line-soft)] px-2 py-0.5 text-xs text-[var(--color-ink-soft)]"
              >
                {name}
              </span>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function StageFlowView({ chain, quotes }: { chain: ChainStage[]; quotes: Quotes }) {
  return (
    <div className="mt-6 space-y-5">
      {chain.map((stage, stageIndex) => (
        <div key={stage.id}>
          <div className="rounded-xl border border-[var(--color-line)] bg-[var(--color-surface2)]/35 p-4 sm:p-5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex flex-wrap items-center gap-2.5">
                <Pill tone={stageTone(stageIndex)}>{stage.stage}</Pill>
                <h3 className="text-base font-semibold text-[var(--color-ink)] sm:text-lg">{stage.title}</h3>
              </div>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{stage.nodes.length} 个环节</span>
            </div>

            <div className="mt-4 grid gap-4 xl:grid-cols-2">
              {stage.nodes.map((node) => (
                <NodeCard key={node.id} node={node} quotes={quotes} />
              ))}
            </div>
          </div>

          {stageIndex < chain.length - 1 && (
            <div className="my-2 flex justify-center text-[var(--color-ink-faint)]" aria-hidden="true">
              <ArrowDown size={18} />
            </div>
          )}
        </div>
      ))}
    </div>
  );
}

function LeaderTableView({ chain, quotes }: { chain: ChainStage[]; quotes: Quotes }) {
  const rows = chain.flatMap((stage) => stage.nodes.map((node) => ({ stage, node })));
  return (
    <div className="mt-6">
      <div className="hidden overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-card)] md:block">
        <table className="w-full table-fixed border-collapse text-left">
          <colgroup>
            <col style={{ width: "24%" }} />
            <col style={{ width: "50%" }} />
            <col style={{ width: "26%" }} />
          </colgroup>
          <thead>
            <tr className="border-b border-[var(--color-line)] text-xs font-medium text-[var(--color-ink-faint)]">
              <th scope="col" className="px-4 py-3">产业链环节</th>
              <th scope="col" className="px-4 py-3">A 股核心龙头与亮点</th>
              <th scope="col" className="px-4 py-3">全球对标</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[var(--color-line-soft)]">
            {rows.map(({ stage, node }) => (
              <tr key={node.id} className="align-top">
                <th scope="row" className="px-4 py-4 font-normal">
                  <div className="text-[11px] font-medium text-[var(--color-accent-strong)]">{stage.stage}</div>
                  <div className="mt-1 text-sm font-semibold text-[var(--color-ink)]">{node.name}</div>
                  <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{node.summary}</p>
                </th>
                <td className="px-4 py-4">
                  {node.leaders.length > 0 ? (
                    <ul className="space-y-2">
                      {node.leaders.map((leader) => {
                        const quote = quotes.get(leader.code);
                        return (
                          <li key={leader.code} className="text-xs leading-5">
                            <StockLink
                              code={leader.code}
                              name={leader.name}
                              className="inline-flex flex-wrap items-baseline gap-1.5 font-semibold text-[var(--color-ink)] hover:text-[var(--color-accent-strong)]"
                            >
                              <span>{leader.name}</span>
                              <span className="tnum font-normal text-[var(--color-ink-faint)]">{leader.code}</span>
                              {quote?.change_pct != null && (
                                <span className={`tnum font-medium ${dirColor(quote.change_pct)}`}>
                                  {fmtPct(quote.change_pct)}
                                </span>
                              )}
                            </StockLink>
                            <span className="ml-1.5 text-[var(--color-ink-soft)]">— {leader.highlight}</span>
                          </li>
                        );
                      })}
                    </ul>
                  ) : (
                    <span className="text-xs text-[var(--color-ink-faint)]">需求侧环节</span>
                  )}
                </td>
                <td className="px-4 py-4">
                  {node.global_leaders.length > 0 ? (
                    <ul className="space-y-1 text-xs leading-5 text-[var(--color-ink-soft)]">
                      {node.global_leaders.map((name) => (
                        <li key={name}>· {name}</li>
                      ))}
                    </ul>
                  ) : (
                    <span className="text-xs text-[var(--color-ink-faint)]">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <ul className="space-y-3 md:hidden">
        {rows.map(({ stage, node }) => (
          <li
            key={node.id}
            className="rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-4 shadow-[var(--shadow-card)]"
          >
            <div className="text-[11px] font-medium text-[var(--color-accent-strong)]">{stage.stage}</div>
            <h4 className="mt-1 text-base font-semibold text-[var(--color-ink)]">{node.name}</h4>
            <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{node.summary}</p>
            {node.leaders.length > 0 && (
              <div className="mt-3 space-y-2">
                {node.leaders.map((leader) => (
                  <LeaderCardItem key={leader.code} leader={leader} quotes={quotes} />
                ))}
              </div>
            )}
            {node.global_leaders.length > 0 && (
              <div className="mt-3 border-t border-[var(--color-line-soft)] pt-2.5 text-xs text-[var(--color-ink-soft)]">
                <span className="text-[var(--color-ink-faint)]">全球对标：</span>
                {node.global_leaders.join("、")}
              </div>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** 产业链全景与各环节龙头组件：支持图谱视图与速查表一键切换。 */
export default function IndustryChainMap({
  topic,
  snapshot,
}: {
  topic: KnowledgeTopic;
  snapshot: KnowledgeSnapshot | null;
}) {
  const [view, setView] = useState<ViewMode>("map");
  const quotes = quoteMap(snapshot);
  const totalNodes = nodeCountOf(topic);

  return (
    <section id="industry-chain" aria-labelledby="industry-chain-title" className="scroll-mt-24">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <div className="flex items-center gap-2 text-xs font-semibold text-[var(--color-accent-strong)]">
            <Crown size={16} weight="duotone" /> 产业链与各环节龙头
          </div>
          <h2 id="industry-chain-title" className="mt-2 text-2xl font-semibold text-[var(--color-ink)] sm:text-3xl">
            一图看懂上下游分工与龙头公司
          </h2>
          <p className="mt-2 text-sm leading-6 text-[var(--color-ink-soft)]">
            覆盖 {topic.chain.length} 个阶段、{totalNodes} 个核心环节、{topic.companies.length} 家 A 股代表龙头，点击公司即可侧滑查看行情。
          </p>
        </div>
        <div className="shrink-0">
          <Tabs
            tabs={VIEW_TABS}
            active={view}
            onChange={(key) => setView(key as ViewMode)}
            wrap
            label="产业链展示方式"
          />
        </div>
      </div>

      {view === "map" ? (
        <StageFlowView chain={topic.chain} quotes={quotes} />
      ) : (
        <LeaderTableView chain={topic.chain} quotes={quotes} />
      )}
    </section>
  );
}
