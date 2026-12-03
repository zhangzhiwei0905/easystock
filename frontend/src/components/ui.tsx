import { useId, type KeyboardEvent, type ReactNode } from "react";
import { motion } from "motion/react";

export function Card({ children, className = "" }: { children: ReactNode; className?: string }) {
  return (
    <section
      className={`overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] ${className}`}
    >
      {children}
    </section>
  );
}

export function CardHead({
  title,
  desc,
  right,
}: {
  title: ReactNode;
  desc?: ReactNode;
  right?: ReactNode;
}) {
  return (
    <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-4 sm:px-5">
      <div className="min-w-0">
        <h2 className="text-[15px] font-medium tracking-[-0.01em] text-[var(--color-ink)]">
          {title}
        </h2>
        {desc && <p className="mt-1 text-xs leading-5 text-[var(--color-ink-faint)]">{desc}</p>}
      </div>
      {right && <div className="max-w-full">{right}</div>}
    </div>
  );
}

export function Loading({ label = "加载中" }: { label?: string }) {
  return (
    <div className="grid min-h-40 place-items-center p-8 text-sm text-[var(--color-ink-soft)]" role="status">
      <div className="flex items-center gap-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)] px-4 py-2.5">
        <span className="h-2 w-2 animate-pulse rounded-full bg-[var(--color-accent)]" />
        {label}
      </div>
    </div>
  );
}

export function SkeletonRows({ rows = 5 }: { rows?: number }) {
  return (
    <div className="space-y-3 p-5">
      {Array.from({ length: rows }).map((_, i) => (
        <div
          key={i}
          className="h-10 rounded-lg bg-[linear-gradient(90deg,var(--color-surface2),var(--color-surface3),var(--color-surface2))] opacity-80"
        />
      ))}
    </div>
  );
}

export function EmptyState({ label = "暂无数据" }: { label?: string }) {
  return (
    <div className="grid min-h-32 place-items-center px-5 py-10 text-center">
      <p className="max-w-md text-sm leading-6 text-[var(--color-ink-faint)]">{label}</p>
    </div>
  );
}

export function ErrorBox({ message }: { message: string }) {
  return (
    <div role="alert" className="rounded-lg border border-[var(--color-up)]/30 bg-[var(--color-up-soft)] px-4 py-3 text-sm text-[var(--color-up)]">
      {message}
    </div>
  );
}

export function Stat({
  label,
  value,
  sub,
  valueClass = "",
}: {
  label: ReactNode;
  value: ReactNode;
  sub?: ReactNode;
  valueClass?: string;
}) {
  return (
    <div className="px-4 py-4 sm:px-5">
      <div className="text-xs font-medium text-[var(--color-ink-faint)]">{label}</div>
      <div className={`tnum mt-2 text-[22px] font-medium leading-7 tracking-[-0.02em] ${valueClass || "text-[var(--color-ink)]"}`}>
        {value}
      </div>
      {sub && <div className="tnum mt-1 text-xs text-[var(--color-ink-faint)]">{sub}</div>}
    </div>
  );
}

export function Pill({
  children,
  tone = "default",
}: {
  children: ReactNode;
  tone?: "default" | "accent" | "up" | "down" | "gold";
}) {
  const cls = {
    default: "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
    accent: "border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]",
    up: "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]",
    down: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
    gold: "border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
  }[tone];
  return (
    <span className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium leading-5 ${cls}`}>
      {children}
    </span>
  );
}

export function Tabs({
  tabs,
  active,
  onChange,
  wrap = false,
  label = "内容页签",
}: {
  tabs: { id?: string; key?: string; label: string }[];
  active: string;
  onChange: (key: string) => void;
  /** 窄屏也按可用宽度折行，不出现单行横向滚动。图里的页签不允许有内部滚动条，用它。 */
  wrap?: boolean;
  /** 读屏时朗读的页签组名称。同一页有多个页签组时各自给出，否则只能听到泛称。 */
  label?: string;
}) {
  const layoutGroup = useId();

  function onTabKeyDown(event: KeyboardEvent<HTMLButtonElement>, index: number) {
    let nextIndex: number | null = null;
    if (event.key === "ArrowRight") nextIndex = (index + 1) % tabs.length;
    if (event.key === "ArrowLeft") nextIndex = (index - 1 + tabs.length) % tabs.length;
    if (event.key === "Home") nextIndex = 0;
    if (event.key === "End") nextIndex = tabs.length - 1;
    if (nextIndex === null) return;

    event.preventDefault();
    const nextTab = tabs[nextIndex];
    onChange(nextTab.key ?? nextTab.id ?? nextTab.label);
    event.currentTarget.parentElement
      ?.querySelectorAll<HTMLButtonElement>('[role="tab"]')
      [nextIndex]?.focus();
  }

  return (
    <div
      role="tablist"
      aria-label={label}
      className={`flex max-w-full gap-1 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-1 md:inline-flex ${
        wrap
          ? "flex-wrap rounded-2xl md:rounded-full"
          : "overflow-x-auto [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden md:flex-wrap md:overflow-visible"
      }`}
    >
      {tabs.map((t, index) => {
        const tabKey = t.key ?? t.id ?? t.label;
        const selected = tabKey === active;
        return (
          <button
            key={tabKey}
            type="button"
            role="tab"
            aria-selected={selected}
            tabIndex={selected ? 0 : -1}
            onClick={() => onChange(tabKey)}
            onKeyDown={(event) => onTabKeyDown(event, index)}
            className={`relative min-h-11 rounded-full text-sm font-medium transition-colors duration-150 active:scale-[0.98] md:min-h-10 ${
              wrap
                ? "min-w-0 whitespace-normal px-3.5 py-2 leading-5 md:whitespace-nowrap md:px-4 md:py-0"
                : "shrink-0 whitespace-nowrap px-4"
            } ${
              selected
                ? "text-[var(--color-bg)]"
                : "text-[var(--color-ink-soft)] hover:bg-[var(--color-surface)]/70 hover:text-[var(--color-ink)]"
            }`}
          >
            {selected && (
              <motion.span
                layoutId={`tabs-pill-${layoutGroup}`}
                transition={{ type: "spring", stiffness: 520, damping: 38 }}
                className="absolute inset-0 rounded-full bg-[var(--color-ink)]"
              />
            )}
            <span className="relative z-10">{t.label}</span>
          </button>
        );
      })}
    </div>
  );
}
