import { useEffect, useMemo, useState, Fragment } from "react";
import { Link, useSearchParams } from "react-router-dom";
import {
  ArrowsClockwise,
  BellRinging,
  CaretDown,
  Pause,
  PencilSimple,
  Play,
  Plus,
  Trash,
  X,
} from "@phosphor-icons/react";
import { api, ApiError } from "../api/client";
import { useFetch } from "../lib/useFetch";
import { isTradingHours } from "../lib/trading";
import { Card, CardHead, EmptyState, ErrorBox, Loading, Pill } from "../components/ui";
import StockSearch, { type Hit } from "../components/StockSearch";
import StockLink from "../components/StockLink";
import { dirColor, fmtNum, fmtPct } from "../lib/format";
import BatchAddForm from "./alerts/BatchAddForm";
import DailyWatchBoard, { type AlertDashboardResp } from "./alerts/DailyWatchBoard";
import PriceAxis, {
  type PriceBand,
  type PriceMarker,
  type PriceMarkerKind,
} from "./alerts/PriceAxis";

// 现价跟随盯盘引擎 5s 刷新；触发时间线变化较慢，独立 15s 刷新。
const RULES_REFRESH_MS = 5000;
const EVENTS_REFRESH_MS = 15000;

export interface PushManageRow {
  code: string;
  name: string;
  roles: string[];
  rule_total: number;
  rule_active: number;
  recurring_manual: boolean;
  pushed_today: number;
  last_push_at: string | null;
  muted: boolean;
}

export interface PushManageResp {
  ok: boolean;
  date: string;
  rows: PushManageRow[];
}

export interface AlertRule {
  id: number;
  code: string;
  name: string;
  source: string;
  line: string;
  direction: string;
  price_level: number;
  tolerance?: number;
  confirm: string;
  auto_level?: number;
  recurring?: number;
  status: string;
  fired_at: string | null;
  fired_price: number | null;
  note: string | null;
  notify?: number;
  confirm_bars?: number;
  watching_at?: string | null;
  confirmed_bars?: number;
  plan_managed?: number;
  created_at?: string;
}

interface AlertEvent {
  id: number;
  code: string;
  name: string;
  line: string;
  direction: string;
  price_level: number;
  fired_price: number | null;
  fired_at: string;
  confirmed: number;
}

interface RulesResp {
  date: string;
  rows: AlertRule[];
  quotes: Record<
    string,
    {
      price: number | null;
      change_pct: number | null;
      open?: number | null;
      last_close?: number | null;
      gap_pct?: number | null;
    }
  >;
  plans?: StockPlan[];
  summary?: {
    holding_count: number;
    watchlist_count: number;
    data_pending_count: number;
  };
}

interface StockPlan {
  code: string;
  name: string;
  role: "holding" | "journal";
  role_label: string;
  category: string;
  label: string;
  reason: string;
  next_action: string;
  price: number | null;
  change_pct: number | null;
  open: number | null;
  last_close: number | null;
  gap_pct: number | null;
  gap_limit: number | null;
  confirm_bars: number;
  confirmed_bars: number;
  watching_at: string | null;
  levels: {
    s1?: number;
    s2?: number;
    ma5?: number;
    buy_lo?: number;
    buy_hi?: number;
  };
  rule_ids: number[];
  notified_today: string[];
}

interface EventsResp {
  date: string;
  rows: AlertEvent[];
}

interface RuleMutationResp {
  ok: boolean;
  rule: AlertRule;
}

const LINE_LABEL: Record<string, string> = {
  s1: "买点线",
  s2: "最后一道线",
  ma5: "减仓线",
  custom: "自设提醒价",
  pct: "涨跌幅",
};

function lineLabel(item: { line: string; direction: string }): string {
  if (item.line === "buy_zone") {
    return item.direction === "cross_above" ? "买入区间上沿" : "买入区间下沿";
  }
  return LINE_LABEL[item.line] ?? item.line;
}

function ruleMarkerKind(rule: Pick<AlertRule, "line" | "direction">): PriceMarkerKind | null {
  if (rule.line === "s1" || rule.line === "buy_zone") return "buy";
  if (rule.line === "ma5") return "reduce";
  if (rule.line === "s2") return "stop";
  if (rule.line === "custom") return "custom";
  return null;
}

function ruleMarkers(rules: AlertRule[]): PriceMarker[] {
  return rules.flatMap((rule) => {
    const kind = ruleMarkerKind(rule);
    if (!kind) return [];
    return [{
      id: `rule-${rule.id}`,
      label: lineLabel(rule),
      price: rule.price_level,
      kind,
      muted: rule.status === "paused" || rule.status === "expired",
    }];
  });
}

function ruleBand(rules: AlertRule[]): PriceBand | null {
  const lower = rules.find(
    (rule) => rule.line === "buy_zone" && rule.direction === "touch",
  );
  const upper = rules.find(
    (rule) => rule.line === "buy_zone" && rule.direction === "cross_above",
  );
  if (!lower || !upper) return null;
  const lo = Math.min(lower.price_level, upper.price_level);
  const hi = Math.max(lower.price_level, upper.price_level);
  return { lo, hi, label: "买入区间" };
}

/** pct 线的方向语义是跌达/涨达（阈值百分数），价位线仍是跌破/触及/涨破 */
function directionLabel(item: { line: string; direction: string }): string {
  if (item.line === "pct") {
    return item.direction === "break_below" ? "跌达" : "涨达";
  }
  return DIRECTION_LABEL[item.direction] ?? item.direction;
}

/** 线位列文案：价位线数字、pct 线 "±3%" */
function levelText(item: { line: string; price_level: number }): string {
  if (item.line === "pct") return `${item.price_level}%`;
  return fmtNum(item.price_level);
}

/** 距离列：价位线 = 现价距线位%（|距离|<1% 高亮）；pct 线 = 当前涨跌幅（已越阈高亮） */
function DistanceCell({
  rule,
  price,
  changePct,
}: {
  rule: AlertRule;
  price: number | null;
  changePct: number | null;
}) {
  let text = "—";
  let near = false;
  if (rule.line === "pct") {
    if (changePct != null) {
      text = `${changePct > 0 ? "+" : ""}${changePct.toFixed(1)}%`;
      near =
        rule.direction === "break_below"
          ? changePct <= -rule.price_level
          : changePct >= rule.price_level;
    }
  } else if (price != null && price > 0) {
    const dist = ((price - rule.price_level) / rule.price_level) * 100;
    text = `${dist > 0 ? "+" : ""}${dist.toFixed(1)}%`;
    near = Math.abs(dist) < 1;
  }
  return (
    <span
      className={
        near ? "font-medium text-[var(--color-accent-strong)]" : "text-[var(--color-ink-soft)]"
      }
    >
      {text}
    </span>
  );
}

const DIRECTION_LABEL: Record<string, string> = {
  break_below: "跌破",
  touch: "触及",
  cross_above: "涨破",
};

/** 合并行内的单条规则 chip：线型·方向·线位·距离 + 状态/触发时间 + 行内操作。
 * 同一股的多条规则在盯盘指标列并排换行，一股一行。 */
function RuleChip({
  rule,
  price,
  changePct,
  busy,
  onPauseToggle,
  onEdit,
  onDelete,
}: {
  rule: AlertRule;
  price: number | null;
  changePct: number | null;
  busy: boolean;
  onPauseToggle: (rule: AlertRule) => void;
  onEdit: (rule: AlertRule) => void;
  onDelete: (rule: AlertRule) => void;
}) {
  const manual = rule.source === "manual" && rule.plan_managed !== 1;
  const manualEditable = rule.source === "manual";
  const planManaged = rule.source === "manual" && rule.plan_managed === 1;
  const holding = rule.source === "holding";
  const actionable = rule.status === "armed" || rule.status === "paused";
  // 状态编码进 chip 底色/文字：触发=红、观察中=主题色、静音/过期降透明度
  const tone =
    rule.status === "fired"
      ? "border-[var(--color-up)]/35 bg-[var(--color-up)]/10"
      : rule.status === "watching"
        ? "border-[var(--color-accent)]/40 bg-[var(--color-accent)]/10"
        : "border-[var(--color-line-soft)] bg-[var(--color-surface2)]/50";
  return (
    <span
      title={rule.note || undefined}
      className={`inline-flex max-w-full flex-wrap items-center gap-x-1.5 gap-y-1 rounded-lg border px-2 py-1 text-xs [&>span]:shrink-0 [&>span]:whitespace-nowrap ${tone} ${
        rule.status === "paused" || rule.status === "expired" ? "opacity-60" : ""
      }`}
    >
      {manual && <Pill>手动</Pill>}
      {planManaged && <Pill>手动计划</Pill>}
      {holding && <Pill tone="accent">持仓</Pill>}
      {manual && rule.recurring === 0 && <Pill tone="gold">仅今日</Pill>}
      <span className="font-medium text-[var(--color-ink-soft)]">{lineLabel(rule)}</span>
      <span className="text-[var(--color-ink-faint)]">{directionLabel(rule)}</span>
      <span className="tnum text-[var(--color-ink)]">{levelText(rule)}</span>
      {rule.line === "pct" ? (
        <span className="text-[var(--color-ink-faint)]">
          现
          <DistanceCell rule={rule} price={price} changePct={changePct} />
        </span>
      ) : (
        <span className="text-[var(--color-ink-faint)]">
          （<DistanceCell rule={rule} price={price} changePct={changePct} />）
        </span>
      )}
      {rule.status === "fired" && (
        <span className="tnum text-[var(--color-up)]">已触发 {fmtTime(rule.fired_at)}</span>
      )}
      {rule.status === "watching" && (
        <span className="text-[var(--color-accent-strong)]">观察中</span>
      )}
      {rule.status === "paused" && (
        <span className="text-[var(--color-gold)]">{manualEditable ? "已暂停" : "已静音"}</span>
      )}
      {rule.status === "expired" && <span className="text-[var(--color-ink-faint)]">已过期</span>}
      {actionable && (
        <span className="ml-0.5 flex items-center gap-0.5">
          <button
            onClick={() => onPauseToggle(rule)}
            disabled={busy}
            title={
              manualEditable
                ? rule.status === "paused"
                  ? "恢复"
                  : planManaged
                    ? "暂停这条自动计划线（明天仍会按最新数据重建）"
                    : "暂停"
                : rule.status === "paused"
                  ? "恢复（明日同步自动重挂）"
                  : "观察池规则仅支持当日静音：静音今日不评，明日同步自动恢复"
            }
            aria-label={`${rule.name} ${lineLabel(rule)} ${
              rule.status === "paused" ? "恢复" : manualEditable ? "暂停" : "静音"
            }`}
            className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-50"
          >
            {rule.status === "paused" ? (
              <Play size={11} weight="bold" />
            ) : (
              <Pause size={11} weight="bold" />
            )}
          </button>
          {manualEditable && (
            <button
              onClick={() => onEdit(rule)}
              disabled={busy}
              title={planManaged ? "接管为自定规则后修改" : "修改规则"}
              aria-label={`修改 ${rule.name} ${lineLabel(rule)}`}
              className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <PencilSimple size={11} weight="bold" />
            </button>
          )}
          {manualEditable && (
            <button
              onClick={() => onDelete(rule)}
              disabled={busy}
              title={planManaged ? "删除这条自动线，之后不再自动生成" : "删除"}
              aria-label={`删除 ${rule.name} ${lineLabel(rule)}`}
              className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-up)]/10 hover:text-[var(--color-up)] disabled:cursor-not-allowed disabled:opacity-50"
            >
              <Trash size={11} weight="bold" />
            </button>
          )}
        </span>
      )}
    </span>
  );
}

function fmtTime(iso: string | null): string {
  if (!iso) return "-";
  return iso.slice(11, 19) || iso;
}

const PLAN_TONE: Record<string, string> = {
  sell: "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]",
  reduce: "border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
  add: "border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]",
  buy_signal: "border-[var(--color-up)]/35 bg-[var(--color-up-soft)] text-[var(--color-up)]",
  pending_buy: "border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]",
  hold: "border-[var(--color-down)]/35 bg-[var(--color-down-soft)] text-[var(--color-down)]",
  avoid: "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
  wait: "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]",
  data_pending: "border-[var(--color-gold)]/35 bg-[var(--color-gold-soft)] text-[var(--color-gold)]",
};

function PlanRow({ plan }: { plan: StockPlan }) {
  const progress =
    plan.confirm_bars > 1 && plan.category === "pending_buy"
      ? ` · 站稳 ${plan.confirmed_bars}/${plan.confirm_bars}`
      : "";
  return (
    <StockLink
      code={plan.code}
      name={plan.name}
      className="grid gap-3 border-t border-[var(--color-line-soft)] px-4 py-4 transition-colors hover:bg-[var(--color-surface2)]/45 focus-visible:outline-2 md:grid-cols-[minmax(150px,1.05fr)_minmax(112px,.75fr)_minmax(145px,.95fr)_minmax(210px,1.45fr)] md:items-center md:px-5"
    >
      <div className="min-w-0">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
          <span className="font-medium text-[var(--color-ink)]">{plan.name}</span>
          <span className="tnum text-xs text-[var(--color-ink-faint)]">{plan.code}</span>
        </div>
        <div className="mt-1 text-xs text-[var(--color-ink-faint)]">
          {plan.role_label}
          {plan.gap_limit != null && ` · 高开不追 ${fmtNum(plan.gap_limit, 1)}%`}
        </div>
      </div>

      <div className="flex items-baseline gap-2 md:block md:text-right">
        <span className="tnum text-base font-semibold text-[var(--color-ink)]">
          {plan.price != null ? fmtNum(plan.price) : "暂无"}
        </span>
        <span className={`tnum text-xs ${dirColor(plan.change_pct)} md:ml-2`}>
          {fmtPct(plan.change_pct, 1)}
        </span>
      </div>

      <div className="grid grid-cols-2 gap-2 text-xs md:block md:space-y-1">
        <div className="text-[var(--color-ink-faint)]">
          今开{" "}
          <span className="tnum text-[var(--color-ink-soft)]">
            {plan.open != null ? fmtNum(plan.open) : "—"}
          </span>
        </div>
        <div className="text-[var(--color-ink-faint)] md:text-right">
          高开{" "}
          <span className={`tnum ${dirColor(plan.gap_pct)}`}>
            {plan.gap_pct != null ? fmtPct(plan.gap_pct, 1) : "—"}
          </span>
        </div>
      </div>

      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`inline-flex shrink-0 items-center rounded-md border px-2 py-0.5 text-xs font-medium ${
              PLAN_TONE[plan.category] ?? PLAN_TONE.wait
            }`}
          >
            {plan.label}
            {progress}
          </span>
          {plan.notified_today.map((label) => (
            <Pill key={label} tone="gold">
              今日已提醒{label}
            </Pill>
          ))}
        </div>
        <p className="mt-2 text-sm leading-5 text-[var(--color-ink-soft)]">
          {plan.next_action}
        </p>
        <p className="mt-0.5 text-xs leading-5 text-[var(--color-ink-faint)]">
          {plan.reason}
        </p>
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-xs text-[var(--color-ink-faint)]">
          {plan.levels.s1 != null && <span>买点线 {fmtNum(plan.levels.s1)}</span>}
          {plan.levels.s2 != null && <span>最后一道线 {fmtNum(plan.levels.s2)}</span>}
          {plan.levels.ma5 != null && <span>减仓线 {fmtNum(plan.levels.ma5)}</span>}
          {plan.levels.buy_lo != null && plan.levels.buy_hi != null && (
            <span>
              买入 {fmtNum(plan.levels.buy_lo)}~{fmtNum(plan.levels.buy_hi)}
            </span>
          )}
        </div>
      </div>
    </StockLink>
  );
}

export function TodayPlans({
  plans,
  summary,
  syncing,
  detailsOpen,
  onSync,
  onToggleDetails,
}: {
  plans: StockPlan[];
  summary?: RulesResp["summary"];
  syncing: boolean;
  detailsOpen: boolean;
  onSync: () => void;
  onToggleDetails: () => void;
}) {
  const holdings = plans.filter((plan) => plan.role === "holding");
  const watchlist = plans.filter((plan) => plan.role === "journal");
  return (
    <Card>
      <CardHead
        title="今日计划"
        desc="持仓看加仓、先减和最后一道线；观察股只提示第一批买点。分类随行情变化，不额外推送。"
        right={
          <div className="flex flex-wrap items-center gap-2">
            {summary && (
              <span className="text-xs text-[var(--color-ink-faint)]">
                持仓 {summary.holding_count} · 观察 {summary.watchlist_count}
                {summary.data_pending_count > 0 &&
                  ` · 待确认 ${summary.data_pending_count}`}
              </span>
            )}
            <button
              onClick={onSync}
              disabled={syncing}
              title="把当前持仓同步到今日计划，不会发送 Bark"
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3 text-sm font-medium text-white transition-colors hover:bg-[var(--color-accent-strong)] disabled:cursor-not-allowed disabled:opacity-60"
            >
              <ArrowsClockwise
                size={15}
                weight="bold"
                className={syncing ? "animate-spin" : ""}
              />
              {syncing ? "同步中" : "同步持仓"}
            </button>
            <button
              onClick={onToggleDetails}
              aria-expanded={detailsOpen}
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg border border-[var(--color-line)] px-3 text-sm text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
            >
              规则明细
              <CaretDown
                size={13}
                weight="bold"
                className={`transition-transform ${detailsOpen ? "rotate-180" : ""}`}
              />
            </button>
          </div>
        }
      />
      {plans.length === 0 ? (
        <EmptyState label="今日暂无股票计划。收盘日报生成后会自动纳入观察池，当前持仓可点“同步持仓”。" />
      ) : (
        <div>
          {holdings.length > 0 && (
            <section aria-labelledby="holding-plans-title">
              <div className="flex items-center justify-between bg-[var(--color-surface2)]/55 px-4 py-2.5 sm:px-5">
                <h3
                  id="holding-plans-title"
                  className="text-xs font-semibold text-[var(--color-ink-soft)]"
                >
                  持仓计划
                </h3>
                <span className="tnum text-xs text-[var(--color-ink-faint)]">
                  {holdings.length} 只
                </span>
              </div>
              {holdings.map((plan) => (
                <PlanRow key={plan.code} plan={plan} />
              ))}
            </section>
          )}
          {watchlist.length > 0 && (
            <section aria-labelledby="watch-plans-title">
              <div className="flex items-center justify-between border-t border-[var(--color-line)] bg-[var(--color-surface2)]/55 px-4 py-2.5 sm:px-5">
                <h3
                  id="watch-plans-title"
                  className="text-xs font-semibold text-[var(--color-ink-soft)]"
                >
                  观察计划
                </h3>
                <span className="tnum text-xs text-[var(--color-ink-faint)]">
                  {watchlist.length} 只
                </span>
              </div>
              {watchlist.map((plan) => (
                <PlanRow key={plan.code} plan={plan} />
              ))}
            </section>
          )}
        </div>
      )}
    </Card>
  );
}

const RULE_STATUS_LABEL: Record<string, string> = {
  armed: "在盯",
  watching: "带内复核",
  fired: "已触发",
  paused: "已暂停",
  expired: "已过期",
};

/** 规则详情面板：规则表行点击展开——完整参数 + 今日该股触发事件 */
function RuleEditForm({
  rule,
  rules,
  quote,
  busy,
  onCancel,
  onSave,
}: {
  rule: AlertRule;
  rules: AlertRule[];
  quote?: { price: number | null; change_pct: number | null };
  busy: boolean;
  onCancel: () => void;
  onSave: (rule: AlertRule, body: Record<string, unknown>) => Promise<boolean>;
}) {
  const planManaged = rule.plan_managed === 1;
  const [price, setPrice] = useState(String(rule.price_level));
  const [tolerancePct, setTolerancePct] = useState(
    rule.line === "pct" || rule.tolerance == null
      ? ""
      : (rule.tolerance * 100).toFixed(2),
  );
  const [note, setNote] = useState(rule.note ?? "");
  const [direction, setDirection] = useState(rule.direction);
  // 自动计划线原本只在当日有效；接管为自定规则时默认长期保留，
  // 用户仍可主动改为“仅今日”。
  const [recurring, setRecurring] = useState(planManaged || rule.recurring !== 0);
  const [err, setErr] = useState("");
  const editedLevel = Number(price);
  const previewRules = rules.map((item) =>
    item.id === rule.id
      ? {
          ...item,
          price_level: Number.isFinite(editedLevel) && editedLevel > 0
            ? editedLevel
            : item.price_level,
          direction,
        }
      : item,
  );
  const previewBand = ruleBand(previewRules);
  const previewMarkers = ruleMarkers(
    previewBand
      ? previewRules.filter((item) => item.line !== "buy_zone")
      : previewRules,
  );

  async function save() {
    const level = Number(price);
    if (!price.trim() || !Number.isFinite(level) || level <= 0) {
      setErr(rule.line === "pct" ? "涨跌幅阈值必须大于 0" : "线位必须大于 0");
      return;
    }
    if (rule.line === "pct" && level > 100) {
      setErr("涨跌幅阈值不能超过 100%");
      return;
    }
    const body: Record<string, unknown> = {
      price_level: level,
      note: note.trim(),
      recurring,
    };
    if (rule.line !== "pct") {
      const rawTolerance = tolerancePct.trim();
      if (rawTolerance) {
        const pct = Number(rawTolerance);
        if (!Number.isFinite(pct) || pct <= 0 || pct > 5) {
          setErr("容差需在 (0, 5]% 区间");
          return;
        }
        body.tolerance = pct / 100;
      }
    }
    if (rule.line === "custom") {
      body.direction = direction;
    }
    if (planManaged) {
      body.materialize_plan = true;
    }
    setErr("");
    const saved = await onSave(rule, body);
    if (!saved) setErr("保存失败，请查看页面顶部提示");
  }

  return (
    <div className="mt-2 rounded-lg border border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)]/35 p-3">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div>
          <p className="text-xs font-semibold text-[var(--color-ink)]">
            修改 {lineLabel(rule)}
          </p>
          <p className="mt-0.5 text-[11px] leading-4 text-[var(--color-ink-faint)]">
            {planManaged
              ? "保存后会接管为长期自定规则，不再随每日参考数据自动刷新"
              : "修改后按这个价位长期保留，可直接在轴上比较与现价的距离"}
          </p>
        </div>
        <button
          type="button"
          onClick={onCancel}
          className="grid h-6 w-6 place-items-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
          aria-label="关闭编辑"
        >
          <X size={12} />
        </button>
      </div>

      <div className="mt-3">
        <PriceAxis
          price={quote?.price}
          markers={previewMarkers}
          band={previewBand}
          rangeLabel="修改后位置"
          compact
        />
      </div>

      <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-[minmax(110px,.7fr)_minmax(130px,.8fr)_minmax(180px,1.5fr)]">
        <label className="text-[11px] text-[var(--color-ink-faint)]">
          {rule.line === "pct" ? "阈值 %" : "线位"}
          <input
            value={price}
            onChange={(event) => setPrice(event.target.value)}
            inputMode="decimal"
            className={`${INPUT_CLS} mt-1 w-full`}
            aria-label={`${lineLabel(rule)}线位`}
          />
        </label>
        {rule.line !== "pct" && (
          <label className="text-[11px] text-[var(--color-ink-faint)]">
            容差 %
            <input
              value={tolerancePct}
              onChange={(event) => setTolerancePct(event.target.value)}
              inputMode="decimal"
              placeholder="默认 0.25"
              className={`${INPUT_CLS} mt-1 w-full`}
              aria-label="触发容差百分比"
            />
          </label>
        )}
        <label className="text-[11px] text-[var(--color-ink-faint)]">
          备注
          <input
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="例如：回踩加仓、成本价"
            className={`${INPUT_CLS} mt-1 w-full`}
            aria-label="规则备注"
          />
        </label>
        {rule.line === "custom" && (
          <label className="text-[11px] text-[var(--color-ink-faint)]">
            触发方向
            <select
              value={direction}
              onChange={(event) => setDirection(event.target.value)}
              className={`${INPUT_CLS} mt-1 w-full`}
            >
              <option value="break_below">跌破</option>
              <option value="touch">触及</option>
              <option value="cross_above">涨破</option>
            </select>
          </label>
        )}
        <label className="text-[11px] text-[var(--color-ink-faint)]">
          有效期
          <select
            value={recurring ? "long" : "today"}
            onChange={(event) => setRecurring(event.target.value === "long")}
            className={`${INPUT_CLS} mt-1 w-full`}
          >
            <option value="long">长期有效</option>
            <option value="today">仅今日</option>
          </select>
        </label>
      </div>

      {err && <p className="mt-2 text-xs text-[var(--color-up)]">{err}</p>}
      <div className="mt-3 flex flex-wrap justify-end gap-2">
        <button
          type="button"
          onClick={onCancel}
          className="rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
        >
          取消
        </button>
        <button
          type="button"
          onClick={() => void save()}
          disabled={busy}
          className="rounded-lg bg-[var(--color-accent)] px-4 py-1.5 text-xs font-medium text-white disabled:opacity-60"
        >
          {busy ? "保存中…" : planManaged ? "接管并保存" : "保存修改"}
        </button>
      </div>
    </div>
  );
}

function RuleDetailPanel({
  rules,
  events,
  quote,
  editingId,
  busyId,
  onStartEdit,
  onCancelEdit,
  onSaveEdit,
  onDelete,
  onPauseToggle,
}: {
  rules: AlertRule[];
  events: AlertEvent[];
  quote?: { price: number | null; change_pct: number | null };
  editingId: number | null;
  busyId: number | null;
  onStartEdit: (rule: AlertRule) => void;
  onCancelEdit: () => void;
  onSaveEdit: (rule: AlertRule, body: Record<string, unknown>) => Promise<boolean>;
  onDelete: (rule: AlertRule) => void;
  onPauseToggle: (rule: AlertRule) => void;
}) {
  const head = rules[0];
  const band = ruleBand(rules);
  const markers = ruleMarkers(
    band ? rules.filter((rule) => rule.line !== "buy_zone") : rules,
  );
  return (
    <div className="space-y-4">
      {markers.length > 0 || band ? (
        <div className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] px-3 py-2.5">
          <PriceAxis
            price={quote?.price}
            markers={markers}
            band={band}
            rangeLabel="今日规则价位"
            hint="横轴从左到右价格升高；修改规则时这里会实时预览。"
          />
        </div>
      ) : null}

      <div className="grid gap-2 md:grid-cols-2">
        {rules.map((r) => {
          const editable = r.source === "manual";
          const actionable = r.status === "armed" || r.status === "paused";
          return (
            <div
              key={r.id}
              className="min-w-0 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3"
            >
              <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-line-soft)] pb-2">
                <span className="text-sm font-semibold text-[var(--color-ink)]">
                  {lineLabel(r)} · {directionLabel(r)}
                </span>
                <span className="tnum text-sm text-[var(--color-ink-soft)]">{levelText(r)}</span>
                <Pill
                  tone={
                    r.status === "fired" ? "up"
                      : r.status === "watching" ? "accent"
                      : r.status === "paused" ? "gold" : "default"
                  }
                >
                  {RULE_STATUS_LABEL[r.status] ?? r.status}
                </Pill>
                {r.source === "manual" && r.plan_managed !== 1 && <Pill>手动</Pill>}
                {r.source === "manual" && r.plan_managed === 1 && <Pill>自动计划</Pill>}
                {r.source === "holding" && <Pill tone="accent">持仓</Pill>}
                {r.source === "journal" && <Pill>观察池</Pill>}
                <span className="ml-auto flex items-center gap-1">
                  {actionable && (
                    <button
                      type="button"
                      onClick={() => onPauseToggle(r)}
                      disabled={busyId === r.id}
                      className="grid h-7 w-7 place-items-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)] disabled:opacity-50"
                      title={r.status === "paused" ? "恢复" : r.source === "manual" ? "暂停" : "静音今日"}
                      aria-label={`${r.status === "paused" ? "恢复" : "暂停"} ${r.name} ${lineLabel(r)}`}
                    >
                      {r.status === "paused" ? <Play size={12} /> : <Pause size={12} />}
                    </button>
                  )}
                  {editable && (
                    <button
                      type="button"
                      onClick={() => onStartEdit(r)}
                      disabled={busyId === r.id}
                      className="grid h-7 w-7 place-items-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)] disabled:opacity-50"
                      title="修改规则"
                      aria-label={`修改 ${r.name} ${lineLabel(r)}`}
                    >
                      <PencilSimple size={12} />
                    </button>
                  )}
                  {editable && (
                    <button
                      type="button"
                      onClick={() => onDelete(r)}
                      disabled={busyId === r.id}
                      className="grid h-7 w-7 place-items-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-up)]/10 hover:text-[var(--color-up)] disabled:opacity-50"
                      title={r.plan_managed === 1 ? "删除这条自动线，之后不再自动生成" : "删除"}
                      aria-label={`删除 ${r.name} ${lineLabel(r)}`}
                    >
                      <Trash size={12} />
                    </button>
                  )}
                </span>
              </div>
              <dl className="mt-2 grid grid-cols-2 gap-x-4 gap-y-1.5 text-xs sm:grid-cols-3">
                <div>
                  <dt className="text-[var(--color-ink-faint)]">容差</dt>
                  <dd className="tnum text-[var(--color-ink-soft)]">
                    {r.line === "pct" ? "—" : r.tolerance != null ? `${(r.tolerance * 100).toFixed(2)}%` : "—"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--color-ink-faint)]">确认方式</dt>
                  <dd className="text-[var(--color-ink-soft)]">
                    {r.confirm === "tick"
                      ? "瞬时触发"
                      : `分钟确认 ${r.confirm_bars ?? 2} 根`}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--color-ink-faint)]">线位来源</dt>
                  <dd className="text-[var(--color-ink-soft)]">
                    {r.source === "manual" && r.plan_managed === 1
                      ? "每日参考计划"
                      : r.line === "custom" || r.line === "pct"
                        ? "手动设定"
                        : r.auto_level ? "每日自动重算" : "手动设定"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--color-ink-faint)]">生效范围</dt>
                  <dd className="text-[var(--color-ink-soft)]">
                    {r.source === "manual"
                      ? r.plan_managed === 1
                        ? "当日（每日重算）"
                        : r.recurring === 0 ? "仅今日" : "跨日保留"
                      : "当日（每日同步生成）"}
                  </dd>
                </div>
                <div>
                  <dt className="text-[var(--color-ink-faint)]">推送</dt>
                  <dd className="text-[var(--color-ink-soft)]">{r.notify === 0 ? "静默（仅记录）" : "Bark 推送"}</dd>
                </div>
                <div>
                  <dt className="text-[var(--color-ink-faint)]">触发记录</dt>
                  <dd className="tnum text-[var(--color-ink-soft)]">
                    {r.fired_at
                      ? `${fmtTime(r.fired_at)} @ ${fmtNum(r.fired_price)}`
                      : "今日未触发"}
                  </dd>
                </div>
              </dl>
              {r.note && (
                <p className="mt-2 rounded bg-[var(--color-surface2)]/60 px-2 py-1.5 text-xs text-[var(--color-ink-soft)]">
                  {r.note}
                </p>
              )}
              {!editable && (
                <p className="mt-2 text-[10px] leading-4 text-[var(--color-ink-faint)]">
                  日报/持仓自动线跟随对应来源刷新；可暂停，不在这里改价。
                </p>
              )}
              {editingId === r.id && (
                <RuleEditForm
                  rule={r}
                  rules={rules}
                  quote={quote}
                  busy={busyId === r.id}
                  onCancel={onCancelEdit}
                  onSave={onSaveEdit}
                />
              )}
            </div>
          );
        })}
      </div>

      <div>
        <p className="mb-2 text-xs font-medium text-[var(--color-ink-faint)]">
          今日触发事件（含分钟复核否决）
        </p>
        {events.length === 0 ? (
          <p className="text-xs text-[var(--color-ink-faint)]">今日暂无触发</p>
        ) : (
          <ul className="space-y-1.5">
            {events.map((e) => (
              <li key={e.id} className="flex flex-wrap items-center gap-x-3 text-xs">
                <span className="tnum text-[var(--color-ink-faint)]">{fmtTime(e.fired_at)}</span>
                <span className="text-[var(--color-ink-soft)]">
                  {lineLabel(e)} · {directionLabel(e)}
                </span>
                <span className="tnum text-[var(--color-ink-soft)]">
                  线位 {levelText(e)} → {fmtNum(e.fired_price)}
                </span>
                {e.confirmed === 0 && <Pill tone="gold">未确认</Pill>}
              </li>
            ))}
          </ul>
        )}
      </div>

      <div className="flex items-center justify-between gap-3 border-t border-[var(--color-line-soft)] pt-3 text-xs">
        <span className="tnum text-[var(--color-ink-faint)]">
          现价 {quote?.price != null ? fmtNum(quote.price) : "—"}
          {quote?.change_pct != null ? `（${fmtPct(quote.change_pct, 1)}）` : ""}
        </span>
        <StockLink
          code={head.code}
          name={head.name}
          className="font-medium text-[var(--color-accent-strong)] transition-colors hover:text-[var(--color-accent)]"
        >
          查看 {head.name} 详情 →
        </StockLink>
      </div>
    </div>
  );
}

function RuleGroupCard({
  rules,
  quote,
  events,
  selected,
  expanded,
  editingId,
  busyId,
  onToggleSelected,
  onToggleExpanded,
  onEdit,
  onCancelEdit,
  onSaveEdit,
  onDelete,
  onPauseToggle,
}: {
  rules: AlertRule[];
  quote?: { price: number | null; change_pct: number | null };
  events: AlertEvent[];
  selected: boolean;
  expanded: boolean;
  editingId: number | null;
  busyId: number | null;
  onToggleSelected: () => void;
  onToggleExpanded: () => void;
  onEdit: (rule: AlertRule) => void;
  onCancelEdit: () => void;
  onSaveEdit: (rule: AlertRule, body: Record<string, unknown>) => Promise<boolean>;
  onDelete: (rule: AlertRule) => void;
  onPauseToggle: (rule: AlertRule) => void;
}) {
  const head = rules[0];
  const price = quote?.price ?? null;
  const changePct = quote?.change_pct ?? null;
  const band = ruleBand(rules);
  const markers = ruleMarkers(
    band ? rules.filter((rule) => rule.line !== "buy_zone") : rules,
  );
  return (
    <article className="min-w-0 border-t border-[var(--color-line-soft)] p-3 first:border-t-0">
      <div className="flex min-w-0 items-start gap-2">
        <input
          type="checkbox"
          checked={selected}
          onChange={onToggleSelected}
          aria-label={`选择 ${head.name} 的全部规则`}
          className="mt-1.5 h-3.5 w-3.5 shrink-0 accent-[var(--color-accent)]"
        />
        <button
          type="button"
          onClick={onToggleExpanded}
          aria-expanded={expanded}
          aria-label={`查看 ${head.name} 的规则详情`}
          title="展开规则详情（参数 + 今日触发事件）"
          className="mt-0.5 grid h-7 w-7 shrink-0 place-items-center rounded text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
        >
          <CaretDown
            size={14}
            className={`transition-transform duration-150 ${expanded ? "rotate-180" : ""}`}
          />
        </button>
        <div className="min-w-0 flex-1">
          <StockLink
            code={head.code}
            name={head.name}
            className="group flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-0.5 rounded focus-visible:outline-2"
          >
            <span className="font-medium text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
              {head.name}
            </span>
            <span className="tnum text-[11px] text-[var(--color-ink-faint)]">
              {head.code}
            </span>
          </StockLink>
          <p className="mt-1 text-[10px] leading-4 text-[var(--color-ink-faint)]">
            {rules.length} 条规则 · 点箭头查看参数与触发记录
          </p>
        </div>
        <div className="shrink-0 text-right">
          <div className="tnum text-base font-semibold text-[var(--color-ink)]">
            {price != null ? fmtNum(price) : "—"}
          </div>
          <div className={`tnum mt-0.5 text-[11px] ${dirColor(changePct)}`}>
            {fmtPct(changePct, 1)}
          </div>
        </div>
      </div>

      <div className="mt-2.5 flex flex-wrap items-center gap-1.5">
        {rules.map((rule) => (
          <RuleChip
            key={rule.id}
            rule={rule}
            price={price}
            changePct={changePct}
            busy={busyId === rule.id}
            onPauseToggle={onPauseToggle}
            onEdit={onEdit}
            onDelete={onDelete}
          />
        ))}
      </div>

      {(markers.length > 0 || band) && (
        <div className="mt-2.5">
          <PriceAxis
            price={price}
            markers={markers}
            band={band}
            rangeLabel="规则价位"
            compact
          />
        </div>
      )}

      {expanded && (
        <div className="mt-3 border-t border-[var(--color-line-soft)] pt-3">
          <RuleDetailPanel
            rules={rules}
            events={events}
            quote={quote}
            editingId={editingId}
            busyId={busyId}
            onStartEdit={onEdit}
            onCancelEdit={onCancelEdit}
            onSaveEdit={onSaveEdit}
            onDelete={onDelete}
            onPauseToggle={onPauseToggle}
          />
        </div>
      )}
    </article>
  );
}

/** Bark 推送管理：今日会产生推送的全部股票（含自设跨日规则），
 *  静音=当日总开关，移除=当日静默且跨日自设规则连根删 */
function PushManageCard({
  rows,
  busy,
  message,
  onMute,
  onRemove,
}: {
  rows: PushManageRow[];
  busy: string | null;
  message: string;
  onMute: (row: PushManageRow) => void;
  onRemove: (row: PushManageRow) => void;
}) {
  const mutedCount = rows.filter((r) => r.muted).length;
  return (
    <Card>
      <CardHead
        title="Bark 推送管理"
        desc="今日会产生盯盘推送的全部股票；「自设规则」为跨日保留的价位提醒，只有在这里移除才会停止每日克隆"
        right={
          <div className="flex items-center gap-2">
            {mutedCount > 0 && <Pill tone="gold">已静音 {mutedCount}</Pill>}
            <Pill tone="accent">{rows.length} 只在盯</Pill>
          </div>
        }
      />
      {message && (
        <p className="border-t border-[var(--color-line-soft)] px-5 py-2 text-xs text-[var(--color-accent-strong)]">
          {message}
        </p>
      )}
      {rows.length === 0 ? (
        <EmptyState label="今日盯盘池为空，没有会产生 Bark 推送的股票" />
      ) : (
        <>
          <div className="divide-y divide-[var(--color-line-soft)] md:hidden">
            {rows.map((r) => (
              <article key={r.code} className="p-3">
                <div className="flex min-w-0 items-start justify-between gap-3">
                  <StockLink
                    code={r.code}
                    name={r.name}
                    className="group min-w-0 rounded focus-visible:outline-2"
                  >
                    <span className="block truncate font-medium text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
                      {r.name}
                    </span>
                    <span className="tnum mt-0.5 block text-[11px] text-[var(--color-ink-faint)]">
                      {r.code}
                    </span>
                  </StockLink>
                  <div className="shrink-0 text-right text-[11px] leading-5 text-[var(--color-ink-faint)]">
                    <p className="tnum">
                      在盯{" "}
                      <span className="text-[var(--color-ink-soft)]">
                        {r.rule_active}/{r.rule_total}
                      </span>
                    </p>
                    <p className="tnum">
                      今日已推{" "}
                      <span className={r.pushed_today > 0 ? "font-semibold text-[var(--color-up)]" : "text-[var(--color-ink-faint)]"}>
                        {r.pushed_today || "—"}
                      </span>
                    </p>
                    <p className="tnum">
                      最近{" "}
                      {r.last_push_at ? r.last_push_at.slice(11, 19) : "—"}
                    </p>
                  </div>
                </div>
                <div className="mt-2 flex flex-wrap items-center gap-1.5">
                  {r.roles.map((role) => (
                    <Pill key={role} tone={role === "自设规则" ? "gold" : "default"}>
                      <span className="text-[10px] leading-4">{role}</span>
                    </Pill>
                  ))}
                  {r.recurring_manual && (
                    <Pill tone="gold"><span className="text-[10px] leading-4">跨日</span></Pill>
                  )}
                  {r.muted && (
                    <Pill tone="gold"><span className="text-[10px] leading-4">今日已静音</span></Pill>
                  )}
                </div>
                <div className="mt-2.5 grid grid-cols-2 gap-2">
                  <button
                    onClick={() => onMute(r)}
                    disabled={busy === `mute-${r.code}`}
                    title={r.muted ? "恢复今日全部 Bark 推送" : "静音该股今日全部 Bark（含自设规则）"}
                    className="min-h-9 rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-50"
                  >
                    {busy === `mute-${r.code}` ? "…" : r.muted ? "恢复提醒" : "静音今日"}
                  </button>
                  <button
                    onClick={() => onRemove(r)}
                    disabled={busy === `del-${r.code}`}
                    title="彻底移除：当日不再推送，跨日自设规则删除后不再每日克隆"
                    className="min-h-9 rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-up)]/50 hover:text-[var(--color-up)] disabled:opacity-50"
                  >
                    {busy === `del-${r.code}` ? "…" : "移除"}
                  </button>
                </div>
              </article>
            ))}
          </div>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-sm">
            <thead>
              <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                <th className="px-4 py-2.5 text-left font-normal">股票</th>
                <th className="px-4 py-2.5 text-left font-normal">推送来源</th>
                <th className="px-4 py-2.5 text-right font-normal">在盯/总规则</th>
                <th className="px-4 py-2.5 text-right font-normal">今日已推</th>
                <th className="px-4 py-2.5 text-left font-normal">最近推送</th>
                <th className="px-4 py-2.5 text-right font-normal">操作</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--color-line-soft)]">
              {rows.map((r) => (
                <tr key={r.code} className="hover:bg-[var(--color-surface2)]/40">
                  <td className="px-4 py-2.5">
                    <StockLink code={r.code} name={r.name} className="group flex items-baseline gap-2 rounded focus-visible:outline-2">
                      <span className="font-medium text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
                        {r.name}
                      </span>
                      <span className="tnum text-xs text-[var(--color-ink-faint)]">{r.code}</span>
                    </StockLink>
                  </td>
                  <td className="px-4 py-2.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {r.roles.map((role) => (
                        <Pill key={role} tone={role === "自设规则" ? "gold" : "default"}>
                          <span className="text-[10px] leading-4">{role}</span>
                        </Pill>
                      ))}
                      {r.recurring_manual && (
                        <Pill tone="gold"><span className="text-[10px] leading-4">跨日</span></Pill>
                      )}
                      {r.muted && (
                        <Pill tone="gold"><span className="text-[10px] leading-4">已静音</span></Pill>
                      )}
                    </div>
                  </td>
                  <td className="tnum px-4 py-2.5 text-right text-[var(--color-ink-soft)]">
                    {r.rule_active}/{r.rule_total}
                  </td>
                  <td className="tnum px-4 py-2.5 text-right">
                    <span className={r.pushed_today > 0 ? "font-semibold text-[var(--color-up)]" : "text-[var(--color-ink-faint)]"}>
                      {r.pushed_today || "—"}
                    </span>
                  </td>
                  <td className="tnum px-4 py-2.5 text-left text-xs text-[var(--color-ink-faint)]">
                    {r.last_push_at ? r.last_push_at.slice(11, 19) : "—"}
                  </td>
                  <td className="px-4 py-2.5 text-right">
                    <div className="flex justify-end gap-2">
                      <button
                        onClick={() => onMute(r)}
                        disabled={busy === `mute-${r.code}`}
                        title={r.muted ? "恢复今日全部 Bark 推送" : "静音该股今日全部 Bark（含自设规则）"}
                        className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-50"
                      >
                        {busy === `mute-${r.code}` ? "…" : r.muted ? "恢复提醒" : "静音今日"}
                      </button>
                      <button
                        onClick={() => onRemove(r)}
                        disabled={busy === `del-${r.code}`}
                        title="彻底移除：当日不再推送，跨日自设规则删除后不再每日克隆"
                        className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-up)]/50 hover:text-[var(--color-up)] disabled:opacity-50"
                      >
                        {busy === `del-${r.code}` ? "…" : "移除"}
                      </button>
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          </div>
        </>
      )}
    </Card>
  );
}

export default function Alerts() {
  return <AlertsView />;
}

function AlertsView() {
  // 个股页"设盯盘"入口跳转 /alerts?code=xxx：预填代码并展开表单
  const [searchParams] = useSearchParams();
  const prefillCode = (searchParams.get("code") || "").replace(/\D/g, "").slice(0, 6);

  // 触发时间线日期查询（R6「今日+历史」）：默认今日，选日期查历史（R8 复盘同源接口）
  const [eventDate, setEventDate] = useState("");
  const eventsPath = eventDate ? `/api/alerts/events?date=${eventDate}` : "/api/alerts/events";
  const rulesState = useFetch<RulesResp>("/api/alerts/rules");
  const dashboardState = useFetch<AlertDashboardResp>("/api/alerts/dashboard");
  const eventsState = useFetch<EventsResp>(eventsPath);
  const pushManageState = useFetch<PushManageResp>("/api/alerts/push-manage");
  const reloadRules = rulesState.reload;
  const reloadDashboard = dashboardState.reload;
  const reloadEvents = eventsState.reload;
  const reloadPushManage = pushManageState.reload;

  // manual 规则的暂停/恢复/删除；失败在页顶 ErrorBox 呈现
  const [actionErr, setActionErr] = useState("");
  const [busyId, setBusyId] = useState<number | null>(null);
  const [detailsOpen, setDetailsOpen] = useState(Boolean(prefillCode));
  const [syncingPlans, setSyncingPlans] = useState(false);
  const [syncMessage, setSyncMessage] = useState("");
  // 规则表行点击展开：当前展开详情的股票代码（按股展开，一屏一组）
  const [expandedCode, setExpandedCode] = useState<string | null>(null);
  const [editingRuleId, setEditingRuleId] = useState<number | null>(null);

  // V2：时间线"重放推送"（当前配置渲染当时那条）
  const [replay, setReplay] = useState<{ id: number; title: string; body: string } | null>(
    null,
  );

  async function toggleReplay(eventId: number) {
    if (replay?.id === eventId) {
      setReplay(null);
      return;
    }
    try {
      const d = await api.get<{ title: string; body: string }>(
        `/api/alerts/events/${eventId}/push`,
      );
      setReplay({ id: eventId, title: d.title, body: d.body });
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "重放拉取失败");
    }
  }

  async function patchRule(id: number, body: Record<string, unknown>): Promise<boolean> {
    setBusyId(id);
    try {
      await api.patch<RuleMutationResp>(`/api/alerts/rules/${id}`, body);
      setActionErr("");
      await Promise.all([reloadRules(), reloadDashboard()]);
      return true;
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "操作失败");
      return false;
    } finally {
      setBusyId(null);
    }
  }

  async function saveRuleEdit(rule: AlertRule, body: Record<string, unknown>) {
    const saved = await patchRule(rule.id, body);
    if (saved) {
      setEditingRuleId(null);
      setSyncMessage(
        rule.plan_managed === 1
          ? `${rule.name} 的${lineLabel(rule)}已接管为自定规则，后续不会再被每日同步覆盖`
          : `${rule.name} 的${lineLabel(rule)}已更新`,
      );
    }
    return saved;
  }

  async function deleteRule(rule: AlertRule) {
    const planManaged = rule.source === "manual" && rule.plan_managed === 1;
    const prompt = planManaged
      ? `删除 ${rule.name} 的${lineLabel(rule)}？这条自动线之后不会再生成；重新添加该股票可恢复整套参考线。`
      : `删除 ${rule.name} 的${lineLabel(rule)}？`;
    if (!window.confirm(prompt)) return;
    setBusyId(rule.id);
    try {
      await api.del(`/api/alerts/rules/${rule.id}`);
      setActionErr("");
      if (editingRuleId === rule.id) setEditingRuleId(null);
      setSyncMessage(
        planManaged
          ? `${rule.name} 的${lineLabel(rule)}已删除，自动同步不会再补回`
          : `${rule.name} 的${lineLabel(rule)}已删除`,
      );
      await Promise.all([reloadRules(), reloadDashboard()]);
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "删除失败");
    } finally {
      setBusyId(null);
    }
  }

  async function syncHoldings() {
    if (syncingPlans) return;
    setSyncingPlans(true);
    setSyncMessage("");
    try {
      const result = await api.post<{
        ok: boolean;
        holdings: number;
        inserted: number;
        updated: number;
        deleted: number;
        failed: number;
      }>("/api/alerts/sync-holdings");
      setActionErr("");
      setSyncMessage(
        `持仓 ${result.holdings} 只已同步：新增 ${result.inserted}，更新 ${result.updated}` +
          (result.deleted ? `，移除 ${result.deleted}` : "") +
          (result.failed ? `，${result.failed} 只暂用已有规则` : ""),
      );
      await Promise.all([reloadRules(), reloadDashboard()]);
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "持仓同步失败");
    } finally {
      setSyncingPlans(false);
    }
  }

  // V2 批量操作：按行 source 分发——manual 暂停/恢复/删除，journal 静音/恢复
  // （同 PATCH status 接口）；watching/fired 状态行由后端拒绝并计入失败汇总
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [batchBusy, setBatchBusy] = useState(false);

  async function batchAction(kind: "pause" | "resume" | "delete") {
    if (batchBusy) return;
    setBatchBusy(true);
    const failures: string[] = [];
    for (const id of selected) {
      const rule = rules.find((r) => r.id === id);
      if (!rule) continue;
      try {
        if (kind === "delete") {
          if (rule.source === "manual") {
            await api.del(`/api/alerts/rules/${id}`);
          }
        } else if (rule.status === "armed" || rule.status === "paused") {
          await api.patch(`/api/alerts/rules/${id}`, {
            status: kind === "pause" ? "paused" : "armed",
          });
        }
      } catch (e) {
        failures.push(`${rule.name}：${e instanceof ApiError ? e.message : "操作失败"}`);
      }
    }
    setSelected(new Set());
    setBatchBusy(false);
    if (failures.length > 0) setActionErr(`部分操作未成功——${failures.slice(0, 4).join("；")}`);
    else setActionErr("");
    void reloadRules();
  }

  // 推送管理：静音=当日总开关（含自设规则），移除=当日静默+跨日自设连根删
  const [pushBusy, setPushBusy] = useState<string | null>(null);
  const [pushMessage, setPushMessage] = useState("");

  async function refreshAll() {
    await Promise.all([reloadPushManage(), reloadRules(), reloadDashboard()]);
  }

  async function togglePushMute(row: PushManageRow) {
    const muted = !row.muted;
    setPushBusy(`mute-${row.code}`);
    try {
      await api.put(`/api/alerts/members/${row.code}/mute`, { muted });
      setPushMessage(
        muted ? `${row.name} 今日全部 Bark 已静音（事件仍会记录，不再推送）`
              : `${row.name} 今日 Bark 推送已恢复`);
      await refreshAll();
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "静音操作失败");
    } finally {
      setPushBusy(null);
    }
  }

  async function removePushStock(row: PushManageRow) {
    setPushBusy(`del-${row.code}`);
    try {
      const r = await api.del<{
        today_rules_deleted: number;
        recurring_rules_deleted: number;
      }>(`/api/alerts/members/${row.code}`);
      setPushMessage(
        `${row.name} 已从盯盘移除：当日规则 ${r.today_rules_deleted} 条、跨日自设规则 ` +
        `${r.recurring_rules_deleted} 条已删除，不会再每日克隆推送`);
      await refreshAll();
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : "移除操作失败");
    } finally {
      setPushBusy(null);
    }
  }

  // 盯盘是实时监控页：trading 门控放 state 定时重估，
  // 09:20 打开的页面也能在开盘后自动开始轮询（见 hook 规范）
  const [trading, setTrading] = useState(isTradingHours);
  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30000);
    return () => window.clearInterval(tick);
  }, []);

  useEffect(() => {
    if (!trading) return;
    // 开盘/进入交易时段即刷一次，之后按数据变化频率分别轮询。
    void reloadRules();
    void reloadDashboard();
    void reloadEvents();
    void reloadPushManage();
    const rulesId = window.setInterval(() => {
      if (document.visibilityState === "visible") void reloadRules();
      if (document.visibilityState === "visible") void reloadDashboard();
      if (document.visibilityState === "visible") void reloadPushManage();
    }, RULES_REFRESH_MS);
    const eventsId = window.setInterval(() => {
      if (document.visibilityState === "visible") void reloadEvents();
    }, EVENTS_REFRESH_MS);
    // 页面隐藏暂停、切回前台立刻补齐两类数据。
    const onVisible = () => {
      if (document.visibilityState !== "visible") return;
      void reloadRules();
      void reloadDashboard();
      void reloadEvents();
      void reloadPushManage();
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(rulesId);
      window.clearInterval(eventsId);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [trading, reloadRules, reloadDashboard, reloadEvents, reloadPushManage]);

  // 规则与按股分组在 early-return（整页 Loading）之前算好：useMemo 不能放在
  // 条件 return 之后（hooks 顺序），rules memo 到 data 上让 groups 依赖引用稳定
  const rules = useMemo(() => rulesState.data?.rows ?? [], [rulesState.data]);
  // 同一股的规则合为一行：后端已按 股票→线型 排序，Map 插入序即股票序
  const groups = useMemo(() => {
    const map = new Map<string, AlertRule[]>();
    for (const r of rules) {
      const g = map.get(r.code);
      if (g) g.push(r);
      else map.set(r.code, [r]);
    }
    return [...map.values()];
  }, [rules]);

  // 只在首次加载（无数据且无错误）时整页 Loading：错误/有数据时保持子组件挂载。
  // 若 error 态也整页 Loading，子组件卸载→重挂会重发 rules 请求（同一 path 的
  // useFetch 在 data=null 时每次挂载都请求）→ loading 翻真再卸载 → 请求风暴
  // （未登录 401 时线上复现：12s 内 rules 请求 103 次）。
  if ((rulesState.loading && !rulesState.data && !rulesState.error)
      || (dashboardState.loading && !dashboardState.data && !dashboardState.error)) {
    return <Loading label="加载盯盘规则" />;
  }

  const events = eventsState.data?.rows ?? [];
  const allSelected = rules.length > 0 && selected.size === rules.length;
  // V2：各股实时快照（规则表现价/距离列；pct 行显示当前涨跌幅）
  const quotes = rulesState.data?.quotes ?? {};

  // 勾选按股票组操作：勾一行 = 选中该股全部规则（选中集仍是规则 id）
  function toggleGroup(ruleIds: number[]) {
    setSelected((prev) => {
      const next = new Set(prev);
      const allIn = ruleIds.every((id) => next.has(id));
      for (const id of ruleIds) {
        if (allIn) next.delete(id);
        else next.add(id);
      }
      return next;
    });
  }
  // 三路请求里较新的完成时刻：轮询页可见状态（hook 规范：防"悄悄变陈旧"）
  const fetchedAt = Math.max(
    rulesState.fetchedAt ?? 0,
    dashboardState.fetchedAt ?? 0,
    eventsState.fetchedAt ?? 0,
  );

  return (
    <div className="space-y-5">
      {rulesState.error && !rulesState.data && <ErrorBox message={rulesState.error} />}
      {dashboardState.error && !dashboardState.data && <ErrorBox message={dashboardState.error} />}
      {actionErr && <ErrorBox message={actionErr} />}
      {syncMessage && (
        <div className="rounded-lg border border-[var(--color-accent)]/25 bg-[var(--color-accent-soft)] px-4 py-2.5 text-xs text-[var(--color-accent-strong)]">
          {syncMessage}
        </div>
      )}

      {dashboardState.data && (
        <DailyWatchBoard
          data={dashboardState.data}
          prefillCode={prefillCode}
          detailsOpen={detailsOpen}
          syncing={syncingPlans}
          trading={trading}
          updatedAt={fetchedAt}
          onSync={syncHoldings}
          onToggleDetails={() => setDetailsOpen((open) => !open)}
          onChanged={async () => {
            await Promise.all([reloadDashboard(), reloadRules(), reloadPushManage()]);
          }}
        />
      )}

      {detailsOpen && (
        <>
          <PushManageCard
            rows={pushManageState.data?.rows ?? []}
            busy={pushBusy}
            message={pushMessage}
            onMute={togglePushMute}
            onRemove={removePushStock}
          />
          <AddRuleForm prefillCode={prefillCode} onCreated={() => void reloadRules()} />
          <BatchAddForm onCreated={() => void reloadRules()} />
          <Card>
        <CardHead
          title="今日盯盘规则"
          desc="价格轴展示每条规则相对现价的位置；手动与自动计划线均可修改、删除，日报/持仓自动线可暂停。"
        />
        {selected.size > 0 && (
          <div className="flex flex-wrap items-center gap-2 border-b border-[var(--color-line-soft)] px-5 py-2.5 text-xs">
            <span className="text-[var(--color-ink-soft)]">已选 {selected.size} 条</span>
            <button
              onClick={() => batchAction("pause")}
              disabled={batchBusy}
              className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-50"
            >
              暂停 / 静音
            </button>
            <button
              onClick={() => batchAction("resume")}
              disabled={batchBusy}
              className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)] disabled:opacity-50"
            >
              恢复
            </button>
            <button
              onClick={() => batchAction("delete")}
              disabled={batchBusy}
              className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-up)]/50 hover:text-[var(--color-up)] disabled:opacity-50"
            >
              删除（仅手动）
            </button>
            <button
              onClick={() => setSelected(new Set())}
              className="text-[var(--color-ink-faint)] hover:text-[var(--color-ink)]"
            >
              取消选择
            </button>
          </div>
        )}
        {rules.length === 0 ? (
          <EmptyState label="今日暂无盯盘规则：收盘日报观察池生成后会自动同步到此处" />
        ) : (
          <>
            <div className="flex items-center justify-between gap-2 border-b border-[var(--color-line-soft)] px-3 py-2 text-xs xl:hidden">
              <label className="flex min-h-8 items-center gap-2 text-[var(--color-ink-soft)]">
                <input
                  type="checkbox"
                  checked={allSelected}
                  onChange={() =>
                    setSelected(allSelected ? new Set() : new Set(rules.map((r) => r.id)))
                  }
                  aria-label="全选规则"
                  className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                />
                全选
              </label>
              <span className="tnum text-[var(--color-ink-faint)]">
                {groups.length} 只 · {rules.length} 条
              </span>
            </div>
            <div className="xl:hidden">
              {groups.map((groupRules) => {
                const head = groupRules[0];
                const groupIds = groupRules.map((rule) => rule.id);
                return (
                  <RuleGroupCard
                    key={head.code}
                    rules={groupRules}
                    quote={quotes[head.code]}
                    events={events.filter((event) => event.code === head.code)}
                    selected={groupIds.every((id) => selected.has(id))}
                    expanded={expandedCode === head.code}
                    editingId={editingRuleId}
                    busyId={busyId}
                    onToggleSelected={() => toggleGroup(groupIds)}
                    onToggleExpanded={() => {
                      const next = expandedCode === head.code ? null : head.code;
                      setExpandedCode(next);
                      if (!next) setEditingRuleId(null);
                    }}
                    onEdit={(rule) => {
                      setExpandedCode(rule.code);
                      setEditingRuleId(rule.id);
                    }}
                    onCancelEdit={() => setEditingRuleId(null)}
                    onSaveEdit={saveRuleEdit}
                    onDelete={(rule) => void deleteRule(rule)}
                    onPauseToggle={(rule) =>
                      void patchRule(rule.id, {
                        status: rule.status === "paused" ? "armed" : "paused",
                      })
                    }
                  />
                );
              })}
            </div>
            <div className="hidden overflow-x-auto xl:block">
              <table className="w-full text-sm">
              <thead>
                <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  <th className="w-8 px-3 py-2.5 font-normal">
                    <input
                      type="checkbox"
                      checked={allSelected}
                      onChange={() =>
                        setSelected(allSelected ? new Set() : new Set(rules.map((r) => r.id)))
                      }
                      aria-label="全选规则"
                      className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                    />
                  </th>
                  <th className="px-4 py-2.5 text-left font-normal">股票</th>
                  <th className="px-4 py-2.5 text-right font-normal">现价</th>
                  <th className="px-4 py-2.5 text-right font-normal">涨跌幅</th>
                  <th className="px-4 py-2.5 text-left font-normal">盯盘指标</th>
                </tr>
              </thead>
              <tbody>
                {groups.map((groupRules) => {
                  const head = groupRules[0];
                  const quote = quotes[head.code];
                  const price = quote?.price ?? null;
                  const changePct = quote?.change_pct ?? null;
                  const groupIds = groupRules.map((r) => r.id);
                  const groupSelected = groupIds.every((id) => selected.has(id));
                  return (
                    <Fragment key={head.code}>
                    <tr
                      className="border-t border-[var(--color-line-soft)] align-middle"
                    >
                      <td className="px-3 py-2.5">
                        <input
                          type="checkbox"
                          checked={groupSelected}
                          onChange={() => toggleGroup(groupIds)}
                          aria-label={`选择 ${head.name} 的全部规则`}
                          className="h-3.5 w-3.5 accent-[var(--color-accent)]"
                        />
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="flex items-center gap-1">
                          <button
                            onClick={() => {
                              const next = expandedCode === head.code ? null : head.code;
                              setExpandedCode(next);
                              if (!next) setEditingRuleId(null);
                            }}
                            aria-expanded={expandedCode === head.code}
                            aria-label={`查看 ${head.name} 的规则详情`}
                            title="展开规则详情（参数 + 今日触发事件）"
                            className="grid h-6 w-6 shrink-0 place-items-center rounded text-[var(--color-ink-faint)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                          >
                            <CaretDown
                              size={13}
                              className={`transition-transform duration-150 ${
                                expandedCode === head.code ? "rotate-180" : ""
                              }`}
                            />
                          </button>
                          <StockLink
                            code={head.code}
                            name={head.name}
                            className="group flex items-center gap-2 rounded focus-visible:outline-2"
                          >
                            <span className="font-medium text-[var(--color-ink)] transition-colors group-hover:text-[var(--color-accent-strong)]">
                              {head.name}
                            </span>
                            <span className="tnum text-xs text-[var(--color-ink-faint)]">
                              {head.code}
                            </span>
                          </StockLink>
                        </div>
                      </td>
                      <td className="tnum px-4 py-2.5 text-right text-[var(--color-ink-soft)]">
                        {price != null ? fmtNum(price) : "—"}
                      </td>
                      <td className={`tnum px-4 py-2.5 text-right ${dirColor(changePct)}`}>
                        {fmtPct(changePct, 1)}
                      </td>
                      <td className="px-4 py-2.5">
                        <div className="min-w-0 space-y-2">
                          <div className="flex flex-wrap items-center gap-1.5">
                            {groupRules.map((r) => (
                              <RuleChip
                                key={r.id}
                                rule={r}
                                price={price}
                                changePct={changePct}
                                busy={busyId === r.id}
                                onPauseToggle={(rule) =>
                                  void patchRule(rule.id, {
                                    status: rule.status === "paused" ? "armed" : "paused",
                                  })
                                }
                                onEdit={(rule) => {
                                  setExpandedCode(rule.code);
                                  setEditingRuleId(rule.id);
                                }}
                                onDelete={(rule) => void deleteRule(rule)}
                              />
                            ))}
                          </div>
                          {(ruleMarkers(groupRules).length > 0 || ruleBand(groupRules)) && (
                            <div className="max-w-2xl">
                              <PriceAxis
                                price={price}
                                markers={ruleMarkers(
                                  ruleBand(groupRules)
                                    ? groupRules.filter((rule) => rule.line !== "buy_zone")
                                    : groupRules,
                                )}
                                band={ruleBand(groupRules)}
                                rangeLabel="规则价位"
                                compact
                              />
                            </div>
                          )}
                        </div>
                      </td>
                    </tr>
                    {expandedCode === head.code && (
                      <tr className="border-t border-[var(--color-line-soft)]">
                        <td colSpan={5} className="bg-[var(--color-surface2)]/30 px-4 py-4">
                          <RuleDetailPanel
                            rules={groupRules}
                            events={events.filter((e) => e.code === head.code)}
                            quote={quotes[head.code]}
                            editingId={editingRuleId}
                            busyId={busyId}
                            onStartEdit={(rule) => setEditingRuleId(rule.id)}
                            onCancelEdit={() => setEditingRuleId(null)}
                            onSaveEdit={saveRuleEdit}
                            onDelete={(rule) => void deleteRule(rule)}
                            onPauseToggle={(rule) =>
                              void patchRule(rule.id, {
                                status: rule.status === "paused" ? "armed" : "paused",
                              })
                            }
                          />
                        </td>
                      </tr>
                    )}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
            </div>
          </>
        )}
          </Card>
        </>
      )}

      {detailsOpen && (
        <Card>
        <CardHead
          title="触发时间线"
          desc={eventDate ? `${eventDate} 的触线事件（含未确认触线）` : "盘中触线事件按时间倒序；含被分钟复核否决的未确认触线"}
          right={
            <div className="flex items-center gap-2">
              {eventDate && (
                <button
                  onClick={() => setEventDate("")}
                  className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                >
                  回今日
                </button>
              )}
              <input
                type="date"
                value={eventDate}
                onChange={(e) => setEventDate(e.target.value)}
                title="按日期查询历史触发事件"
                aria-label="按日期查询触发事件"
                className={`${INPUT_CLS} px-2 py-1 text-xs`}
              />
            </div>
          }
        />
        {eventsState.error && !eventsState.data && <ErrorBox message={eventsState.error} />}
        {eventsState.loading ? (
          <div className="px-5 py-6 text-center text-xs text-[var(--color-ink-faint)]">
            加载触发事件…
          </div>
        ) : events.length === 0 ? (
          <EmptyState label={eventDate ? `${eventDate} 暂无触发事件` : "今日暂无触发事件，盘中线位被触后将出现在这里"} />
        ) : (
          <ul className="divide-y divide-[var(--color-line-soft)]">
            {events.map((e) => (
              <li
                key={e.id}
                className="flex flex-wrap items-center gap-x-3 gap-y-1.5 px-5 py-3 text-sm"
              >
                <span className="tnum text-xs text-[var(--color-ink-faint)]">
                  {fmtTime(e.fired_at)}
                </span>
                <StockLink
                  code={e.code}
                  name={e.name}
                  className="font-medium text-[var(--color-ink)] transition-colors hover:text-[var(--color-accent-strong)]"
                >
                  {e.name}
                </StockLink>
                <span className="text-xs text-[var(--color-ink-soft)]">
                  {lineLabel(e)} · {directionLabel(e)}
                </span>
                <span className="tnum ml-auto text-[var(--color-ink-soft)]">
                  线位 {levelText(e)} → {fmtNum(e.fired_price)}
                </span>
                {e.confirmed === 0 && <Pill tone="gold">未确认</Pill>}
                <button
                  onClick={() => toggleReplay(e.id)}
                  title="查看这条事件推送到手上的样子（按当前配置渲染）"
                  className={`flex h-6 w-6 items-center justify-center rounded-lg transition-colors ${
                    replay?.id === e.id
                      ? "bg-[var(--color-surface2)] text-[var(--color-accent-strong)]"
                      : "text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                  }`}
                >
                  <BellRinging size={13} />
                </button>
                {replay?.id === e.id && (
                  <div className="w-full rounded-lg bg-neutral-900/95 p-3 ring-1 ring-white/10">
                    <div className="truncate text-sm font-semibold text-white">
                      {replay.title}
                    </div>
                    {replay.body.split("\n").map((line, i) => (
                      <p key={i} className="mt-0.5 text-xs leading-relaxed text-white/75">
                        {line}
                      </p>
                    ))}
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
        </Card>
      )}

      {detailsOpen && (
        <Card>
          <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-4">
            <div>
              <h3 className="text-sm font-semibold text-[var(--color-ink)]">Bark 推送通道与模板</h3>
              <p className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
                Bark Key、推送开关、冷却与铃声已统一收口至管理员后台集中配置
              </p>
            </div>
            <Link
              to="/admin?tab=bark"
              className="inline-flex min-h-9 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-3.5 text-xs font-medium text-white transition-opacity hover:opacity-90"
            >
              前往配置 Bark
            </Link>
          </div>
        </Card>
      )}
    </div>
  );
}

// ═══════════════════════ 添加规则表单（M4 自设价 + M5 建议线位） ═══════════════════════

const INPUT_CLS =
  "rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-sm text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)]";

const CHECKBOX_CLS = "h-4 w-4 shrink-0 accent-[var(--color-accent)]";

/** GET /api/alerts/suggest 的响应：失败时仅带 reason（表单降级纯手填） */
interface SuggestResp {
  ok: boolean;
  reason?: string;
  code?: string;
  s1?: number;
  s2?: number;
  ma5?: number;
  buy_zone?: number[];
  last_close?: number;
  last_date?: string;
  recent_high?: number;
  recent_low?: number;
  recent_days?: number;
}

type LineKey = "s1" | "s2" | "ma5";

/** 线型行元数据：线名 + 观察池语义标签（方向/确认口径随之固定） */
const LINE_ROW_META: { key: LineKey; label: string; desc: string }[] = [
  { key: "s1", label: "买点线", desc: "回踩到附近、站稳 2 分钟后提醒买入" },
  { key: "s2", label: "最后一道线", desc: "跌破按纪律退出，是最后一道防线" },
  { key: "ma5", label: "减仓线", desc: "跌破先减一部分，避免利润回吐" },
];

const LINE_MARKER_KIND: Record<LineKey, PriceMarkerKind> = {
  s1: "buy",
  ma5: "reduce",
  s2: "stop",
};

const LINE_DOT_COLOR: Record<LineKey, string> = {
  s1: "var(--color-accent)",
  ma5: "var(--color-gold)",
  s2: "var(--color-up)",
};

const SUGGEST_REASON_LABEL: Record<string, string> = {
  bad_code: "代码无法识别",
  kline_failed: "收盘数据拉取失败",
  kline_empty: "收盘数据为空",
  insufficient_bars: "可用收盘数据不足 5 天",
};

interface LineInputState {
  checked: boolean;
  price: string;
}

type LineInputs = Record<LineKey, LineInputState>;

function lineInputsFromSuggest(s: SuggestResp | null): LineInputs {
  // 建议线位预填三行（默认全选）；无建议时三行不可用（不渲染）
  const pick = (key: LineKey): string =>
    s && s.ok && s[key] != null ? String(s[key]) : "";
  return {
    s1: { checked: true, price: pick("s1") },
    s2: { checked: true, price: pick("s2") },
    ma5: { checked: true, price: pick("ma5") },
  };
}

function positiveNumber(value: string): number | null {
  const parsed = Number(value);
  return value.trim() && Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

function AddRuleForm({ prefillCode, onCreated }: { prefillCode: string; onCreated: () => void }) {
  const [open, setOpen] = useState(Boolean(prefillCode));
  const [stock, setStock] = useState<{ code: string; name: string }>({
    code: prefillCode,
    name: "",
  });
  const [suggest, setSuggest] = useState<SuggestResp | null>(null);
  const [suggestLoading, setSuggestLoading] = useState(false);
  const [lines, setLines] = useState<LineInputs>(() => lineInputsFromSuggest(null));
  const [customChecked, setCustomChecked] = useState(false);
  const [customPrice, setCustomPrice] = useState("");
  const [direction, setDirection] = useState("break_below"); // 仅自设价行使用
  const [pctChecked, setPctChecked] = useState(false);       // 涨跌幅行（V2）
  const [pctDirection, setPctDirection] = useState("break_below");
  const [pctLevel, setPctLevel] = useState("");
  const [zoneChecked, setZoneChecked] = useState(false);      // 买入区间行（V2 M3）
  const [zoneLo, setZoneLo] = useState("");
  const [zoneHi, setZoneHi] = useState("");
  const [validity, setValidity] = useState<"long" | "today">("long"); // V2 有效期（对全部提交行生效）
  const [liveChangePct, setLiveChangePct] = useState<number | null>(null); // 选股后当前涨跌幅提示
  const [livePrice, setLivePrice] = useState<number | null>(null);
  const [tolerancePct, setTolerancePct] = useState("");
  const [note, setNote] = useState("");
  const [err, setErr] = useState("");
  const [msg, setMsg] = useState("");
  const [submitting, setSubmitting] = useState(false);

  // 选定代码后取名称、现价和涨跌幅；名称只在不完整时补齐。
  useEffect(() => {
    const code = stock.code;
    setLiveChangePct(null);
    setLivePrice(null);
    if (!/^\d{6}$/.test(code)) return;
    let stopped = false;
    api
      .get<{ quote: { name?: string; change_pct?: number; price?: number } }>(
        `/api/stock/${code}/quote`,
      )
      .then((d) => {
        if (stopped) return;
        setLiveChangePct(d.quote?.change_pct ?? null);
        setLivePrice(d.quote?.price ?? null);
        setStock((current) =>
          current.code === code && !current.name
            ? { code, name: d.quote?.name || code }
            : current,
        );
      })
      .catch(() => {
        if (!stopped) {
          setStock((current) =>
            current.code === code && !current.name ? { code, name: code } : current,
          );
        }
      });
    return () => {
      stopped = true;
    };
  }, [stock.code]);

  // 选定 6 位代码后自动拉建议线位（M5）；失败/异常 → 纯自设价模式
  useEffect(() => {
    const code = stock.code;
    if (!/^\d{6}$/.test(code)) {
      setSuggest(null);
      setSuggestLoading(false);
      return;
    }
    let stopped = false;
    // 先清旧建议再拉新：in-flight 窗口里不残留上一只股票的线位
    // （否则换股后立刻提交会把旧股线位挂到新 code 上）
    setSuggest(null);
    setSuggestLoading(true);
    api
      .get<SuggestResp>(`/api/alerts/suggest?code=${code}`)
      .then((d) => {
        if (!stopped) {
          setSuggest(d);
          setLines(lineInputsFromSuggest(d.ok ? d : null));
        }
      })
      .catch(() => {
        if (!stopped) setSuggest(null);
      })
      .finally(() => {
        if (!stopped) setSuggestLoading(false);
      });
    return () => {
      stopped = true;
    };
  }, [stock.code]);

  function pick(code: string, hit?: Hit) {
    setErr("");
    setMsg("");
    setStock({ code, name: hit?.name || "" }); // 无 hit 时交给上面的反查
  }

  function toggleLine(key: LineKey) {
    setLines((prev) => ({
      ...prev,
      [key]: { ...prev[key], checked: !prev[key].checked },
    }));
  }

  function setLinePrice(key: LineKey, price: string) {
    setLines((prev) => ({ ...prev, [key]: { ...prev[key], price } }));
  }

  function applySuggestedDefaults() {
    if (!suggest?.ok) return;
    setLines(lineInputsFromSuggest(suggest));
    if (suggest.buy_zone?.length === 2) {
      const zone = suggest.buy_zone.map(Number);
      setZoneLo(String(Math.min(zone[0], zone[1])));
      setZoneHi(String(Math.max(zone[0], zone[1])));
    }
  }

  async function submit() {
    if (submitting) return; // 回车键不走按钮的 disabled，防并发重复提交
    if (!/^\d{6}$/.test(stock.code)) {
      setErr("请先选择要盯的股票");
      return;
    }
    // 组装待提交行：勾选的线型行（预填值可改）+ 涨跌幅行 + 可选自设价行
    const pending: {
      line: LineKey | "custom" | "pct";
      label: string;
      price: number;
      direction?: string;
      autoLevel?: number;
    }[] = [];
    if (suggest?.ok) {
      for (const meta of LINE_ROW_META) {
        const state = lines[meta.key];
        if (!state.checked) continue;
        const price = Number(state.price);
        if (!state.price.trim() || !Number.isFinite(price) || price <= 0) {
          setErr(`${meta.label} 线位必须大于 0`);
          return;
        }
        const suggested = suggest[meta.key];
        pending.push({
          line: meta.key,
          label: meta.label,
          price,
          autoLevel:
            suggested != null && Math.abs(price - suggested) < 1e-9 ? 1 : 0,
        });
      }
    }
    if (pctChecked) {
      const pct = Number(pctLevel);
      if (!pctLevel.trim() || !Number.isFinite(pct) || pct <= 0 || pct > 100) {
        setErr("涨跌幅阈值需在 (0, 100]（百分数，如 3 = 3%）");
        return;
      }
      pending.push({ line: "pct", label: "涨跌幅", price: pct, direction: pctDirection });
    }
    if (customChecked) {
      const price = Number(customPrice);
      if (!customPrice.trim() || !Number.isFinite(price) || price <= 0) {
        setErr("自设提醒价必须大于 0");
        return;
      }
      pending.push({ line: "custom", label: "自设提醒价", price });
    }
    if (pending.length === 0 && !zoneChecked) {
      setErr(
        suggest?.ok
          ? "请至少勾选一条买点/卖点、涨跌幅、买入区间或自设提醒价"
          : "建议线位不可用，请勾选涨跌幅、买入区间或自设提醒价并填写数值",
      );
      return;
    }
    let tolerance: number | undefined;
    const tolInput = tolerancePct.trim();
    if (tolInput) {
      const pct = Number(tolInput);
      if (!Number.isFinite(pct) || pct <= 0 || pct > 5) {
        setErr("容差需在 (0, 5]% 区间，留空用默认 0.25%");
        return;
      }
      tolerance = pct / 100; // 界面按百分数输入，接口收小数
    }
    setSubmitting(true);
    const failures: string[] = [];
    let created = 0;
    const recurringBody = validity === "today" ? { recurring: false } : {};
    for (const item of pending) {
      // 线型线：方向/确认后端按线型推导，auto_level=1 每日重算；
      // pct：方向跌达/涨达、tick 确认；custom 自选方向
      const derived =
        item.line === "custom"
          ? { direction }
          : item.line === "pct"
            ? { direction: item.direction }
            : { auto_level: item.autoLevel ?? 0 };
      const body: Record<string, unknown> = {
        code: stock.code,
        name: stock.name || stock.code,
        line: item.line,
        price_level: item.price,
        ...derived,
        ...(tolerance !== undefined && item.line !== "pct" ? { tolerance } : {}),
        ...(note.trim() ? { note: note.trim() } : {}),
        ...recurringBody,
      };
      try {
        await api.post<RuleMutationResp>("/api/alerts/rules", body);
        created += 1;
      } catch (e) {
        failures.push(`${item.label}：${e instanceof ApiError ? e.message : "添加失败"}`);
      }
    }
    if (zoneChecked) {
      // 买入区间单独提交：一次建两条（下沿 touch / 上沿 cross_above，均分钟确认）
      const lo = Number(zoneLo);
      const hi = Number(zoneHi);
      if (!zoneLo.trim() || !zoneHi.trim() || !Number.isFinite(lo) || !Number.isFinite(hi)
        || lo <= 0 || hi <= 0 || lo > hi) {
        failures.push("买入区间：上下沿必须大于 0 且下沿 ≤ 上沿");
      } else {
        try {
          const resp = await api.post<{ ok: boolean; created_count: number }>(
            "/api/alerts/rules",
            {
              code: stock.code,
              name: stock.name || stock.code,
              line: "buy_zone",
              price_level: lo,
              price_level_hi: hi,
              ...(tolerance !== undefined ? { tolerance } : {}),
              ...(note.trim() ? { note: note.trim() } : {}),
              ...recurringBody,
            },
          );
          created += resp.created_count;
        } catch (e) {
          failures.push(`买入区间：${e instanceof ApiError ? e.message : "添加失败"}`);
        }
      }
    }
    setSubmitting(false);
    // 逐行独立提交：任一失败指出是哪条，已成功的不回滚
    if (failures.length > 0) {
      setErr(`部分规则未添加成功（${failures.length}/${pending.length}）——${failures.join("；")}`);
    } else {
      setErr("");
      setMsg(`已添加 ${created} 条盯盘规则`);
    }
    if (created > 0) {
      // 成功后：股票/建议线位保留便于连续微调，自设价与备注清空
      setLines(lineInputsFromSuggest(suggest?.ok ? suggest : null));
      setCustomChecked(false);
      setCustomPrice("");
      setPctChecked(false);
      setPctLevel("");
      setZoneChecked(false);
      setZoneLo("");
      setZoneHi("");
      onCreated();
    }
  }

  const axisPrice = livePrice ?? suggest?.last_close ?? null;
  const axisMarkers: PriceMarker[] = LINE_ROW_META.flatMap((meta) => {
    const state = lines[meta.key];
    if (!state.checked) return [];
    const price = positiveNumber(state.price);
    return price == null
      ? []
      : [{
          id: `add-${meta.key}`,
          label: meta.label,
          price,
          kind: LINE_MARKER_KIND[meta.key],
        }];
  });
  if (customChecked) {
    const custom = positiveNumber(customPrice);
    if (custom != null) {
      axisMarkers.push({
        id: "add-custom",
        label: "自设提醒",
        price: custom,
        kind: "custom",
      });
    }
  }
  if (livePrice == null && suggest?.last_close != null) {
    axisMarkers.push({
      id: "last-close",
      label: "昨收",
      price: suggest.last_close,
      kind: "reference",
    });
  }
  const zoneLow = positiveNumber(zoneLo);
  const zoneHigh = positiveNumber(zoneHi);
  const axisBand: PriceBand | null =
    zoneChecked && zoneLow != null && zoneHigh != null && zoneLow <= zoneHigh
      ? { lo: zoneLow, hi: zoneHigh, label: "买入区间" }
      : null;
  const suggestedZone =
    suggest?.ok && suggest.buy_zone?.length === 2
      ? [
          Math.min(suggest.buy_zone[0], suggest.buy_zone[1]),
          Math.max(suggest.buy_zone[0], suggest.buy_zone[1]),
        ] as const
      : null;

  return (
    <Card>
      <CardHead
        title="添加盯盘规则"
        desc="选股后按最近真实日K带出买点、减仓线和最后一道线；先看价格轴，再按自己的判断微调。"
        right={
          <button
            onClick={() => setOpen((v) => !v)}
            className="flex items-center gap-1 rounded-lg border border-[var(--color-line)] px-3 py-1.5 text-xs font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
          >
            {open ? <X size={13} weight="bold" /> : <Plus size={13} weight="bold" />}
            {open ? "收起" : "添加规则"}
          </button>
        }
      />
      {open && (
        <div className="space-y-3 border-t border-[var(--color-line-soft)] px-5 py-4">
          <StockSearch
            initial={prefillCode}
            onPick={pick}
            clearOnPick
            submitLabel="选定"
            placeholder="搜索要盯的股票 / ETF：代码 / 名称或简写 / 拼音首字母"
          />
          {stock.code && (
            <div className="flex items-center gap-2 text-xs text-[var(--color-ink-soft)]">
              已选
              <span className="font-medium text-[var(--color-ink)]">
                {stock.name || stock.code}
              </span>
              <span className="tnum">{stock.code}</span>
              <button
                onClick={() => setStock({ code: "", name: "" })}
                title="清除已选"
                aria-label="清除已选股票"
                className="flex h-5 w-5 items-center justify-center rounded text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
              >
                <X size={11} />
              </button>
            </div>
          )}

          {suggestLoading ? (
            <div className="text-xs text-[var(--color-ink-faint)]">
              正在按最新收盘价计算关键价位…
            </div>
          ) : suggest?.ok ? (
            <div className="space-y-3 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface2)]/35 p-3">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <div className="min-w-0">
                  <p className="text-xs font-medium text-[var(--color-ink)]">
                    最近真实数据 · {suggest.last_date} 收盘
                  </p>
                  <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-[11px] text-[var(--color-ink-faint)]">
                    <span>
                      昨收 <span className="tnum text-[var(--color-ink-soft)]">{fmtNum(suggest.last_close ?? 0)}</span>
                    </span>
                    <span>
                      现价 <span className="tnum text-[var(--color-ink-soft)]">{livePrice != null ? fmtNum(livePrice) : "—"}</span>
                    </span>
                    <span>
                      近{suggest.recent_days ?? 20}日高{" "}
                      <span className="tnum text-[var(--color-ink-soft)]">
                        {suggest.recent_high != null ? fmtNum(suggest.recent_high) : "—"}
                      </span>
                    </span>
                    <span>
                      近{suggest.recent_days ?? 20}日低{" "}
                      <span className="tnum text-[var(--color-ink-soft)]">
                        {suggest.recent_low != null ? fmtNum(suggest.recent_low) : "—"}
                      </span>
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={applySuggestedDefaults}
                  className="rounded-lg border border-[var(--color-line)] px-2.5 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                >
                  恢复建议值
                </button>
              </div>

              <PriceAxis
                price={axisPrice}
                markers={axisMarkers}
                band={axisBand}
                low={suggest.recent_low}
                high={suggest.recent_high}
                rangeLabel={`近 ${suggest.recent_days ?? 20} 个交易日`}
                hint="勾选或修改下方线位，轴上的标记会实时移动；买入区间会显示为浅色色带。"
              />

              <div className="space-y-1.5">
                {LINE_ROW_META.map((meta) => {
                  const state = lines[meta.key];
                  const suggested = suggest[meta.key];
                  const suggestedText = suggested != null ? String(suggested) : "";
                  const changed =
                    state.price !== "" && suggestedText !== "" && state.price !== suggestedText;
                  return (
                    <div
                      key={meta.key}
                      className="grid gap-2 rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] px-3 py-2.5 sm:grid-cols-[minmax(110px,.7fr)_minmax(0,1.4fr)_minmax(170px,.9fr)] sm:items-center"
                    >
                      <label className="flex min-w-0 items-center gap-2">
                        <input
                          type="checkbox"
                          checked={state.checked}
                          onChange={() => toggleLine(meta.key)}
                          className={CHECKBOX_CLS}
                          aria-label={`启用${meta.label}线`}
                        />
                        <span
                          className="h-2 w-2 shrink-0 rounded-full"
                          style={{ backgroundColor: LINE_DOT_COLOR[meta.key] }}
                        />
                        <span className="text-sm font-medium text-[var(--color-ink)]">
                          {meta.label}
                        </span>
                      </label>
                      <div className="min-w-0">
                        <p className="text-xs leading-5 text-[var(--color-ink-soft)]">{meta.desc}</p>
                        <p className="text-[10px] leading-4 text-[var(--color-ink-faint)]">
                          {changed
                            ? "已改价：按你的价格固定，不再每日自动刷新"
                            : "使用建议价：每天按最新日K自动更新"}
                        </p>
                      </div>
                      <div className="flex items-center justify-end gap-1.5">
                        <input
                          value={state.price}
                          onChange={(e) => setLinePrice(meta.key, e.target.value)}
                          onKeyDown={(e) => e.key === "Enter" && submit()}
                          inputMode="decimal"
                          placeholder="线位"
                          aria-label={`${meta.label}线位`}
                          className={`${INPUT_CLS} w-24`}
                        />
                        {suggested != null && (
                          <button
                            type="button"
                            onClick={() => setLinePrice(meta.key, String(suggested))}
                            className="tnum rounded-lg border border-[var(--color-line)] px-2 py-1 text-[11px] text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                            title="恢复这条线的建议值"
                          >
                            建议 {fmtNum(suggested)}
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : stock.code ? (
            <div className="text-xs text-[var(--color-ink-faint)]">
              建议线位不可用（
              {SUGGEST_REASON_LABEL[suggest?.reason ?? ""] ?? "暂无数据"}
              ），可直接添加自设提醒价
            </div>
          ) : null}

          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-line-soft)] pt-3">
            <input
              type="checkbox"
              checked={pctChecked}
              onChange={() => setPctChecked((v) => !v)}
              className={CHECKBOX_CLS}
              aria-label="启用涨跌幅规则"
            />
            <span className="text-sm font-medium text-[var(--color-ink)]">涨跌幅</span>
            <select
              value={pctDirection}
              onChange={(e) => setPctDirection(e.target.value)}
              className={INPUT_CLS}
              title="当日涨跌幅达到该百分比时提醒（tick 即时触发，跨日长期有效）"
              aria-label="涨跌幅方向"
            >
              <option value="break_below">跌达</option>
              <option value="cross_above">涨达</option>
            </select>
            <input
              value={pctLevel}
              onChange={(e) => setPctLevel(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              inputMode="decimal"
              placeholder="阈值%，如 3"
              className={`${INPUT_CLS} w-28`}
              aria-label="涨跌幅阈值"
            />
            {liveChangePct != null && (
              <span
                className={`tnum text-xs ${
                  Math.abs(liveChangePct) >= Number(pctLevel || 0) && pctChecked
                    ? "text-[var(--color-gold)]"
                    : "text-[var(--color-ink-faint)]"
                }`}
              >
                现 {liveChangePct > 0 ? "+" : ""}
                {liveChangePct}%
                {pctChecked &&
                  Number(pctLevel) > 0 &&
                  Math.abs(liveChangePct) >= Number(pctLevel) &&
                  "（已越阈，提交后即刻触发）"}
              </span>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-line-soft)] pt-3">
            <input
              type="checkbox"
              checked={zoneChecked}
              onChange={() => setZoneChecked((v) => !v)}
              className={CHECKBOX_CLS}
              aria-label="启用买入区间"
            />
            <span className="text-sm font-medium text-[var(--color-ink)]">买入区间</span>
            <input
              value={zoneLo}
              onChange={(e) => setZoneLo(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              inputMode="decimal"
              placeholder="下沿，如 7.05"
              className={`${INPUT_CLS} w-28`}
              aria-label="买入区间下沿"
            />
            <span className="text-xs text-[var(--color-ink-faint)]">至</span>
            <input
              value={zoneHi}
              onChange={(e) => setZoneHi(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              inputMode="decimal"
              placeholder="上沿，如 7.60"
              className={`${INPUT_CLS} w-28`}
              aria-label="买入区间上沿"
            />
            {suggestedZone && (
              <button
                onClick={() => {
                  setZoneLo(String(suggestedZone[0]));
                  setZoneHi(String(suggestedZone[1]));
                }}
                className="tnum rounded-lg border border-[var(--color-line)] px-2 py-1 text-xs text-[var(--color-ink-faint)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
                title="按建议线位预填参考买入区间"
              >
                建议 {fmtNum(suggestedZone[0])}~{fmtNum(suggestedZone[1])}
              </button>
            )}
            <span className="text-xs text-[var(--color-ink-faint)]">
              上下沿各一条，触及/涨破需当分钟收盘确认
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2 border-t border-[var(--color-line-soft)] pt-3">
            <input
              type="checkbox"
              checked={customChecked}
              onChange={() => setCustomChecked((v) => !v)}
              className={CHECKBOX_CLS}
              aria-label="启用自设提醒价"
            />
            <span className="text-sm font-medium text-[var(--color-ink)]">自设提醒价</span>
            <select
              value={direction}
              onChange={(e) => setDirection(e.target.value)}
              className={INPUT_CLS}
              title="跌破穿透容差即触发；触及/涨破需当分钟收盘确认"
              aria-label="自设提醒价方向"
            >
              <option value="break_below">跌破</option>
              <option value="touch">触及</option>
              <option value="cross_above">涨破</option>
            </select>
            <input
              value={customPrice}
              onChange={(e) => setCustomPrice(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              inputMode="decimal"
              placeholder="价位，如 7.05"
              className={`${INPUT_CLS} w-32`}
            />
            <input
              value={tolerancePct}
              onChange={(e) => setTolerancePct(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              inputMode="decimal"
              placeholder="容差% · 默认 0.25"
              className={`${INPUT_CLS} w-32`}
              title="触发判定带宽：现价偏离线位该百分比以内算触线（对全部勾选行生效）"
            />
            <input
              value={note}
              onChange={(e) => setNote(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && submit()}
              placeholder="备注（可选）"
              className={`${INPUT_CLS} min-w-40 flex-1`}
            />
            <select
              value={validity}
              onChange={(e) => setValidity(e.target.value === "today" ? "today" : "long")}
              className={INPUT_CLS}
              title="长期=每日 08:55 自动重挂；仅今日=当日收盘后失效（对本次全部提交行生效）"
              aria-label="规则有效期"
            >
              <option value="long">长期有效</option>
              <option value="today">仅今日</option>
            </select>
            <button
              onClick={submit}
              disabled={submitting}
              className="rounded-lg bg-[var(--color-accent)] px-4 py-1.5 text-sm font-medium text-white transition-transform active:scale-[0.98] disabled:cursor-not-allowed disabled:opacity-60"
            >
              {submitting ? "添加中…" : "添加"}
            </button>
          </div>
          {err && <ErrorBox message={err} />}
          {!err && msg && (
            <div className="text-xs text-[var(--color-up)]">{msg}</div>
          )}
        </div>
      )}
    </Card>
  );
}
