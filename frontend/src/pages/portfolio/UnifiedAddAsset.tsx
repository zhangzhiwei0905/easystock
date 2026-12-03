import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { createPortal } from "react-dom";
import { MagnifyingGlass, Plus, X } from "@phosphor-icons/react";
import { api, ApiError, type Quote } from "../../api/client";
import { fundApi } from "../../api/fund";
import { Card } from "../../components/ui";
import { dirColor, fmtMoney, fmtNum, fmtPct } from "../../lib/format";
import { isFundCode } from "../../lib/instrument";
import { showToast } from "../../lib/toast";

export interface UnifiedSearchHit {
  code: string;
  name: string;
  asset_kind: "exchange" | "otc_fund";
  badge: string;
  sub_label: string;
  type: string;
  fund_type: string;
  nav: number | null;
}

export interface ExistingHoldingInfo {
  code: string;
  name: string;
  cost: number;
  shares: number;
}

const inputCls =
  "min-h-11 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

const primaryBtnCls =
  "flex min-h-11 items-center justify-center gap-1.5 rounded-full bg-[var(--color-accent)] px-5 py-2 text-sm font-semibold text-[#fcfcfd] transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-50";

const QUICK_SHARES = [100, 200, 500, 1000] as const;

function normalizeCodeInput(raw: string): string {
  return raw.trim().toLowerCase().replace(/^(sh|sz|bj)/, "");
}

function formatPriceInput(price: number): string {
  if (!Number.isFinite(price) || price <= 0) return "";
  return price < 10 ? price.toFixed(3).replace(/0$/, "") : price.toFixed(2);
}

export default function UnifiedAddAsset({
  onAdded,
  existingCodes = [],
  existingHoldings = [],
}: {
  onAdded: (kind: "exchange" | "otc_fund") => void;
  existingCodes?: string[];
  existingHoldings?: ExistingHoldingInfo[];
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<UnifiedSearchHit[]>([]);
  const [searching, setSearching] = useState(false);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const [picked, setPicked] = useState<UnifiedSearchHit | null>(null);
  const [manualCode, setManualCode] = useState("");
  const [assetKind, setAssetKind] = useState<"exchange" | "otc_fund">("exchange");
  const [liveQuote, setLiveQuote] = useState<Quote | null>(null);
  const [quoteLoading, setQuoteLoading] = useState(false);

  // 场内股票 / ETF 字段
  const [cost, setCost] = useState("");
  const [shares, setShares] = useState("");
  const [source, setSource] = useState<"existing" | "today_buy">("existing");

  // 场外基金字段
  const [amount, setAmount] = useState("");

  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  const [dropdownStyle, setDropdownStyle] = useState<CSSProperties>({});
  const boxRef = useRef<HTMLDivElement>(null);
  const inputBoxRef = useRef<HTMLDivElement>(null);
  const sharesInputRef = useRef<HTMLInputElement>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const seq = useRef(0);
  const quoteSeq = useRef(0);
  const costRef = useRef(cost);
  costRef.current = cost;
  const listboxId = useId();

  useEffect(() => {
    function onDoc(e: MouseEvent) {
      const target = e.target as Node;
      if (boxRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  const updateDropdownPosition = useCallback(() => {
    const box = inputBoxRef.current;
    if (!box) return;
    const rect = box.getBoundingClientRect();
    const gap = 8;
    const inset = 8;
    const viewportWidth = window.innerWidth;
    const viewportHeight = window.innerHeight;
    const width = Math.max(260, Math.min(Math.max(rect.width, 320), viewportWidth - inset * 2));
    const left = Math.min(Math.max(rect.left, inset), viewportWidth - width - inset);
    const below = viewportHeight - rect.bottom - gap - inset;
    const above = rect.top - gap - inset;
    const openUp = below < 180 && above > below;
    const maxHeight = Math.max(140, Math.min(340, openUp ? above : below));

    setDropdownStyle(
      openUp
        ? {
            position: "fixed",
            left,
            bottom: viewportHeight - rect.top + gap,
            width,
            maxHeight,
            zIndex: 9999,
          }
        : {
            position: "fixed",
            left,
            top: rect.bottom + gap,
            width,
            maxHeight,
            zIndex: 9999,
          }
    );
  }, []);

  useEffect(() => {
    if (!open || hits.length === 0) return;
    updateDropdownPosition();
    window.addEventListener("resize", updateDropdownPosition);
    window.addEventListener("scroll", updateDropdownPosition, true);
    return () => {
      window.removeEventListener("resize", updateDropdownPosition);
      window.removeEventListener("scroll", updateDropdownPosition, true);
    };
  }, [open, hits.length, updateDropdownPosition]);

  const search = useCallback((value: string) => {
    const v = value.trim();
    if (!v) {
      setHits([]);
      setSearching(false);
      setOpen(false);
      return;
    }
    const my = ++seq.current;
    setSearching(true);
    api
      .get<{ results: UnifiedSearchHit[] }>(`/api/portfolio/search?q=${encodeURIComponent(v)}`)
      .then((d) => {
        if (my === seq.current) {
          setHits(d.results || []);
          setActive(0);
          setOpen(true);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (my === seq.current) setSearching(false);
      });
  }, []);

  useEffect(() => {
    if (picked && q === `${picked.name} (${picked.code})`) return;
    const t = window.setTimeout(() => search(q), 180);
    return () => window.clearTimeout(t);
  }, [q, picked, search]);

  const effectiveCode = picked?.code || manualCode;
  const normalizedEffectiveCode = normalizeCodeInput(effectiveCode);

  // 选中或输入完整 6 位场内代码时自动拉取实时报价，并按需预填成本价
  useEffect(() => {
    if (!effectiveCode || assetKind !== "exchange") {
      setLiveQuote(null);
      setQuoteLoading(false);
      return;
    }
    const my = ++quoteSeq.current;
    setQuoteLoading(true);
    api
      .get<{ quote: Quote }>(`/api/stock/${encodeURIComponent(effectiveCode)}/quote`)
      .then((res) => {
        if (my !== quoteSeq.current || !res?.quote) return;
        setLiveQuote(res.quote);
        if (!costRef.current.trim() && res.quote.price > 0) {
          setCost(formatPriceInput(res.quote.price));
        }
      })
      .catch(() => {
        if (my === quoteSeq.current) setLiveQuote(null);
      })
      .finally(() => {
        if (my === quoteSeq.current) setQuoteLoading(false);
      });
  }, [effectiveCode, assetKind]);

  function choose(hit: UnifiedSearchHit) {
    setPicked(hit);
    setManualCode(hit.code);
    setAssetKind(hit.asset_kind);
    setQ(`${hit.name} (${hit.code})`);
    setCost("");
    setOpen(false);
    setHits([]);
    setErr("");
    if (hit.asset_kind === "exchange") {
      window.setTimeout(() => sharesInputRef.current?.focus(), 20);
    }
  }

  function resetInput() {
    setQ("");
    setPicked(null);
    setManualCode("");
    setLiveQuote(null);
    setHits([]);
    setOpen(false);
    setErr("");
  }

  function onInputChange(value: string) {
    setQ(value);
    setPicked(null);
    setLiveQuote(null);
    const digits = value.replace(/\D/g, "");
    if (/^\d{6}$/.test(value.trim())) {
      setManualCode(value.trim());
      if (!isFundCode(value.trim())) {
        setAssetKind(hits.find((h) => h.code === value.trim())?.asset_kind ?? "exchange");
      } else {
        setAssetKind("exchange");
      }
    } else if (digits.length === 6) {
      setManualCode(digits);
    } else {
      setManualCode("");
    }
  }

  function onKey(e: React.KeyboardEvent) {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, hits.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter" && open && hits[active]) {
      e.preventDefault();
      choose(hits[active]);
    } else if (e.key === "Escape") {
      setOpen(false);
    }
  }

  const existingMatch = existingHoldings.find(
    (h) => normalizeCodeInput(h.code) === normalizedEffectiveCode
  );
  const isExistingHolding =
    assetKind === "exchange" &&
    !!normalizedEffectiveCode &&
    (Boolean(existingMatch) ||
      existingCodes.some((c) => normalizeCodeInput(c) === normalizedEffectiveCode));

  const parsedCost = parseFloat(cost);
  const parsedShares = parseFloat(shares);
  const estimatedCapital =
    assetKind === "exchange" &&
    Number.isFinite(parsedCost) &&
    parsedCost > 0 &&
    Number.isFinite(parsedShares) &&
    parsedShares > 0
      ? parsedCost * parsedShares
      : 0;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!effectiveCode) {
      setErr("请从下拉选择标的，或输入完整 6 位代码");
      return;
    }
    setBusy(true);
    setErr("");
    try {
      const targetName = picked?.name || liveQuote?.name || effectiveCode;
      if (assetKind === "otc_fund") {
        const amt = amount.trim() ? parseFloat(amount) : 0;
        if (Number.isNaN(amt) || amt < 0) {
          setErr("持有金额需为非负数字");
          setBusy(false);
          return;
        }
        await fundApi.add(effectiveCode, picked?.name || "", amt);
        setAmount("");
        resetInput();
        showToast(`已添加基金：${targetName} (${effectiveCode})`, "success");
        onAdded("otc_fund");
      } else {
        if (!cost || Number.isNaN(parsedCost) || parsedCost <= 0) {
          setErr("请输入有效成本价");
          setBusy(false);
          return;
        }
        await api.post("/api/portfolio/holdings", {
          code: effectiveCode,
          cost: parsedCost,
          shares: shares ? parseFloat(shares) : 0,
          source,
        });
        setCost("");
        setShares("");
        setSource("existing");
        resetInput();
        showToast(
          isExistingHolding
            ? `已合并加仓：${targetName} (${effectiveCode})`
            : `已添加持仓：${targetName} (${effectiveCode})`,
          "success"
        );
        onAdded("exchange");
      }
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "添加失败");
    } finally {
      setBusy(false);
    }
  }

  const dropdown =
    open && hits.length > 0
      ? createPortal(
          <ul
            ref={menuRef}
            id={listboxId}
            role="listbox"
            aria-label="统一资产搜索结果"
            style={dropdownStyle}
            className="overflow-auto rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] py-1 shadow-[var(--shadow-popover)]"
          >
            {hits.map((h, i) => (
              <li
                key={`${h.asset_kind}-${h.code}`}
                id={`${listboxId}-${h.asset_kind}-${h.code}`}
                role="option"
                aria-selected={i === active}
                onMouseEnter={() => setActive(i)}
                onMouseDown={(e) => {
                  e.preventDefault();
                  choose(h);
                }}
                className={`flex min-h-11 cursor-pointer items-center gap-2.5 px-3.5 py-2 transition-colors ${
                  i === active ? "bg-[var(--color-surface2)]" : ""
                }`}
              >
                <span className="tnum w-14 shrink-0 text-sm font-semibold text-[var(--color-ink)]">
                  {h.code}
                </span>
                <div className="min-w-0 flex-1">
                  <div className="truncate text-sm font-medium text-[var(--color-ink)]">{h.name}</div>
                  {h.sub_label && (
                    <div className="truncate text-[11px] text-[var(--color-ink-faint)]">
                      {h.sub_label}
                    </div>
                  )}
                </div>
                <span className="shrink-0 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-ink-soft)]">
                  {h.badge}
                </span>
              </li>
            ))}
          </ul>,
          document.body
        )
      : null;

  return (
    <Card className="p-4 sm:p-5">
      <div className="mb-2.5 flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-baseline gap-2">
          <h2 className="text-sm font-semibold text-[var(--color-ink)]">新增持仓</h2>
          <span className="text-xs text-[var(--color-ink-faint)]">
            支持代码 / 名称 / 拼音{searching ? " · 搜索中…" : ""}
          </span>
        </div>
        {effectiveCode && !picked && (
          <div className="inline-flex rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setAssetKind("exchange")}
              className={`min-h-8 rounded-full px-3 font-medium transition-colors ${
                assetKind === "exchange"
                  ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                  : "text-[var(--color-ink-soft)]"
              }`}
            >
              股票 / 场内ETF
            </button>
            <button
              type="button"
              onClick={() => setAssetKind("otc_fund")}
              className={`min-h-8 rounded-full px-3 font-medium transition-colors ${
                assetKind === "otc_fund"
                  ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                  : "text-[var(--color-ink-soft)]"
              }`}
            >
              场外基金
            </button>
          </div>
        )}
      </div>

      <form onSubmit={submit} className="grid grid-cols-1 gap-2.5 sm:flex sm:flex-wrap sm:items-center">
        <div className="sm:min-w-72 sm:flex-1">
          <div ref={boxRef} className="relative">
            <div ref={inputBoxRef} className="relative">
              <MagnifyingGlass
                size={17}
                className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
              />
              <input
                value={q}
                type="text"
                role="combobox"
                aria-label="搜索股票、ETF 或基金"
                aria-autocomplete="list"
                aria-expanded={open && hits.length > 0}
                aria-controls={listboxId}
                autoComplete="off"
                spellCheck={false}
                onChange={(e) => onInputChange(e.target.value)}
                onKeyDown={onKey}
                onFocus={() => hits.length > 0 && setOpen(true)}
                placeholder="搜股票 / ETF / 基金（代码、名称、拼音）"
                className={`${inputCls} w-full pr-9 pl-10`}
              />
              {q && (
                <button
                  type="button"
                  onClick={resetInput}
                  aria-label="清空已选标的"
                  className="absolute right-2 top-1/2 grid h-7 w-7 -translate-y-1/2 place-items-center rounded-full text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                >
                  <X size={14} />
                </button>
              )}
            </div>
          </div>
        </div>

        {assetKind === "otc_fund" ? (
          <input
            aria-label="持有金额(元)"
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            placeholder={picked?.nav != null ? `金额(元) · 净值 ${picked.nav}` : "持有金额(元，可留空)"}
            inputMode="decimal"
            className={`${inputCls} tnum w-full sm:w-44`}
          />
        ) : (
          <>
            <input
              aria-label="成本价"
              value={cost}
              onChange={(e) => setCost(e.target.value)}
              placeholder={quoteLoading ? "同步现价…" : "成本价"}
              inputMode="decimal"
              className={`${inputCls} tnum w-full sm:w-28`}
            />
            <input
              ref={sharesInputRef}
              aria-label="持仓股数"
              value={shares}
              onChange={(e) => setShares(e.target.value)}
              placeholder="股数"
              inputMode="numeric"
              className={`${inputCls} tnum w-full sm:w-24`}
            />
            <div className="grid grid-cols-2 rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] p-1 sm:flex">
              {(
                [
                  ["existing", "已有", "已有持仓：今日盈亏从昨收开始"],
                  ["today_buy", "今买", "今日买入：今日盈亏从录入成本开始"],
                ] as const
              ).map(([value, label, tip]) => (
                <button
                  key={value}
                  type="button"
                  title={tip}
                  aria-pressed={source === value}
                  onClick={() => setSource(value)}
                  className={`min-h-9 rounded-full px-3 text-xs font-medium transition-colors ${
                    source === value
                      ? "bg-[var(--color-ink)] text-[var(--color-bg)]"
                      : "text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </>
        )}

        <button type="submit" disabled={busy || !effectiveCode} className={primaryBtnCls}>
          <Plus size={15} weight="bold" />
          {busy ? "添加中…" : "添加"}
        </button>
      </form>

      {/* 选中个股后的实时参考与快捷录入条 */}
      {assetKind === "exchange" && (liveQuote || effectiveCode) && (
        <div className="mt-2.5 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/70 px-3 py-2 text-xs">
          <div className="flex flex-wrap items-center gap-2">
            {liveQuote ? (
              <>
                <span className="font-semibold text-[var(--color-ink)]">
                  {liveQuote.name} ({effectiveCode})
                </span>
                <span className={`tnum font-semibold ${dirColor(liveQuote.change_pct)}`}>
                  现价 {fmtNum(liveQuote.price)} ({fmtPct(liveQuote.change_pct)})
                </span>
                <button
                  type="button"
                  onClick={() => setCost(formatPriceInput(liveQuote.price))}
                  className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-ink)] hover:border-[var(--color-ink)]"
                >
                  现价
                </button>
                {liveQuote.last_close > 0 && (
                  <button
                    type="button"
                    onClick={() => setCost(formatPriceInput(liveQuote.last_close))}
                    className="rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-0.5 text-[11px] font-medium text-[var(--color-ink-soft)] hover:border-[var(--color-ink)] hover:text-[var(--color-ink)]"
                  >
                    昨收 {fmtNum(liveQuote.last_close)}
                  </button>
                )}
              </>
            ) : (
              <span className="text-[var(--color-ink-faint)]">
                {quoteLoading ? "同步参考价…" : effectiveCode}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-1.5">
            {QUICK_SHARES.map((qty) => (
              <button
                key={qty}
                type="button"
                onClick={() => setShares(String(qty))}
                className={`tnum rounded-full border px-2.5 py-0.5 text-[11px] font-medium transition-colors ${
                  shares === String(qty)
                    ? "border-[var(--color-ink)] bg-[var(--color-ink)] text-[var(--color-bg)]"
                    : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-ink)] hover:text-[var(--color-ink)]"
                }`}
              >
                {qty}股
              </button>
            ))}
            {estimatedCapital > 0 && (
              <span className="tnum ml-1 font-medium text-[var(--color-ink)]">
                约 {fmtMoney(estimatedCapital)}
              </span>
            )}
          </div>
        </div>
      )}

      {isExistingHolding && (
        <p className="mt-2 text-xs text-[var(--color-gold)]">
          {existingMatch
            ? `已持仓 ${existingMatch.shares} 股（成本 ${fmtNum(existingMatch.cost)}），提交将自动加权合并`
            : "已在持仓中，提交将自动加权合并"}
        </p>
      )}
      {err && <p className="mt-2 text-sm text-[var(--color-up)]">{err}</p>}
      {dropdown}
    </Card>
  );
}
