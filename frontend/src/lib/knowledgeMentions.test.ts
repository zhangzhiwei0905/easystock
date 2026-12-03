import assert from "node:assert/strict";
import test from "node:test";
import type { Root } from "mdast";
import {
  firstMentionBlocks,
  parseMentionUrl,
  remarkMentions,
  splitByMentions,
  type MentionEntry,
} from "./knowledgeMentions.ts";

const smic: MentionEntry = { key: "中芯国际", kind: "stock", code: "688981" };
const smicShort: MentionEntry = { key: "中芯", kind: "stock", code: "688981" };
const huaHong: MentionEntry = { key: "华虹公司", kind: "stock", code: "688347" };
const foundry: MentionEntry = { key: "晶圆代工", kind: "term" };
const osat: MentionEntry = { key: "封装测试", kind: "term" };

test("splitByMentions prefers the longest entry", () => {
  const segments = splitByMentions("中芯国际是晶圆代工厂", [smicShort, foundry, smic]);

  assert.deepEqual(segments, [
    { entry: smic, text: "中芯国际" },
    "是",
    { entry: foundry, text: "晶圆代工" },
    "厂",
  ]);
});

test("splitByMentions never overlaps matches", () => {
  const inner: MentionEntry = { key: "虹公", kind: "stock", code: "688347" };

  assert.deepEqual(splitByMentions("华虹公司", [{ key: "虹公司", kind: "stock", code: "1" }, huaHong, inner]), [
    { entry: huaHong, text: "华虹公司" },
  ]);
  assert.deepEqual(splitByMentions("中芯国际 中芯", [smicShort, smic]), [
    { entry: smic, text: "中芯国际" },
    " ",
    { entry: smicShort, text: "中芯" },
  ]);
});

test("splitByMentions finds every entry", () => {
  assert.deepEqual(splitByMentions("中芯国际与华虹公司都做晶圆代工。", [smic, foundry, huaHong]), [
    { entry: smic, text: "中芯国际" },
    "与",
    { entry: huaHong, text: "华虹公司" },
    "都做",
    { entry: foundry, text: "晶圆代工" },
    "。",
  ]);
});

test("splitByMentions returns the text as is when nothing matches", () => {
  assert.deepEqual(splitByMentions("今天没有命中。", [smic, foundry]), ["今天没有命中。"]);
  assert.deepEqual(splitByMentions("今天没有命中。", []), ["今天没有命中。"]);
  assert.deepEqual(splitByMentions("今天没有命中。", [{ key: "", kind: "term" }]), ["今天没有命中。"]);
});

test("splitByMentions returns nothing for empty text", () => {
  assert.deepEqual(splitByMentions("", [smic]), []);
});

test("splitByMentions matches Latin terms in any case but not inside a longer word", () => {
  const fabless: MentionEntry = { key: "Fabless", kind: "term" };

  assert.deepEqual(splitByMentions("Fabless 模式与 fabless 厂商", [fabless]), [
    { entry: fabless, text: "Fabless" },
    " 模式与 ",
    { entry: fabless, text: "fabless" },
    " 厂商",
  ]);
  assert.deepEqual(splitByMentions("pedal 与 fablesss", [fabless]), ["pedal 与 fablesss"]);
});

test("splitByMentions leaves the entry list in its original order", () => {
  const entries = [smicShort, foundry, smic];

  splitByMentions("中芯国际", entries);

  assert.deepEqual(entries, [smicShort, foundry, smic]);
});

test("parseMentionUrl recognises stock and term links and rejects the rest", () => {
  assert.deepEqual(parseMentionUrl("#mention/stock/688981"), { kind: "stock", code: "688981" });
  assert.deepEqual(parseMentionUrl("#mention/term/%E6%99%B6%E5%9C%86%E4%BB%A3%E5%B7%A5"), {
    kind: "term",
    key: "晶圆代工",
  });
  assert.deepEqual(parseMentionUrl(`#mention/term/${encodeURIComponent("IP 核/先进")}`), {
    kind: "term",
    key: "IP 核/先进",
  });

  assert.equal(parseMentionUrl(undefined), null);
  assert.equal(parseMentionUrl(""), null);
  assert.equal(parseMentionUrl("https://example.com/688981"), null);
  assert.equal(parseMentionUrl("/knowledge/semiconductor"), null);
  assert.equal(parseMentionUrl("#leaders"), null);
  assert.equal(parseMentionUrl("#mention/unknown/688981"), null);
  assert.equal(parseMentionUrl("#mention/stock/"), null);
  assert.equal(parseMentionUrl("#mention/stock/688 981"), null);
  assert.equal(parseMentionUrl("#mention/term/"), null);
  assert.equal(parseMentionUrl("#mention/term/%E0%A4%A"), null);
});

function run(entries: MentionEntry[], tree: Root) {
  remarkMentions({ entries })(tree);
  return tree;
}

test("remarkMentions skips headings, code and existing links", () => {
  const tree = run([smic, foundry, huaHong], {
    type: "root",
    children: [
      { type: "heading", depth: 2, children: [{ type: "text", value: "中芯国际与晶圆代工" }] },
      {
        type: "paragraph",
        children: [
          { type: "text", value: "中芯国际做晶圆代工，" },
          { type: "inlineCode", value: "中芯国际" },
          { type: "text", value: "之后" },
        ],
      },
      { type: "code", lang: "text", value: "中芯国际 688981" },
      {
        type: "paragraph",
        children: [
          {
            type: "link",
            url: "https://example.com",
            children: [{ type: "text", value: "中芯国际" }],
          },
          { type: "text", value: "与中芯国际。" },
        ],
      },
      { type: "html", value: "<span>华虹公司</span>" },
    ],
  });
  const [heading, first, code, second, html] = tree.children;

  assert.deepEqual(heading.children, [{ type: "text", value: "中芯国际与晶圆代工" }]);
  assert.deepEqual(first.children, [
    { type: "link", url: "#mention/stock/688981", children: [{ type: "text", value: "中芯国际" }] },
    { type: "text", value: "做" },
    { type: "link", url: "#mention/term/%E6%99%B6%E5%9C%86%E4%BB%A3%E5%B7%A5", children: [{ type: "text", value: "晶圆代工" }] },
    { type: "text", value: "，" },
    { type: "inlineCode", value: "中芯国际" },
    { type: "text", value: "之后" },
  ]);
  assert.equal(code.value, "中芯国际 688981");
  // 已经在链接里的文字不再嵌套一层
  assert.deepEqual(second.children, [
    { type: "link", url: "https://example.com", children: [{ type: "text", value: "中芯国际" }] },
    { type: "text", value: "与" },
    { type: "link", url: "#mention/stock/688981", children: [{ type: "text", value: "中芯国际" }] },
    { type: "text", value: "。" },
  ]);
  assert.equal(html.value, "<span>华虹公司</span>");
});

test("remarkMentions annotates a term only once and a company every time", () => {
  const tree = run([smic, foundry, huaHong, osat], {
    type: "root",
    children: [
      {
        type: "paragraph",
        children: [
          { type: "strong", children: [{ type: "text", value: "晶圆代工" }] },
          { type: "text", value: "由中芯国际、华虹公司等晶圆代工厂承担。" },
        ],
      },
      {
        type: "table",
        children: [
          {
            type: "tableRow",
            children: [
              { type: "tableCell", children: [{ type: "text", value: "晶圆代工；中芯国际" }] },
              { type: "tableCell", children: [{ type: "text", value: "封装测试" }] },
            ],
          },
        ],
      },
    ],
  });
  const [paragraph, table] = tree.children;

  assert.deepEqual(paragraph.children, [
    { type: "strong", children: [
      { type: "link", url: "#mention/term/%E6%99%B6%E5%9C%86%E4%BB%A3%E5%B7%A5", children: [{ type: "text", value: "晶圆代工" }] },
    ] },
    { type: "text", value: "由" },
    { type: "link", url: "#mention/stock/688981", children: [{ type: "text", value: "中芯国际" }] },
    { type: "text", value: "、" },
    { type: "link", url: "#mention/stock/688347", children: [{ type: "text", value: "华虹公司" }] },
    // 第二次出现的术语保持纯文本，并与前后的文字合并
    { type: "text", value: "等晶圆代工厂承担。" },
  ]);
  const cells = table.children[0].children;
  assert.deepEqual(cells[0].children, [
    { type: "text", value: "晶圆代工；" },
    { type: "link", url: "#mention/stock/688981", children: [{ type: "text", value: "中芯国际" }] },
  ]);
  assert.deepEqual(cells[1].children, [
    { type: "link", url: "#mention/term/%E5%B0%81%E8%A3%85%E6%B5%8B%E8%AF%95", children: [{ type: "text", value: "封装测试" }] },
  ]);
});

test("remarkMentions keeps stock names without a code as plain text", () => {
  const tree = run([{ key: "华虹公司", kind: "stock" }, smic], {
    type: "root",
    children: [{ type: "paragraph", children: [{ type: "text", value: "华虹公司中芯国际" }] }],
  });

  assert.deepEqual(tree.children[0].children, [
    { type: "text", value: "华虹公司" },
    { type: "link", url: "#mention/stock/688981", children: [{ type: "text", value: "中芯国际" }] },
  ]);
});

test("firstMentionBlocks assigns each term to the first chunk of prose that uses it", () => {
  const bodies = [
    "# 晶圆代工\n\n先看 `晶圆代工` 与[封装测试](https://example.com)。\n\n```text\n晶圆代工\n```",
    "光刻之后才是晶圆代工。",
    "最后做封装测试和光刻胶。",
  ];

  assert.deepEqual([...firstMentionBlocks(bodies, [foundry, osat, { key: "光刻", kind: "term" }])], [
    ["晶圆代工", 1],
    ["封装测试", 2],
    ["光刻", 1],
  ]);
  assert.equal(firstMentionBlocks(bodies, [{ key: "离子注入", kind: "term" }]).size, 0);
  assert.equal(firstMentionBlocks([], [foundry]).size, 0);
});
