import { useMemo, useRef, useState } from "react";
import { fmtNum } from "../../lib/format";

export type PriceMarkerKind =
  | "current"
  | "buy"
  | "add"
  | "reduce"
  | "stop"
  | "cost"
  | "custom"
  | "reference";

export type PriceMarkerStatus =
  | "armed"
  | "watching"
  | "fired"
  | "paused"
  | "expired";

export interface PriceMarker {
  id: string;
  label: string;
  price: number;
  kind: PriceMarkerKind;
  muted?: boolean;
  shortLabel?: string;
  detail?: string;
  status?: PriceMarkerStatus;
  ruleId?: number;
  editable?: boolean;
  source?: string;
  direction?: string;
}

export interface PriceBand {
  lo: number;
  hi: number;
  label?: string;
}

export interface PriceDayRange {
  low: number;
  high: number;
  open?: number | null;
}

interface PriceAxisProps {
  price?: number | null;
  markers?: PriceMarker[];
  band?: PriceBand | null;
  dayRange?: PriceDayRange | null;
  low?: number | null;
  high?: number | null;
  rangeLabel?: string;
  compact?: boolean;
  hint?: string;
  showLegend?: boolean;
  onMarkerClick?: (marker: PriceMarker) => void;
  onTrackClick?: (price: number) => void;
}

const MARKER_COLOR: Record<PriceMarkerKind, string> = {
  current: "var(--color-ink)",
  buy: "var(--color-accent)",
  add: "var(--color-accent-strong)",
  reduce: "var(--color-gold)",
  stop: "var(--color-up)",
  cost: "var(--color-down)",
  custom: "var(--color-ink-soft)",
  reference: "var(--color-ink-faint)",
};

const KIND_PRIORITY: Record<PriceMarkerKind, number> = {
  stop: 0,
  reduce: 1,
  buy: 2,
  add: 3,
  cost: 4,
  custom: 5,
  reference: 6,
  current: 7,
};

const STATUS_BADGE: Record<PriceMarkerStatus, { text: string; cls: string }> = {
  armed: {
    text: "待触发",
    cls: "bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
  },
  watching: {
    text: "观察中",
    cls: "bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]",
  },
  fired: {
    text: "已触发",
    cls: "bg-[var(--color-up-soft)] text-[var(--color-up)]",
  },
  paused: {
    text: "已静音",
    cls: "bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
  },
  expired: {
    text: "已过期",
    cls: "bg-[var(--color-surface2)] text-[var(--color-ink-faint)]",
  },
};

function validPrice(value: number | null | undefined): value is number {
  return typeof value === "number" && Number.isFinite(value) && value > 0;
}

function toPct(value: number, low: number, high: number): number {
  if (high <= low) return 50;
  const raw = 2 + ((value - low) / (high - low)) * 96;
  return Math.min(98, Math.max(2, raw));
}

function toPrice(pct: number, low: number, high: number): number {
  const clamped = Math.min(98, Math.max(2, pct));
  const raw = low + ((clamped - 2) / 96) * (high - low);
  return Math.round(raw * 100) / 100;
}

function edgeAlignTransform(pct: number): string {
  if (pct < 16) return "translateX(0)";
  if (pct > 84) return "translateX(-100%)";
  return "translateX(-50%)";
}

function popoverAlignStyle(pct: number): { left: string; transform: string } {
  if (pct < 22) return { left: "0%", transform: "translateX(0)" };
  if (pct > 78) return { left: "100%", transform: "translateX(-100%)" };
  return { left: `${pct}%`, transform: "translateX(-50%)" };
}

function distanceInfo(
  value: number,
  reference: number | null | undefined,
): { pctText: string; diffText: string } | null {
  if (!validPrice(reference)) return null;
  const pct = (value / reference - 1) * 100;
  const diff = value - reference;
  if (Math.abs(pct) < 0.05) {
    return { pctText: "现价附近", diffText: "±0.00" };
  }
  const sign = pct > 0 ? "+" : "";
  return {
    pctText: `${sign}${pct.toFixed(1)}%`,
    diffText: `${sign}${diff.toFixed(2)}`,
  };
}

function inferShortLabel(marker: PriceMarker): string {
  if (marker.shortLabel) return marker.shortLabel;
  const l = marker.label;
  if (l.includes("最后") || l.includes("防线") || l.includes("卖出") || l.includes("失效")) return "卖";
  if (l.includes("减")) return "减";
  if (l.includes("加")) return "加";
  if (l.includes("买")) return "买";
  if (l.includes("成本")) return "成本";
  if (l.includes("自设")) return "自设";
  if (l.includes("追")) return "追高";
  return l.slice(0, 2);
}

interface MarkerCluster {
  id: string;
  pct: number;
  markers: PriceMarker[];
  primaryKind: PriceMarkerKind;
  tagText: string;
  allMuted: boolean;
  anyWatching: boolean;
  anyFired: boolean;
  row: 0 | 1;
}

function buildClusters(
  markers: PriceMarker[],
  domainLow: number,
  domainHigh: number,
): MarkerCluster[] {
  if (markers.length === 0) return [];
  const items = markers.map((marker) => ({
    marker,
    pct: toPct(marker.price, domainLow, domainHigh),
  }));

  const groups: Array<{ anchorPct: number; entries: typeof items }> = [];
  for (const item of items) {
    const last = groups[groups.length - 1];
    if (last && Math.abs(item.pct - last.anchorPct) <= 2.2) {
      last.entries.push(item);
    } else {
      groups.push({ anchorPct: item.pct, entries: [item] });
    }
  }

  const rawClusters = groups.map((group) => {
    const ms = group.entries.map((e) => e.marker);
    const avgPct =
      group.entries.reduce((sum, e) => sum + e.pct, 0) / group.entries.length;
    const sortedByPrio = [...ms].sort(
      (a, b) => KIND_PRIORITY[a.kind] - KIND_PRIORITY[b.kind],
    );
    const primaryKind = sortedByPrio[0].kind;
    const uniqueShorts = Array.from(new Set(ms.map(inferShortLabel)));
    const tagText =
      ms.length === 1
        ? uniqueShorts[0]
        : uniqueShorts.length <= 2
          ? uniqueShorts.join("/")
          : `${uniqueShorts[0]}+${ms.length - 1}`;
    return {
      id: ms.map((m) => m.id).join("__"),
      pct: avgPct,
      markers: ms,
      primaryKind,
      tagText,
      allMuted: ms.every((m) => Boolean(m.muted) || m.status === "paused" || m.status === "expired"),
      anyWatching: ms.some((m) => m.status === "watching"),
      anyFired: ms.some((m) => m.status === "fired"),
      row: 0 as 0 | 1,
    };
  });

  // Stagger short labels onto two rows when horizontal distance < 9.5%
  let lastRow0Pct = -100;
  let lastRow1Pct = -100;
  for (const cluster of rawClusters) {
    if (cluster.pct - lastRow0Pct >= 9.5) {
      cluster.row = 0;
      lastRow0Pct = cluster.pct;
    } else if (cluster.pct - lastRow1Pct >= 9.5) {
      cluster.row = 1;
      lastRow1Pct = cluster.pct;
    } else if (cluster.pct - lastRow0Pct >= cluster.pct - lastRow1Pct) {
      cluster.row = 0;
      lastRow0Pct = cluster.pct;
    } else {
      cluster.row = 1;
      lastRow1Pct = cluster.pct;
    }
  }
  return rawClusters;
}

export default function PriceAxis({
  price,
  markers = [],
  band,
  dayRange,
  low,
  high,
  rangeLabel,
  compact = false,
  hint,
  showLegend = false,
  onMarkerClick,
  onTrackClick,
}: PriceAxisProps) {
  const trackRef = useRef<HTMLDivElement>(null);
  const [hoveredClusterId, setHoveredClusterId] = useState<string | null>(null);
  const [hoveredBand, setHoveredBand] = useState(false);
  const [scrub, setScrub] = useState<{ pct: number; price: number } | null>(null);

  const cleanMarkers = useMemo(
    () =>
      markers
        .filter((marker) => validPrice(marker.price))
        .sort((left, right) => left.price - right.price),
    [markers],
  );

  const cleanBand = useMemo(
    () =>
      band && validPrice(band.lo) && validPrice(band.hi)
        ? {
            ...band,
            lo: Math.min(band.lo, band.hi),
            hi: Math.max(band.lo, band.hi),
          }
        : null,
    [band],
  );

  const cleanDayRange = useMemo(
    () =>
      dayRange && validPrice(dayRange.low) && validPrice(dayRange.high)
        ? {
            low: Math.min(dayRange.low, dayRange.high),
            high: Math.max(dayRange.low, dayRange.high),
            open: validPrice(dayRange.open) ? dayRange.open : null,
          }
        : null,
    [dayRange],
  );

  const domain = useMemo(() => {
    const values = [
      ...cleanMarkers.map((m) => m.price),
      ...(cleanBand ? [cleanBand.lo, cleanBand.hi] : []),
      ...(cleanDayRange ? [cleanDayRange.low, cleanDayRange.high] : []),
      ...(validPrice(price) ? [price] : []),
      ...(validPrice(low) ? [low] : []),
      ...(validPrice(high) ? [high] : []),
    ];
    if (values.length === 0) return null;
    const rawLow = Math.min(...values);
    const rawHigh = Math.max(...values);
    const span = rawHigh - rawLow;
    const padding = Math.max(span * 0.08, rawHigh * 0.006);
    return {
      low: Math.max(0.01, rawLow - padding),
      high: rawHigh + padding,
    };
  }, [cleanBand, cleanDayRange, cleanMarkers, high, low, price]);

  const clusters = useMemo(
    () => (domain ? buildClusters(cleanMarkers, domain.low, domain.high) : []),
    [cleanMarkers, domain],
  );

  if (!domain) {
    return (
      <p className="rounded-lg border border-dashed border-[var(--color-line)] px-3 py-2 text-xs text-[var(--color-ink-faint)]">
        暂无可用价格，填写线位后会显示价格轴
      </p>
    );
  }

  const domainLow = domain.low;
  const domainHigh = domain.high;
  const hasSecondRow = clusters.some((cluster) => cluster.row === 1);
  const pricePct = validPrice(price) ? toPct(price, domainLow, domainHigh) : null;
  const bandLeft = cleanBand ? toPct(cleanBand.lo, domainLow, domainHigh) : 0;
  const bandRight = cleanBand ? toPct(cleanBand.hi, domainLow, domainHigh) : 0;
  const dayLeft = cleanDayRange ? toPct(cleanDayRange.low, domainLow, domainHigh) : 0;
  const dayRight = cleanDayRange ? toPct(cleanDayRange.high, domainLow, domainHigh) : 0;
  const hoveredCluster = hoveredClusterId
    ? clusters.find((c) => c.id === hoveredClusterId) ?? null
    : null;

  const ariaLabels = [
    ...(validPrice(price) ? [`现价 ${fmtNum(price)}`] : []),
    ...cleanMarkers.map((marker) => `${marker.label} ${fmtNum(marker.price)}`),
    ...(cleanBand
      ? [`${cleanBand.label ?? "买入区间"} ${fmtNum(cleanBand.lo)} 至 ${fmtNum(cleanBand.hi)}`]
      : []),
  ];

  const handleTrackMouseMove = (event: React.MouseEvent<HTMLDivElement>) => {
    if (!trackRef.current) return;
    const rect = trackRef.current.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.min(
      98,
      Math.max(2, ((event.clientX - rect.left) / rect.width) * 100),
    );
    setScrub({ pct, price: toPrice(pct, domainLow, domainHigh) });
  };

  const handleTrackClick = (event: React.MouseEvent<HTMLDivElement>) => {
    if (!onTrackClick || !trackRef.current) return;
    if ((event.target as HTMLElement).closest("[data-axis-marker='1']")) return;
    const rect = trackRef.current.getBoundingClientRect();
    if (rect.width <= 0) return;
    const pct = Math.min(
      98,
      Math.max(2, ((event.clientX - rect.left) / rect.width) * 100),
    );
    onTrackClick(toPrice(pct, domainLow, domainHigh));
  };

  const trackTop = compact ? 22 : 26;
  const totalHeight = trackTop + (hasSecondRow ? 34 : 20);

  return (
    <div className="min-w-0 select-none">
      {rangeLabel && (
        <div className="mb-0.5 flex items-center justify-between gap-2 text-[10px] leading-4 text-[var(--color-ink-faint)]">
          <span className="tnum">低 {fmtNum(domainLow)}</span>
          <span className="truncate">{rangeLabel}</span>
          <span className="tnum">高 {fmtNum(domainHigh)}</span>
        </div>
      )}

      <div
        ref={trackRef}
        role="img"
        aria-label={`价格轴：${ariaLabels.join("；")}`}
        onMouseMove={onTrackClick ? handleTrackMouseMove : undefined}
        onMouseLeave={() => {
          setScrub(null);
          setHoveredClusterId(null);
          setHoveredBand(false);
        }}
        onClick={onTrackClick ? handleTrackClick : undefined}
        style={{ height: totalHeight }}
        className={`relative ${onTrackClick ? "cursor-crosshair" : ""}`}
      >
        {/* Top tier: current price pointer */}
        {pricePct !== null && validPrice(price) && (
          <div
            className="pointer-events-none absolute top-0 z-10"
            style={{ left: `${pricePct}%` }}
          >
            <span
              className="inline-flex items-center gap-1 whitespace-nowrap rounded border border-[var(--color-ink)]/25 bg-[var(--color-surface)] px-1.5 py-0.5 text-[10px] font-semibold leading-3.5 text-[var(--color-ink)] shadow-[var(--shadow-card)]"
              style={{ transform: edgeAlignTransform(pricePct) }}
            >
              现价 <span className="tnum">{fmtNum(price)}</span>
            </span>
            <span
              className="block w-px bg-[var(--color-ink)]/70"
              style={{
                height: compact ? 8 : 11,
                transform: "translateX(-0.5px)",
              }}
            />
          </div>
        )}

        {/* Base rail */}
        <div
          className="absolute inset-x-0 h-2 rounded-full bg-[var(--color-surface3)]"
          style={{ top: trackTop }}
        />

        {/* Today's high-low range */}
        {cleanDayRange && (
          <div
            className="pointer-events-none absolute h-2 rounded-full bg-[var(--color-ink-faint)]/25"
            style={{
              top: trackTop,
              left: `${dayLeft}%`,
              width: `${Math.max(1.2, dayRight - dayLeft)}%`,
            }}
            title={`今日振幅 ${fmtNum(cleanDayRange.low)} – ${fmtNum(cleanDayRange.high)}`}
          />
        )}

        {/* Buy zone band (hoverable) */}
        {cleanBand && (
          <div
            onMouseEnter={() => setHoveredBand(true)}
            onMouseLeave={() => setHoveredBand(false)}
            className="absolute h-3 rounded-sm border transition-colors"
            style={{
              top: trackTop - 2,
              left: `${bandLeft}%`,
              width: `${Math.max(1.4, bandRight - bandLeft)}%`,
              borderColor: hoveredBand
                ? "var(--color-accent)"
                : "color-mix(in srgb, var(--color-accent) 55%, transparent)",
              backgroundColor: hoveredBand
                ? "color-mix(in srgb, var(--color-accent) 32%, transparent)"
                : "color-mix(in srgb, var(--color-accent) 20%, transparent)",
            }}
          />
        )}

        {/* Current price needle on rail */}
        {pricePct !== null && (
          <span
            className="pointer-events-none absolute z-10 h-3 w-0.5 -translate-x-1/2 rounded-full bg-[var(--color-ink)]"
            style={{ top: trackTop - 2, left: `${pricePct}%` }}
          />
        )}

        {/* Scrub crosshair when hovering empty track (only when track click is enabled) */}
        {onTrackClick && scrub && !hoveredCluster && !hoveredBand && (
          <div
            className="pointer-events-none absolute z-10"
            style={{ left: `${scrub.pct}%`, top: trackTop - 5 }}
          >
            <span className="block h-4.5 w-px -translate-x-1/2 bg-[var(--color-ink-faint)]/70" />
            <span
              className="tnum absolute -top-5 whitespace-nowrap rounded border border-[var(--color-line)] bg-[var(--color-surface)] px-1.5 py-0.5 text-[10px] text-[var(--color-ink-soft)] shadow-[var(--shadow-card)]"
              style={{ transform: edgeAlignTransform(scrub.pct) }}
            >
              {fmtNum(scrub.price)}
              {validPrice(price)
                ? ` · ${scrub.price >= price ? "+" : ""}${((scrub.price / price - 1) * 100).toFixed(1)}%`
                : ""}
              {" · 点击设线"}
            </span>
          </div>
        )}

        {/* Clustered trigger markers */}
        {clusters.map((cluster) => {
          const color = MARKER_COLOR[cluster.primaryKind];
          const isHovered = hoveredClusterId === cluster.id;
          const labelTop = cluster.row === 0 ? trackTop + 10 : trackTop + 23;
          const commonTriggerClass =
            "absolute z-20 -translate-x-1/2 flex h-7 w-6 items-center justify-center focus:outline-none";

          const pinInner = (
            <>
              {cluster.anyWatching && (
                <span
                  className="absolute h-4 w-4 animate-ping rounded-full opacity-40"
                  style={{ backgroundColor: color }}
                />
              )}
              <span
                className={`block rounded-full ring-2 ring-[var(--color-surface)] transition-transform ${
                  isHovered ? "h-3 w-3 scale-110" : "h-2.5 w-2.5"
                }`}
                style={{
                  backgroundColor: color,
                  boxShadow: cluster.anyFired ? `0 0 0 2px ${color}` : undefined,
                }}
              />
            </>
          );

          return (
            <div key={cluster.id}>
              {onMarkerClick ? (
                <button
                  type="button"
                  data-axis-marker="1"
                  onClick={(event) => {
                    event.stopPropagation();
                    onMarkerClick(cluster.markers[0]);
                  }}
                  onMouseEnter={() => {
                    setHoveredClusterId(cluster.id);
                    setHoveredBand(false);
                  }}
                  onMouseLeave={() => setHoveredClusterId(null)}
                  onFocus={() => setHoveredClusterId(cluster.id)}
                  onBlur={() => setHoveredClusterId(null)}
                  aria-label={cluster.markers
                    .map((m) => `${m.label} ${fmtNum(m.price)}`)
                    .join("，")}
                  className={commonTriggerClass}
                  style={{
                    top: trackTop - 10,
                    left: `${cluster.pct}%`,
                    opacity: cluster.allMuted ? 0.45 : 1,
                  }}
                >
                  {pinInner}
                </button>
              ) : (
                <span
                  tabIndex={0}
                  data-axis-marker="1"
                  onMouseEnter={() => {
                    setHoveredClusterId(cluster.id);
                    setHoveredBand(false);
                  }}
                  onMouseLeave={() => setHoveredClusterId(null)}
                  onFocus={() => setHoveredClusterId(cluster.id)}
                  onBlur={() => setHoveredClusterId(null)}
                  aria-label={cluster.markers
                    .map((m) => `${m.label} ${fmtNum(m.price)}`)
                    .join("，")}
                  className={commonTriggerClass}
                  style={{
                    top: trackTop - 10,
                    left: `${cluster.pct}%`,
                    opacity: cluster.allMuted ? 0.45 : 1,
                  }}
                >
                  {pinInner}
                </span>
              )}

              {/* Short tag on axis */}
              <span
                className="pointer-events-none absolute -translate-x-1/2 whitespace-nowrap rounded px-1 text-[10px] font-medium leading-3.5"
                style={{
                  top: labelTop,
                  left: `${cluster.pct}%`,
                  color,
                  opacity: cluster.allMuted ? 0.45 : 0.95,
                }}
              >
                {cluster.tagText}
                {cluster.row === 1 && (
                  <span
                    aria-hidden="true"
                    className="pointer-events-none absolute bottom-full left-1/2 h-2.5 w-px -translate-x-1/2 opacity-35"
                    style={{ backgroundColor: color }}
                  />
                )}
              </span>
            </div>
          );
        })}

        {/* Floating Tooltip for hovered marker cluster */}
        {hoveredCluster && (
          <div
            role="tooltip"
            className="pointer-events-none absolute z-30 w-max max-w-[260px] rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-2.5 text-xs shadow-[var(--shadow-popover)]"
            style={{
              bottom: `calc(100% - ${trackTop - 8}px)`,
              ...popoverAlignStyle(hoveredCluster.pct),
            }}
          >
            <div className="space-y-2">
              {hoveredCluster.markers.map((m) => {
                const dist = distanceInfo(m.price, price);
                const badge = m.status ? STATUS_BADGE[m.status] : null;
                return (
                  <div key={m.id} className="space-y-0.5">
                    <div className="flex items-center justify-between gap-3">
                      <span className="inline-flex items-center gap-1.5 font-medium text-[var(--color-ink)]">
                        <span
                          className="h-2 w-2 shrink-0 rounded-full"
                          style={{ backgroundColor: MARKER_COLOR[m.kind] }}
                        />
                        {m.label}
                      </span>
                      {badge && (
                        <span className={`rounded px-1.5 py-0.5 text-[10px] leading-3 ${badge.cls}`}>
                          {badge.text}
                        </span>
                      )}
                    </div>
                    <div className="flex items-baseline justify-between gap-3">
                      <span className="tnum text-sm font-semibold text-[var(--color-ink)]">
                        {fmtNum(m.price)}
                      </span>
                      {dist && (
                        <span className="tnum text-[11px] text-[var(--color-ink-faint)]">
                          距现价 {dist.pctText}（{dist.diffText}）
                        </span>
                      )}
                    </div>
                    {m.detail && (
                      <p className="text-[11px] leading-4 text-[var(--color-ink-soft)]">
                        {m.detail}
                      </p>
                    )}
                  </div>
                );
              })}
            </div>
            {onMarkerClick && hoveredCluster.markers.some((m) => m.ruleId != null) && (
              <p className="mt-1.5 border-t border-[var(--color-line-soft)] pt-1 text-[10px] text-[var(--color-ink-faint)]">
                点击节点可调整价位或静音
              </p>
            )}
          </div>
        )}

        {/* Floating Tooltip for hovered buy band */}
        {!hoveredCluster && hoveredBand && cleanBand && (
          <div
            role="tooltip"
            className="pointer-events-none absolute z-30 w-max max-w-[240px] rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] p-2.5 text-xs shadow-[var(--shadow-popover)]"
            style={{
              bottom: `calc(100% - ${trackTop - 8}px)`,
              ...popoverAlignStyle((bandLeft + bandRight) / 2),
            }}
          >
            <div className="font-medium text-[var(--color-ink)]">
              {cleanBand.label ?? "参考买入区间"}
            </div>
            <div className="tnum mt-0.5 text-sm font-semibold text-[var(--color-accent-strong)]">
              {fmtNum(cleanBand.lo)} – {fmtNum(cleanBand.hi)}
            </div>
            {validPrice(price) && (
              <p className="tnum mt-0.5 text-[11px] text-[var(--color-ink-soft)]">
                {price < cleanBand.lo
                  ? `现价低于区间下沿 ${((price / cleanBand.lo - 1) * 100).toFixed(1)}%`
                  : price > cleanBand.hi
                    ? `现价高于区间上沿 +${((price / cleanBand.hi - 1) * 100).toFixed(1)}%`
                    : "现价正处于参考买入区间内"}
              </p>
            )}
          </div>
        )}
      </div>

      {showLegend && (cleanMarkers.length > 0 || cleanBand) && (
        <div
          className={`mt-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 ${
            compact ? "text-[10px]" : "text-[11px]"
          } text-[var(--color-ink-faint)]`}
        >
          {cleanBand && (
            <span className="inline-flex items-center gap-1.5">
              <span
                className="h-2.5 w-4 rounded-sm border"
                style={{
                  borderColor: "color-mix(in srgb, var(--color-accent) 50%, transparent)",
                  backgroundColor: "color-mix(in srgb, var(--color-accent) 20%, transparent)",
                }}
              />
              <span>{cleanBand.label ?? "买入区间"}</span>
              <span className="tnum text-[var(--color-ink-soft)]">
                {fmtNum(cleanBand.lo)}–{fmtNum(cleanBand.hi)}
              </span>
            </span>
          )}
          {cleanMarkers.map((marker) => {
            const dist = distanceInfo(marker.price, price);
            return (
              <span
                key={marker.id}
                className={`inline-flex items-center gap-1.5 ${marker.muted ? "opacity-50" : ""}`}
              >
                <span
                  className="h-1.5 w-1.5 shrink-0 rounded-full"
                  style={{ backgroundColor: MARKER_COLOR[marker.kind] }}
                />
                <span>{marker.label}</span>
                <span className="tnum text-[var(--color-ink-soft)]">{fmtNum(marker.price)}</span>
                {dist && !compact && (
                  <span className="tnum text-[var(--color-ink-faint)]">{dist.pctText}</span>
                )}
              </span>
            );
          })}
        </div>
      )}

      {hint && (
        <p className="mt-1 text-[10px] leading-4 text-[var(--color-ink-faint)]">{hint}</p>
      )}
    </div>
  );
}
