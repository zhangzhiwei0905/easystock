import type { Root } from "mdast";

/** 正文联想的词条：A 股公司名（带代码）或术语。 */
export interface MentionEntry {
  key: string;
  kind: "stock" | "term";
  code?: string;
}

/** 切分结果：纯文本片段，或命中词条的一段。 */
export type MentionSegment = string | { entry: MentionEntry; text: string };

/**
 * 联想链接的内部地址。以 `#` 开头是为了通过 react-markdown 默认的地址清洗
 * （它只放行 http、https、mailto 等协议和不含协议的相对地址）。
 */
const MENTION_PREFIX = "#mention/";
const STOCK_URL = `${MENTION_PREFIX}stock/`;
const TERM_URL = `${MENTION_PREFIX}term/`;

/** 只由英文字母组成的词条（Fabless、EDA）：不区分大小写，且两侧不能再接字母或数字。 */
const LATIN_KEY = /^[A-Za-z]+$/;
const WORD_CHAR = /[A-Za-z0-9]/;

/** 这些节点里的文字不联想：标题、代码、已有的链接、图片和原始 HTML。 */
const SKIPPED_TYPES = new Set(["code", "inlineCode", "link", "linkReference", "html", "image"]);

type ParsedMention = { kind: "stock"; code: string } | { kind: "term"; key: string };

/** 命中词条的片段。 */
interface MentionMatch {
  entry: MentionEntry;
  text: string;
}

function isMatch(segment: MentionSegment): segment is MentionMatch {
  return typeof segment !== "string";
}

function isWordChar(text: string, index: number): boolean {
  if (index < 0 || index >= text.length) return false;
  return WORD_CHAR.test(text[index]);
}

/** 英文字母的码点与它另一个大小写相差 32；其余字符只接受完全相等。 */
function letterEqualsIgnoreCase(a: number, b: number): boolean {
  if (a === b) return true;
  const letter = (code: number) => (code >= 65 && code <= 90) || (code >= 97 && code <= 122);
  return Math.abs(a - b) === 32 && letter(a) && letter(b);
}

function startsWithIgnoreCase(text: string, index: number, key: string): boolean {
  if (index + key.length > text.length) return false;
  for (let offset = 0; offset < key.length; offset++) {
    if (!letterEqualsIgnoreCase(text.charCodeAt(index + offset), key.charCodeAt(offset))) return false;
  }
  return true;
}

function sortByLengthDesc(entries: MentionEntry[]): MentionEntry[] {
  return entries.filter((entry) => entry.key.length > 0).sort((a, b) => b.key.length - a.key.length);
}

/** 在 index 处按“最长词条优先”找一个命中；没有就返回 undefined。 */
function matchAt(text: string, index: number, entries: MentionEntry[]): MentionEntry | undefined {
  for (const entry of entries) {
    const latin = LATIN_KEY.test(entry.key);
    if (latin ? !startsWithIgnoreCase(text, index, entry.key) : !text.startsWith(entry.key, index)) continue;
    // 英文词条夹在更长的单词里不算，否则 EDA 会在 pedal 里命中
    if (latin && (isWordChar(text, index - 1) || isWordChar(text, index + entry.key.length))) continue;
    return entry;
  }
  return undefined;
}

/**
 * 纯函数：从左到右扫描，每个位置优先匹配最长的词条，命中的区间不再参与后续匹配。
 * 没有命中返回 `[text]`，空文本返回 `[]`。
 */
export function splitByMentions(text: string, entries: MentionEntry[]): MentionSegment[] {
  if (!text) return [];
  const sorted = sortByLengthDesc(entries);
  const segments: MentionSegment[] = [];
  let cursor = 0;
  let index = 0;
  while (index < text.length) {
    const entry = matchAt(text, index, sorted);
    if (!entry) {
      index += 1;
      continue;
    }
    if (index > cursor) segments.push(text.slice(cursor, index));
    segments.push({ entry, text: text.slice(index, index + entry.key.length) });
    index += entry.key.length;
    cursor = index;
  }
  if (cursor < text.length) segments.push(text.slice(cursor));
  return segments;
}

/** 识别联想链接的内部地址；其余地址返回 null。 */
export function parseMentionUrl(url: string | undefined): ParsedMention | null {
  if (!url?.startsWith(MENTION_PREFIX)) return null;
  const [kind, raw = ""] = url.slice(MENTION_PREFIX.length).split("/");
  if (kind === "stock" && /^[A-Za-z0-9]+$/.test(raw)) return { kind, code: raw };
  if (kind === "term" && raw) {
    try {
      const key = decodeURIComponent(raw);
      if (key) return { kind, key };
    } catch {
      // 不是合法的百分号编码，当作普通地址
    }
  }
  return null;
}

/**
 * 一章会切成多个 Markdown 块分别渲染，而联想插件只看得到单个块。
 * 术语又只在本章第一次出现处标注，所以先按块顺序定下每个术语归属的块：
 * 返回“术语 → 第一个在正文里出现它的块下标”，不出现的术语不在结果里。
 * 标题、代码和链接文字里的出现不算，与插件跳过的范围保持一致。
 */
export function firstMentionBlocks(bodies: string[], entries: MentionEntry[]): Map<string, number> {
  const texts = bodies.map(proseText);
  const owners = new Map<string, number>();
  for (const entry of entries) {
    const index = texts.findIndex((text) => splitByMentions(text, [entry]).some(isMatch));
    if (index >= 0) owners.set(entry.key, index);
  }
  return owners;
}

/** 去掉标题、代码、链接文字等不参与联想的部分，只留可读的正文。 */
function proseText(body: string): string {
  return body
    .replace(/```[\s\S]*?```|~~~[\s\S]*?~~~/g, "")
    .replace(/`[^`\n]*`/g, "")
    .replace(/^#{1,6}[ \t].*$/gm, "")
    .replace(/!?\[[^\]]*\]\([^)]*\)/g, "");
}

/** 插件只认这几个字段，手写的测试树也可以直接传入。 */
interface MdiNode {
  type: string;
  value?: string;
  url?: string;
  children?: MdiNode[];
}

function isSkipped(node: MdiNode): boolean {
  return node.type.startsWith("heading") || SKIPPED_TYPES.has(node.type);
}

function mentionLink(url: string, text: string): MdiNode {
  return { type: "link", url, children: [{ type: "text", value: text }] };
}

/**
 * remark 插件：在 Markdown 语法树上把公司名和术语换成内部链接。
 * 公司名每一处都标注；术语按文档顺序只标注第一次出现。
 * 在语法树上做而不是在 React 子节点上替换字符串，这样重复渲染不会重复标注。
 */
export function remarkMentions(options: { entries: MentionEntry[] }): (tree: Root) => void {
  // 没有代码的公司名生成不了抽屉链接，直接不参与匹配
  const entries = sortByLengthDesc(options.entries).filter(
    (entry) => entry.kind !== "stock" || Boolean(entry.code)
  );
  const annotatedTerms = new Set<string>();

  function annotateText(value: string): MdiNode[] | null {
    const segments = splitByMentions(value, entries);
    if (segments.length === 0 || (segments.length === 1 && !isMatch(segments[0]))) return null;
    const output: MdiNode[] = [];
    const pushText = (text: string) => {
      const last = output[output.length - 1];
      if (!text) return;
      if (last?.type === "text") last.value = (last.value ?? "") + text;
      else output.push({ type: "text", value: text });
    };
    for (const segment of segments) {
      if (!isMatch(segment)) {
        pushText(segment);
        continue;
      }
      const { entry, text } = segment;
      if (entry.kind === "stock") {
        if (entry.code) output.push(mentionLink(`${STOCK_URL}${entry.code}`, text));
        else pushText(text);
      } else if (annotatedTerms.has(entry.key)) {
        pushText(text);
      } else {
        annotatedTerms.add(entry.key);
        output.push(mentionLink(`${TERM_URL}${encodeURIComponent(entry.key)}`, text));
      }
    }
    return output;
  }

  function annotate(parent: MdiNode): void {
    const children = parent.children;
    if (!children) return;
    for (let index = 0; index < children.length; index++) {
      const node = children[index];
      if (node.type === "text" && typeof node.value === "string") {
        const replacement = annotateText(node.value);
        // 换进去的都是叶子节点，所以下标直接前进即可
        if (replacement) children.splice(index, 1, ...replacement);
      } else if (node.children && !isSkipped(node)) {
        annotate(node);
      }
    }
  }

  return (tree) => {
    annotate(tree as MdiNode);
  };
}
