import {
  Children,
  isValidElement,
  useMemo,
  type AnchorHTMLAttributes,
  type ComponentProps,
  type ReactNode,
} from "react";
import { Link } from "react-router-dom";
import ReactMarkdown, { type ExtraProps } from "react-markdown";
import remarkGfm from "remark-gfm";
import GlossaryTerm from "./knowledge/GlossaryTerm";
import StockLink from "./StockLink";
import { parseMentionUrl, remarkMentions, type MentionEntry } from "../lib/knowledgeMentions";
import type { GlossaryEntry } from "../knowledge/types";

type RemarkPlugins = NonNullable<ComponentProps<typeof ReactMarkdown>["remarkPlugins"]>;
type AnchorProps = AnchorHTMLAttributes<HTMLAnchorElement> & ExtraProps;

/** 取链接里的纯文本，用作个股抽屉的标题；没有文字就不传。 */
function plainText(nodes: ReactNode): string | undefined {
  const text = Children.toArray(nodes)
    .map((child) => {
      if (typeof child === "string" || typeof child === "number") return String(child);
      if (isValidElement<{ children?: ReactNode }>(child)) return plainText(child.props.children) ?? "";
      return "";
    })
    .join("");
  return text || undefined;
}

interface MarkdownProps {
  children: string;
  variant?: "compact" | "article";
  /** 正文联想字典（公司名与本章术语）。传入后公司名和术语会带下划线，只在 article 版式下生效。 */
  mentions?: MentionEntry[];
  /** 本章用到的术语条目，给正文里的术语链接提供悬停解释。 */
  glossary?: GlossaryEntry[];
}

// DeepSeek 输出的 Markdown 渲染，暗色排版
export default function Markdown({ children, variant = "compact", mentions, glossary = [] }: MarkdownProps) {
  const article = variant === "article";
  // 联想只在文章版式里生效。react-markdown 每次渲染都重新解析、不缓存结果，
  // 插件自己也不跨渲染保存状态，所以重复渲染不会把术语标注到别处
  const remarkPlugins = useMemo<RemarkPlugins>(
    () => (article && mentions?.length ? [remarkGfm, [remarkMentions, { entries: mentions }]] : [remarkGfm]),
    [article, mentions]
  );
  return (
    <div className={`${article ? "space-y-5 text-[1.05rem] leading-[1.95]" : "space-y-3 text-[14px] leading-relaxed"} text-[var(--color-ink-soft)]`}>
      <ReactMarkdown
        remarkPlugins={remarkPlugins}
        components={{
          h1: (p) => (
            <h2 className="mt-5 mb-1 text-lg font-semibold text-[var(--color-ink)]" {...p} />
          ),
          h2: (p) => (
            <h3 className="mt-5 mb-1 text-base font-semibold text-[var(--color-ink)]" {...p} />
          ),
          h3: (p) => (
            <h4 className="mt-4 mb-1 text-sm font-semibold text-[var(--color-accent-strong)]" {...p} />
          ),
          p: (p) => <p className={article ? "max-w-[72ch] leading-[1.95]" : "leading-relaxed"} {...p} />,
          ul: (p) => <ul className={`${article ? "space-y-3 leading-[1.85]" : "space-y-1"} ml-5 list-disc`} {...p} />,
          ol: (p) => <ol className={`${article ? "space-y-3 leading-[1.85]" : "space-y-1"} ml-5 list-decimal`} {...p} />,
          strong: (p) => <strong className="font-semibold text-[var(--color-ink)]" {...p} />,
          hr: () => <hr className="border-[var(--color-line)]" />,
          table: (p) => (
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-sm" {...p} />
            </div>
          ),
          th: (p) => (
            <th
              className="border border-[var(--color-line)] bg-[var(--color-surface2)] px-2 py-1 text-left text-[var(--color-ink)]"
              {...p}
            />
          ),
          td: (p) => <td className="border border-[var(--color-line)] px-2 py-1" {...p} />,
          code: (p) => (
            <code
              className="rounded bg-[var(--color-surface2)] px-1.5 py-0.5 text-[13px] text-[var(--color-accent-strong)]"
              {...p}
            />
          ),
          // 紧凑版（AI 回答等）保持默认的链接行为；只有文章正文区分个股、术语、页内锚点、站内与外链
          ...(article
            ? {
                a: ({ node: _node, href, children: content, ...rest }: AnchorProps) => {
                  const mention = parseMentionUrl(href);
                  if (mention?.kind === "stock") {
                    return (
                      <StockLink
                        code={mention.code}
                        name={plainText(content)}
                        className="knowledge-mention"
                        {...rest}
                      >
                        {content}
                      </StockLink>
                    );
                  }
                  if (mention) {
                    const entry = glossary.find((item) => item.term === mention.key);
                    if (entry) return <GlossaryTerm entry={entry}>{content}</GlossaryTerm>;
                    return <>{content}</>;
                  }
                  if (href?.startsWith("#")) {
                    // 页内锚点：在本页滚到目标位置，既不整页刷新也不开新标签
                    return (
                      <a href={href} {...rest}>
                        {content}
                      </a>
                    );
                  }
                  if (href?.startsWith("/") && !href.startsWith("//")) {
                    return (
                      <Link to={href} {...rest}>
                        {content}
                      </Link>
                    );
                  }
                  return (
                    <a href={href} target="_blank" rel="noopener noreferrer" {...rest}>
                      {content}
                    </a>
                  );
                },
              }
            : {}),
        }}
      >
        {children}
      </ReactMarkdown>
    </div>
  );
}
