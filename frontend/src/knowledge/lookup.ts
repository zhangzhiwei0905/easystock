import type { MentionEntry } from "../lib/knowledgeMentions";
import type { KnowledgeCompanyQuote, KnowledgeSnapshot, KnowledgeTopic } from "./types";

/** 把行情快照里的个股数组转成按代码索引的字典。 */
export function quoteMap(snapshot: KnowledgeSnapshot | null): Map<string, KnowledgeCompanyQuote> {
  return new Map((snapshot?.companies || []).map((quote) => [quote.code, quote]));
}

/** 统计单篇专题覆盖的产业链细分环节总数。 */
export function nodeCountOf(topic: KnowledgeTopic): number {
  return topic.chain.reduce((sum, stage) => sum + stage.nodes.length, 0);
}

/** 生成用于正文联想的 A 股公司词条列表。 */
export function stockMentionsOf(topic: KnowledgeTopic): MentionEntry[] {
  const seen = new Set<string>();
  const result: MentionEntry[] = [];
  for (const company of topic.companies) {
    if (!company.name || !company.code || seen.has(company.name)) continue;
    seen.add(company.name);
    result.push({ key: company.name, kind: "stock", code: company.code });
  }
  return result;
}

/** 生成用于正文联想的术语词条列表。 */
export function termMentionsOf(topic: KnowledgeTopic): MentionEntry[] {
  return topic.glossary.map((entry) => ({ key: entry.term, kind: "term" as const }));
}

/** 拼接单篇专题的可搜索文本，覆盖标题、标签、环节、龙头与术语。 */
export function topicSearchText(topic: KnowledgeTopic): string {
  return [
    topic.title,
    topic.subtitle,
    topic.category,
    topic.board.name,
    ...topic.tags,
    ...topic.key_takeaways,
    ...topic.chain.flatMap((stage) => [
      stage.stage,
      stage.title,
      ...stage.nodes.flatMap((node) => [
        node.name,
        node.summary,
        node.key_logic,
        ...node.global_leaders,
        ...node.leaders.flatMap((leader) => [leader.name, leader.code, leader.highlight]),
      ]),
    ]),
    ...topic.glossary.flatMap((entry) => [entry.term, entry.plain, entry.definition || ""]),
    ...topic.sections.map((section) => section.title),
  ]
    .join(" ")
    .toLowerCase();
}
