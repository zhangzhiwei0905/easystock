export interface StockNameEntry {
  code: string;
  name: string;
}

const SKIP_SELECTOR = [
  "script",
  "style",
  "noscript",
  "template",
  "svg",
  "canvas",
  "a",
  "button",
  "input",
  "textarea",
  "select",
  "option",
  "code",
  "pre",
  "[data-code]",
  ".sk-link",
  "[contenteditable='true']",
  ".sk-drawer",
  ".sk-mask",
  "[hidden]",
].join(",");

const GENERIC_STOCK_NAMES = new Set(["机器人"]);
const STYLE_ID = "stockinfo-auto-stock-links";
const MIN_GLOBAL_NAME_LENGTH = 4;
const MIN_REPORT_NAME_LENGTH = 3;

function addStock(
  index: Map<string, StockNameEntry>,
  entry: StockNameEntry,
  minLength: number
) {
  const code = String(entry.code || "").replace(/\D/g, "");
  const name = String(entry.name || "").trim();
  const compactName = name.replace(/\s+/g, "");
  if (!/^\d{6}$/.test(code) || !name) return;
  if (compactName.length < minLength || GENERIC_STOCK_NAMES.has(compactName)) return;
  for (const variant of new Set([name, compactName])) {
    if (variant.length >= minLength) {
      index.set(variant, { code, name });
    }
  }
}

function snapshotEntries(snapshot: unknown): StockNameEntry[] {
  if (!snapshot || typeof snapshot !== "object") return [];
  const entries: StockNameEntry[] = [];
  for (const [code, raw] of Object.entries(snapshot as Record<string, unknown>)) {
    if (!raw || typeof raw !== "object") continue;
    const name = (raw as { n?: unknown }).n;
    if (typeof name === "string") entries.push({ code, name });
  }
  return entries;
}

function ensureStyle(doc: Document) {
  if (doc.getElementById(STYLE_ID)) return;
  const style = doc.createElement("style");
  style.id = STYLE_ID;
  style.textContent = [
    ".sk-auto-link{cursor:pointer}",
    ".sk-auto-link:focus-visible{outline:2px solid var(--up,#d64541);outline-offset:2px;border-radius:2px}",
  ].join("");
  doc.head?.appendChild(style);
}

function linkTextNode(
  doc: Document,
  node: Text,
  index: Map<string, StockNameEntry>,
  maxLength: number
): number {
  const text = node.nodeValue || "";
  if (text.length < MIN_REPORT_NAME_LENGTH) return 0;

  const parts: Node[] = [];
  let cursor = 0;
  let count = 0;

  for (let pos = 0; pos < text.length; ) {
    let match: StockNameEntry | undefined;
    let matchLength = 0;
    for (let length = Math.min(maxLength, text.length - pos); length >= MIN_REPORT_NAME_LENGTH; length--) {
      const stock = index.get(text.slice(pos, pos + length));
      if (stock) {
        match = stock;
        matchLength = length;
        break;
      }
    }
    if (!match) {
      pos += 1;
      continue;
    }

    if (pos > cursor) parts.push(doc.createTextNode(text.slice(cursor, pos)));
    const span = doc.createElement("span");
    span.className = "sk-link sk-auto-link";
    span.dataset.code = match.code;
    span.dataset.name = match.name;
    span.tabIndex = 0;
    span.setAttribute("role", "link");
    span.title = `查看 ${match.name} (${match.code}) 个股详情`;
    span.textContent = text.slice(pos, pos + matchLength);
    parts.push(span);

    pos += matchLength;
    cursor = pos;
    count += 1;
  }

  if (!count || !node.parentNode) return 0;
  if (cursor < text.length) parts.push(doc.createTextNode(text.slice(cursor)));
  const fragment = doc.createDocumentFragment();
  parts.forEach((part) => fragment.appendChild(part));
  node.parentNode.replaceChild(fragment, node);
  return count;
}

/** 把日报正文中的个股名称转成可点击节点。报告内嵌名录用 3 字起，全量名录用 4 字起，减少通用词误匹配。 */
export function autoLinkReportStocks(
  doc: Document,
  sources: { snapshot?: unknown; directory?: readonly StockNameEntry[] }
): number {
  if (!doc.body) return 0;

  const index = new Map<string, StockNameEntry>();
  for (const entry of sources.directory || []) {
    addStock(index, entry, MIN_GLOBAL_NAME_LENGTH);
  }
  for (const entry of snapshotEntries(sources.snapshot)) {
    addStock(index, entry, MIN_REPORT_NAME_LENGTH);
  }
  if (index.size === 0) return 0;

  let maxLength = 0;
  index.forEach((_, name) => {
    maxLength = Math.max(maxLength, name.length);
  });

  const walker = doc.createTreeWalker(doc.body, NodeFilter.SHOW_TEXT);
  const nodes: Text[] = [];
  for (let current = walker.nextNode(); current; current = walker.nextNode()) {
    const text = current as Text;
    const parent = text.parentElement;
    if (!text.nodeValue?.trim() || !parent || parent.closest(SKIP_SELECTOR)) continue;
    nodes.push(text);
  }

  let count = 0;
  for (const node of nodes) {
    count += linkTextNode(doc, node, index, maxLength);
  }
  if (count > 0) ensureStyle(doc);
  return count;
}
