import rawBundle from "../generated/knowledge/index.json";

export interface KnowledgeBoard {
  name: string;
  code?: string;
}

export interface ChainLeader {
  code: string;
  name: string;
  highlight: string;
}

export interface ChainNode {
  id: string;
  name: string;
  summary: string;
  key_logic: string;
  leaders: ChainLeader[];
  global_leaders: string[];
}

export interface ChainStage {
  id: string;
  stage: string;
  title: string;
  nodes: ChainNode[];
}

export interface KnowledgeCompany {
  code: string;
  name: string;
  highlight: string;
  stage_names: string[];
  node_names: string[];
  node_ids: string[];
}

export interface GlossaryEntry {
  term: string;
  plain: string;
  definition?: string;
}

export interface KnowledgeSection {
  id: string;
  title: string;
  body: string;
}

export interface KnowledgeTopic {
  template_version: number;
  slug: string;
  title: string;
  subtitle: string;
  category: string;
  tags: string[];
  reading_minutes: number;
  updated_at: string;
  key_takeaways: string[];
  board: KnowledgeBoard;
  chain: ChainStage[];
  companies: KnowledgeCompany[];
  glossary: GlossaryEntry[];
  lead: string;
  sections: KnowledgeSection[];
}

export interface KnowledgeBundle {
  generated_at: string;
  topics: KnowledgeTopic[];
}

export interface KnowledgeIndustryQuote {
  name: string;
  code: string;
  change_pct: number | null;
  change_5d_pct?: number | null;
  up_count: number | null;
  down_count: number | null;
  leader: string;
  source: string;
}

export interface KnowledgeCompanyQuote {
  code: string;
  name: string;
  price: number | null;
  change_pct: number | null;
  pe_ttm: number | null;
  mcap_yi: number | null;
  amount_wan?: number | null;
  quote_time: string;
  source: string;
}

export interface KnowledgeSnapshot {
  ok: boolean;
  slug: string;
  as_of: string;
  industry: KnowledgeIndustryQuote | null;
  companies: KnowledgeCompanyQuote[];
  warnings: string[];
}

export interface GroundedAnswer {
  ok: boolean;
  answer?: string;
  error?: string;
  grounding?: "knowledge" | "extended";
  section_ids?: string[];
  generated_at: string;
}

export const knowledgeBundle = rawBundle as KnowledgeBundle;

export function findKnowledgeTopic(slug: string | undefined): KnowledgeTopic | undefined {
  return knowledgeBundle.topics.find((topic) => topic.slug === slug);
}
