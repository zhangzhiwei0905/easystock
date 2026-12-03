import { useCallback, useEffect, useRef, useState } from "react";
import type { CSSProperties } from "react";
import { createPortal } from "react-dom";
import { Link, useParams } from "react-router-dom";
import {
  ArrowClockwise,
  ChartLine,
  MagnifyingGlass,
  PencilSimple,
  Plus,
  SignOut,
  Trash,
  X,
} from "@phosphor-icons/react";
import {
  ApiError,
  authApi,
  clearToken,
  clearUsername,
  getToken,
  getUsername,
} from "../api/client";
import {
  fundApi,
  type FundDetailResp,
  type FundListResp,
  type FundRow,
  type FundSearchItem,
  type FundStockHolding,
} from "../api/fund";
import { Card, CardHead, EmptyState, Loading, Pill, Stat } from "../components/ui";
import StockLink from "../components/StockLink";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../lib/format";
import { isTradingHours } from "../lib/trading";
import { showToast } from "../lib/toast";
import AuthGate from "./portfolio/AuthGate";

const REFRESH_MS = 60000; // 后端估值缓存 30s < 60s 轮询，保证每次轮询拿到新数据

export default function Funds() {
  const [authed, setAuthed] = useState(!!getToken());
  if (!authed) return <AuthGate onAuthed={() => setAuthed(true)} />;
  return <FundsView onLogout={() => setAuthed(false)} />;
}

// ── 自选列表（轮询 60s，交易时段门控）──────────────────────────────────

function FundsView({ onLogout }: { onLogout: () => void }) {
  const [data, setData] = useState<FundListResp | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);
  const timer = useRef<number | null>(null);
  // 本页以盘中估值为目的：gate 存 state、定时重评估，开/收盘自动切换轮询
  const [trading, setTrading] = useState(isTradingHours);

  useEffect(() => {
    const tick = window.setInterval(() => setTrading(isTradingHours()), 30000);
    return () => window.clearInterval(tick);
  }, []);

  const load = useCallback(async () => {
    try {
      const r = await fundApi.list();
      setData(r);
      setErr("");
      setUpdatedAt(new Date());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        clearToken();
        onLogout();
        return;
      }
      // 失败保留旧数据；错误文案只在无数据可看时由下方 err 渲染主导
      setErr(e instanceof ApiError ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [onLogout]);

  useEffect(() => {
    load();
    if (trading) {
      timer.current = window.setInterval(load, REFRESH_MS);
      return () => {
        if (timer.current) window.clearInterval(timer.current);
      };
    }
  }, [load, trading]);

  async function logout() {
    try {
      await authApi.logout();
    } catch {
      /* ignore */
    }
    clearToken();
    clearUsername();
    showToast("已退出登录", "info");
    onLogout();
  }

  if (loading) return <Loading label="加载基金自选" />;

  const rows = data?.rows || [];
  const s = data?.summary;
  const totalPnl = (s?.today_pnl || 0) + (s?.estimated_pnl || 0);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-[var(--color-ink)]">基金持仓</h1>
          <div className="mt-2 flex flex-wrap items-center gap-2 text-sm text-[var(--color-ink-soft)]">
          <span
            className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs font-medium ${
              trading
                ? "border-[var(--color-up)]/30 bg-[var(--color-up-soft)] text-[var(--color-up)]"
                : "border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-faint)]"
            }`}
          >
            <span
              className={`h-1.5 w-1.5 rounded-full ${
                trading ? "bg-[var(--color-up)]" : "bg-[var(--color-ink-faint)]"
              }`}
            />
            {trading ? "交易中 · 每60秒刷新" : "已收盘 · 显示最近估值"}
          </span>
          {updatedAt && (
            <span className="tnum text-xs text-[var(--color-ink-faint)]">
              更新 {updatedAt.toLocaleTimeString("zh-CN")}
            </span>
          )}
          {getUsername() && (
            <span className="text-xs text-[var(--color-ink-faint)]">· {getUsername()}</span>
          )}
          </div>
        </div>
        <div className="flex gap-2">
          <button onClick={load} className={ghostBtnCls}>
            <ArrowClockwise size={15} /> 刷新
          </button>
          <button onClick={logout} className={ghostBtnCls}>
            <SignOut size={15} /> 锁定
          </button>
        </div>
      </div>

      {s && (
        <Card className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] sm:grid-cols-4">
          <Stat
            label={`今日收益${s.estimated_pnl ? "（估值+估算）" : ""}`}
            value={fmtSignedNum(totalPnl)}
            valueClass={dirColor(totalPnl)}
            sub={`估值 ${fmtSignedNum(s.today_pnl)}`}
          />
          <Stat
            label="重仓股估算收益"
            value={fmtSignedNum(s.estimated_pnl)}
            valueClass={dirColor(s.estimated_pnl)}
            sub="无盘中估值基金 · 仅供参考"
          />
          <Stat
            label="持有基金"
            value={`${s.count} 只`}
            sub={`${s.valued_count} 只有盘中估值`}
          />
          <Stat
            label="估值时间"
            value={s.estimate_time ? s.estimate_time.slice(11) : "-"}
            sub={s.estimate_time ? s.estimate_time.slice(0, 10) : "暂无盘中估值"}
          />
        </Card>
      )}

      {err && <p className="text-sm text-[var(--color-up)]">{err}</p>}

      <Card>
        <CardHead title="自选基金" desc={`${rows.length} 只`} />
        {rows.length === 0 ? (
          <EmptyState label="还没有自选基金，在下方搜索添加" />
        ) : (
          <>
            <div className="hidden overflow-x-auto border-t border-[var(--color-line-soft)] md:block">
              <table className="w-full text-sm">
                <thead>
                  <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                    {["基金", "盘中估值", "涨跌幅", "买入金额(元)", "今日收益", "操作"].map(
                      (h, i) => (
                        <th
                          key={h}
                          className={`px-4 py-2.5 font-normal ${i === 0 ? "text-left" : "text-right"}`}
                        >
                          {h}
                        </th>
                      )
                    )}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <FundTableRow key={row.id} row={row} onChanged={load} />
                  ))}
                </tbody>
              </table>
            </div>
            <div className="space-y-2 border-t border-[var(--color-line-soft)] p-2 md:hidden">
              {rows.map((row) => (
                <FundCard key={row.id} row={row} onChanged={load} />
              ))}
            </div>
          </>
        )}
      </Card>

      <AddFundCard onAdded={load} />
    </div>
  );
}

// ── 涨跌幅单元格：官方估值 / 重仓股估算 / 隔夜指数参考 / 暂无估值 四态 ──

function ChangePctCell({ row }: { row: FundRow }) {
  if (row.change_pct === null) {
    // QDII 净值反映前一晚美股收盘，隔夜指数涨跌仅作参考，不算当日收益
    if (row.ref_index) {
      const ref = row.ref_index;
      return (
        <span
          className={`tnum ${dirColor(ref.change_pct)}`}
          title={`美东 ${ref.quote_time || "-"} 收盘，参考口径`}
        >
          隔夜{ref.name} {fmtPct(ref.change_pct)}
          <span className="ml-1.5 align-middle">
            <Pill tone="gold">参考</Pill>
          </span>
        </span>
      );
    }
    return (
      <span className="text-[var(--color-ink-faint)]">
        暂无盘中估值
        {row.need_warmup && (
          <Link
            to={`/funds/${row.code}`}
            className="ml-1 text-[var(--color-accent-strong)] hover:underline"
          >
            看重仓股
          </Link>
        )}
      </span>
    );
  }
  return (
    <span className={`tnum font-semibold ${dirColor(row.change_pct)}`}>
      {fmtPct(row.change_pct)}
      {row.estimated && (
        <span className="ml-1.5 align-middle">
          <Pill tone="gold">估算</Pill>
        </span>
      )}
    </span>
  );
}

function FundTableRow({ row, onChanged }: { row: FundRow; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);

  return (
    <>
      <tr className="border-t border-[var(--color-line-soft)] transition-colors hover:bg-[var(--color-surface2)]/70">
        <td className="px-4 py-3 text-left">
          <Link to={`/funds/${row.code}`} className="hover:text-[var(--color-accent-strong)]">
            <div className="text-[var(--color-ink)]">{row.name}</div>
            <div className="tnum text-xs text-[var(--color-ink-faint)]">
              {row.code}
              {row.nav !== null && (
                <span className="ml-2">
                  上期净值 {fmtNum(row.nav, 4)}（{row.pdate || "-"}）
                </span>
              )}
            </div>
          </Link>
        </td>
        <td className="tnum px-4 py-3 text-right text-[var(--color-ink)]">
          {row.gsz !== null ? fmtNum(row.gsz, 4) : "-"}
          {row.gztime && (
            <div className="tnum text-xs text-[var(--color-ink-faint)]">
              {row.gztime.slice(11)}
            </div>
          )}
        </td>
        <td className="px-4 py-3 text-right">
          <ChangePctCell row={row} />
        </td>
        <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
          {row.amount > 0 ? fmtNum(row.amount, 0) : <span className="text-[var(--color-ink-faint)]">未录入</span>}
        </td>
        <td className={`tnum px-4 py-3 text-right ${dirColor(row.today_pnl)}`}>
          {row.today_pnl === null ? "-" : fmtSignedNum(row.today_pnl)}
        </td>
        <td className="px-3 py-3 text-right">
          <div className="flex justify-end gap-1.5">
            <RowAction title="修改金额" onClick={() => setEditing((v) => !v)}>
              <PencilSimple size={15} />
            </RowAction>
            <RowAction title="详情" asLink to={`/funds/${row.code}`}>
              <ChartLine size={15} />
            </RowAction>
            <RowAction
              title="删除"
              tone="danger"
              onClick={() => fundApi.remove(row.id).then(onChanged)}
            >
              <Trash size={15} />
            </RowAction>
          </div>
        </td>
      </tr>
      {editing && (
        <tr className="border-t border-[var(--color-line-soft)] bg-[linear-gradient(180deg,var(--color-surface2),var(--color-surface))]">
          <td colSpan={6} className="px-4 py-3">
            <AmountEditForm row={row} onDone={() => { setEditing(false); onChanged(); }} />
          </td>
        </tr>
      )}
    </>
  );
}

function FundCard({ row, onChanged }: { row: FundRow; onChanged: () => void }) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3">
      <div className="flex items-start justify-between">
        <Link to={`/funds/${row.code}`} className="min-w-0">
          <div className="truncate font-medium text-[var(--color-ink)]">{row.name}</div>
          <div className="tnum text-xs text-[var(--color-ink-faint)]">{row.code}</div>
        </Link>
        <div className="flex items-center gap-1">
          <RowAction title="修改金额" onClick={() => setEditing((v) => !v)}>
            <PencilSimple size={14} />
          </RowAction>
          <RowAction title="删除" tone="danger" onClick={() => fundApi.remove(row.id).then(onChanged)}>
            <Trash size={14} />
          </RowAction>
        </div>
      </div>
      <div className="mt-2 grid grid-cols-3 gap-2 text-xs">
        <div>
          <span className="text-[var(--color-ink-faint)]">估值</span>
          <div className="tnum text-[var(--color-ink)]">
            {row.gsz !== null ? fmtNum(row.gsz, 4) : "-"}
          </div>
        </div>
        <div>
          <span className="text-[var(--color-ink-faint)]">涨跌幅</span>
          <div>
            <ChangePctCell row={row} />
          </div>
        </div>
        <div className="text-right">
          <span className="text-[var(--color-ink-faint)]">今日收益</span>
          <div className={`tnum ${dirColor(row.today_pnl)}`}>
            {row.today_pnl === null ? "-" : fmtSignedNum(row.today_pnl)}
          </div>
        </div>
        <div className="col-span-3">
          <span className="text-[var(--color-ink-faint)]">买入金额</span>
          <div className="tnum text-[var(--color-ink-soft)]">
            {row.amount > 0 ? fmtNum(row.amount, 0) : "未录入（仅看涨跌幅）"}
          </div>
        </div>
      </div>
      {editing && (
        <div className="mt-3 border-t border-[var(--color-line-soft)] pt-3">
          <AmountEditForm row={row} onDone={() => { setEditing(false); onChanged(); }} />
        </div>
      )}
    </div>
  );
}

function RowAction({
  children,
  title,
  tone = "default",
  onClick,
  asLink = false,
  to = "",
}: {
  children: React.ReactNode;
  title: string;
  tone?: "default" | "danger";
  onClick?: () => void;
  asLink?: boolean;
  to?: string;
}) {
  const toneCls =
    tone === "danger"
      ? "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-faint)] hover:border-[var(--color-up)]/45 hover:text-[var(--color-up)]"
      : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-faint)] hover:border-[var(--color-accent)]/45 hover:text-[var(--color-accent-strong)]";
  const cls = `grid h-8 w-8 place-items-center rounded-lg border shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] transition-all hover:-translate-y-0.5 active:translate-y-0 ${toneCls}`;
  if (asLink) {
    return (
      <Link to={to} title={title} className={cls}>
        {children}
      </Link>
    );
  }
  return (
    <button type="button" title={title} onClick={onClick} className={cls}>
      {children}
    </button>
  );
}

function AmountEditForm({ row, onDone }: { row: FundRow; onDone: () => void }) {
  const [amount, setAmount] = useState(String(row.amount || ""));
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const value = parseFloat(amount);
  const invalid = amount.trim() !== "" && (Number.isNaN(value) || value < 0);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (invalid) return;
    setBusy(true);
    setErr("");
    try {
      await fundApi.updateAmount(row.id, Number.isNaN(value) ? 0 : value);
      onDone();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "保存失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-wrap items-center gap-3">
      <Pill tone="gold">买入金额(元)</Pill>
      <input
        value={amount}
        onChange={(e) => setAmount(e.target.value)}
        placeholder="留空表示仅看涨跌幅"
        inputMode="decimal"
        className={`${inputCls} tnum w-44`}
      />
      <button type="submit" disabled={busy || invalid} className={primaryBtnCls}>
        <PencilSimple size={14} /> {busy ? "保存中" : "保存"}
      </button>
      {row.change_pct !== null && !invalid && (
        <span className="tnum text-xs text-[var(--color-ink-faint)]">
          按当前涨跌幅今日收益 ≈{" "}
          {value > 0 ? fmtSignedNum((value * row.change_pct) / 100) : "-"}
        </span>
      )}
      {invalid && <span className="text-sm text-[var(--color-up)]">金额需为非负数字</span>}
      {err && <span className="text-sm text-[var(--color-up)]">{err}</span>}
    </form>
  );
}

// ── 搜索添加（下拉经 portal 渲染，避免被 Card 裁切）────────────────────

function AddFundCard({ onAdded }: { onAdded: () => void }) {
  const [picked, setPicked] = useState<FundSearchItem | null>(null);
  const [amount, setAmount] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!picked) return;
    setBusy(true);
    setErr("");
    try {
      await fundApi.add(picked.code, picked.name, parseFloat(amount) || 0);
      setPicked(null);
      setAmount("");
      onAdded();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "添加失败");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card className="p-4">
      <form onSubmit={submit} className="flex flex-wrap items-end gap-3">
        <label className="flex w-full flex-col gap-1.5 sm:w-auto">
          <span className="text-xs text-[var(--color-ink-faint)]">搜索基金</span>
          <FundSearchBox picked={picked} onPick={setPicked} />
        </label>
        <label className="flex flex-col gap-1.5">
          <span className="text-xs text-[var(--color-ink-faint)]">买入金额(元)</span>
          <input
            value={amount}
            onChange={(e) => setAmount(e.target.value)}
            placeholder="可不填，仅看涨跌幅"
            inputMode="decimal"
            className={`${inputCls} tnum w-44`}
          />
        </label>
        <button type="submit" disabled={busy || !picked} className={primaryBtnCls}>
          <Plus size={15} weight="bold" /> {busy ? "添加中" : "添加自选"}
        </button>
        <span className="basis-full text-xs text-[var(--color-ink-faint)]">
          今日收益 ≈ 买入金额 × 估值涨跌幅；无盘中估值的主动型基金看重仓股加权估算
        </span>
        {err && <span className="basis-full text-sm text-[var(--color-up)]">{err}</span>}
      </form>
    </Card>
  );
}

function FundSearchBox({
  picked,
  onPick,
}: {
  picked: FundSearchItem | null;
  onPick: (item: FundSearchItem | null) => void;
}) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<FundSearchItem[]>([]);
  const [open, setOpen] = useState(false);
  const [dropdownStyle, setDropdownStyle] = useState<CSSProperties>({});
  const boxRef = useRef<HTMLDivElement>(null);
  const menuRef = useRef<HTMLUListElement>(null);
  const seq = useRef(0);

  // 关闭下拉：点击输入框和菜单以外区域
  useEffect(() => {
    function onDoc(e: MouseEvent) {
      const target = e.target as Node;
      if (boxRef.current?.contains(target) || menuRef.current?.contains(target)) return;
      setOpen(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  useEffect(() => {
    const v = q.trim();
    if (!v) {
      setHits([]);
      setOpen(false);
      return;
    }
    const my = ++seq.current;
    const t = setTimeout(() => {
      fundApi
        .search(v)
        .then((d) => {
          if (my !== seq.current) return;
          setHits(d.results || []);
          setOpen(true);
        })
        .catch(() => {});
    }, 250);
    return () => clearTimeout(t);
  }, [q]);

  // 浮层定位：从输入框矩形推导 viewport fixed 坐标（组件规范：Card 内浮层走 portal）
  useEffect(() => {
    if (!open || hits.length === 0) return;
    const update = () => {
      const rect = boxRef.current?.getBoundingClientRect();
      if (!rect) return;
      const width = Math.min(Math.max(rect.width, 320), 420, window.innerWidth - 16);
      const left = Math.min(Math.max(8, rect.left), window.innerWidth - width - 8);
      setDropdownStyle({
        position: "fixed",
        left,
        top: rect.bottom + 8,
        width,
        maxHeight: 320,
        zIndex: 9999,
      });
    };
    update();
    window.addEventListener("resize", update);
    window.addEventListener("scroll", update, true);
    return () => {
      window.removeEventListener("resize", update);
      window.removeEventListener("scroll", update, true);
    };
  }, [open, hits.length]);

  const pickedLabel = picked ? `${picked.name}（${picked.code}）` : "";

  const dropdown =
    open && hits.length > 0
      ? createPortal(
          <ul
            ref={menuRef}
            style={dropdownStyle}
            className="overflow-auto rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] py-1 shadow-2xl shadow-black/40"
          >
            {hits.map((h) => (
              <li
                key={h.code}
                onMouseDown={(e) => {
                  e.preventDefault();
                  onPick(h);
                  setOpen(false);
                  setQ("");
                }}
                className="flex cursor-pointer items-center gap-3 px-4 py-2.5 hover:bg-[var(--color-accent-soft)]"
              >
                <span className="tnum w-16 shrink-0 text-sm text-[var(--color-accent-strong)]">
                  {h.code}
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm text-[var(--color-ink)]">
                    {h.name}
                  </span>
                  <span className="block text-xs text-[var(--color-ink-faint)]">
                    {h.fund_type || "基金"}
                    {h.company ? ` · ${h.company}` : ""}
                    {h.nav !== null ? ` · 净值 ${fmtNum(h.nav, 4)}` : ""}
                  </span>
                </span>
              </li>
            ))}
          </ul>,
          document.body
        )
      : null;

  return (
    <div ref={boxRef} className="relative w-full">
      {picked ? (
        <div className="flex min-h-11 w-full items-center justify-between gap-2 rounded-lg border border-[var(--color-accent)]/45 bg-[var(--color-accent-soft)]/50 px-3 py-2 text-sm text-[var(--color-ink)] sm:w-[22rem]">
          <span className="truncate">{pickedLabel}</span>
          <button
            type="button"
            aria-label="取消选择"
            onClick={() => onPick(null)}
            className="grid h-11 w-11 shrink-0 place-items-center rounded-md text-[var(--color-ink-faint)] hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
          >
            <X size={15} />
          </button>
        </div>
      ) : (
        <div className="relative w-full sm:w-[22rem]">
          <MagnifyingGlass
            size={17}
            className="pointer-events-none absolute left-3.5 top-1/2 -translate-y-1/2 text-[var(--color-ink-faint)]"
          />
          <input
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onFocus={() => hits.length && setOpen(true)}
            placeholder="代码 / 拼音 / 名称，如 白酒、161725"
            className={`${inputCls} w-full pl-10`}
          />
        </div>
      )}
      {dropdown}
    </div>
  );
}

// ── 基金详情：重仓股实时表现 + 资产配置 + 近 30 日净值 ─────────────────

export function FundsDetail() {
  const { code = "" } = useParams();
  const [data, setData] = useState<FundDetailResp | null>(null);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState("");
  const [updatedAt, setUpdatedAt] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      const r = await fundApi.detail(code);
      setData(r);
      setErr("");
      setUpdatedAt(new Date());
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [code]);

  useEffect(() => {
    setLoading(true);
    load();
  }, [load]);

  if (loading) return <Loading label="加载基金详情" />;
  if (!data) return <p className="text-sm text-[var(--color-up)]">{err || "加载失败"}</p>;

  const val = data.valuation;
  const hold = data.holdings;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-baseline gap-2">
          <Link to="/funds" className="text-sm text-[var(--color-accent-strong)] hover:underline">
            ← 返回自选
          </Link>
          <h1 className="text-lg font-semibold text-[var(--color-ink)]">
            {data.name || data.code}
          </h1>
          <span className="tnum text-xs text-[var(--color-ink-faint)]">{data.code}</span>
        </div>
        <div className="flex items-center gap-2 text-xs text-[var(--color-ink-faint)]">
          {updatedAt && <span className="tnum">更新 {updatedAt.toLocaleTimeString("zh-CN")}</span>}
          <button onClick={load} className={ghostBtnCls}>
            <ArrowClockwise size={15} /> 刷新
          </button>
        </div>
      </div>

      {err && <p className="text-sm text-[var(--color-up)]">{err}</p>}

      <Card className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] sm:grid-cols-4">
        <Stat
          label="盘中估值"
          value={val?.gsz !== null && val?.gsz !== undefined ? fmtNum(val.gsz, 4) : "暂无"}
          sub={val?.gztime ? `估值 ${val.gztime}` : "该基金无盘中估值"}
        />
        <Stat
          label="估值涨跌幅"
          value={val?.gszzl !== null && val?.gszzl !== undefined ? fmtPct(val.gszzl) : "-"}
          valueClass={dirColor(val?.gszzl ?? null)}
          sub={val?.pdate ? `上期净值 ${fmtNum(val.nav ?? NaN, 4)}（${val.pdate}）` : ""}
        />
        <Stat
          label="重仓股加权涨跌"
          value={hold?.weighted_change_pct != null ? fmtPct(hold.weighted_change_pct) : "-"}
          valueClass={dirColor(hold?.weighted_change_pct ?? null)}
          sub={hold ? `前十大合计 ${fmtNum(hold.total_ratio, 2)}%` : ""}
        />
        <Stat
          label="估算状态"
          value={
            val?.gszzl != null ? (
              <span className="text-[var(--color-ink)]">官方估值</span>
            ) : hold?.weighted_change_pct != null ? (
              <span className="text-[var(--color-gold)]">重仓股估算</span>
            ) : (
              <span className="text-[var(--color-ink-faint)]">暂无盘中估值</span>
            )
          }
          sub={hold?.report_label ? `${hold.report_label}（${hold.report_date}）` : ""}
        />
      </Card>

      <Card>
        <CardHead
          title="前十大重仓股实时表现"
          desc={
            hold?.report_label
              ? `${hold.report_label} · 截止 ${hold.report_date} · 加权贡献 = 占净值比 × 实时涨跌幅`
              : "暂无重仓股数据"
          }
        />
        {!hold || hold.stocks.length === 0 ? (
          <EmptyState label="暂无重仓股数据" />
        ) : (
          <div className="overflow-x-auto border-t border-[var(--color-line-soft)]">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  {["股票", "占净值比", "实时涨跌", "加权贡献", "持仓市值(万元)"].map((h, i) => (
                    <th
                      key={h}
                      className={`px-4 py-2.5 font-normal ${i === 0 ? "text-left" : "text-right"}`}
                    >
                      {h}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {hold.stocks.map((s) => (
                  <HoldingStockRow key={s.code} stock={s} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHead
            title="资产配置"
            desc={
              data.asset_allocation?.report_date
                ? `报告期 ${data.asset_allocation.report_date}`
                : "暂无数据"
            }
          />
          <div className="border-t border-[var(--color-line-soft)] p-5">
            <AllocationBars allocation={data.asset_allocation} />
          </div>
        </Card>
        <Card>
          <CardHead title="近 30 日单位净值" desc="收盘后更新，盘中估值不在此列" />
          <div className="border-t border-[var(--color-line-soft)] p-5">
            <NavSparkline code={data.code} points={data.nav_history} />
          </div>
        </Card>
      </div>
    </div>
  );
}

function HoldingStockRow({ stock }: { stock: FundStockHolding }) {
  const contribution = stock.contribution;
  // 美股 ticker（AAPL）没有 A 股详情页，不生成链接
  const isAShare = stock.is_a_share ?? /^\d{6}$/.test(stock.code);
  const nameBlock = (
    <>
      <div className="text-[var(--color-ink)]">{stock.name}</div>
      <div className="tnum text-xs text-[var(--color-ink-faint)]">{stock.code}</div>
    </>
  );
  return (
    <tr className="border-t border-[var(--color-line-soft)] transition-colors hover:bg-[var(--color-surface2)]/70">
      <td className="px-4 py-3 text-left">
        {isAShare ? (
          <StockLink code={stock.code} name={stock.name} className="hover:text-[var(--color-accent-strong)]">
            {nameBlock}
          </StockLink>
        ) : (
          nameBlock
        )}
      </td>
      <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
        {stock.ratio !== null ? `${fmtNum(stock.ratio, 2)}%` : "-"}
        {stock.shares_wan !== null && (
          <div className="tnum text-xs text-[var(--color-ink-faint)]">
            {fmtNum(stock.shares_wan, 0)} 万股
          </div>
        )}
      </td>
      <td className={`tnum px-4 py-3 text-right ${dirColor(stock.change_pct)}`}>
        {stock.change_pct === null ? "-" : fmtPct(stock.change_pct)}
      </td>
      <td className="px-4 py-3">
        <div className={`tnum text-right ${dirColor(contribution)}`}>
          {contribution === null ? "-" : `${fmtSignedNum(contribution, 3)}%p`}
        </div>
        {contribution !== null && contribution !== 0 && (
          <div className="mt-1 ml-auto h-1.5 w-24 rounded-full bg-[var(--color-line-soft)]">
            <ContributionBar contribution={contribution} />
          </div>
        )}
      </td>
      <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
        {stock.mv_wan !== null ? fmtNum(stock.mv_wan, 0) : "-"}
      </td>
    </tr>
  );
}

/** 贡献条：宽度按 |contribution| / 该基金最大 |contribution| 缩放，方向决定颜色 */
function ContributionBar({ contribution }: { contribution: number }) {
  return (
    <div
      className="h-1.5 rounded-full"
      style={{
        width: `${Math.min(Math.abs(contribution) * 400, 100)}%`,
        background: `color-mix(in srgb, ${
          contribution > 0 ? "var(--color-up)" : "var(--color-down)"
        } 70%, transparent)`,
      }}
    />
  );
}

function AllocationBars({
  allocation,
}: {
  allocation: { report_date: string; stock: number | null; bond: number | null; cash: number | null } | null;
}) {
  if (!allocation || (allocation.stock == null && allocation.bond == null && allocation.cash == null)) {
    return <EmptyState label="暂无资产配置数据" />;
  }
  const items = [
    { label: "股票", value: allocation.stock, token: "var(--color-up)" },
    { label: "债券", value: allocation.bond, token: "var(--color-accent)" },
    { label: "现金", value: allocation.cash, token: "var(--color-gold)" },
  ];
  return (
    <div className="space-y-4">
      {items.map(({ label, value, token }) => (
        <div key={label}>
          <div className="mb-1.5 flex items-center justify-between text-sm">
            <span className="text-[var(--color-ink-soft)]">{label}</span>
            <span className="tnum font-semibold text-[var(--color-ink)]">
              {value !== null ? `${fmtNum(value, 2)}%` : "-"}
            </span>
          </div>
          <div className="h-2.5 rounded-full bg-[var(--color-line-soft)]">
            <div
              className="h-2.5 rounded-full"
              style={{
                width: `${Math.min(value ?? 0, 100)}%`,
                background: `color-mix(in srgb, ${token} 65%, transparent)`,
              }}
            />
          </div>
        </div>
      ))}
      <p className="text-xs text-[var(--color-ink-faint)]">
        占净值比例来自最新定期报告，其余为其他资产。
      </p>
    </div>
  );
}

/** 近 30 日净值走势（轻量 SVG 折线，无需 ECharts） */
function NavSparkline({
  code,
  points,
}: {
  code: string;
  points: { date: string; nav: number | null; acc_nav: number | null; change_pct: number | null }[];
}) {
  const pts = points.filter((p) => p.nav !== null).slice().reverse();
  if (pts.length < 2) return <EmptyState label="暂无净值数据" />;
  const values = pts.map((p) => p.nav as number);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const w = 100;
  const h = 36;
  const path = pts
    .map((p, i) => {
      const x = (i / (pts.length - 1)) * w;
      const y = h - (((p.nav as number) - min) / (max - min || 1)) * h;
      return `${i === 0 ? "M" : "L"}${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");
  const first = values[0];
  const last = values[values.length - 1];
  const periodPct = ((last / first - 1) * 100) || 0;
  return (
    <div>
      <div className="mb-2 flex items-baseline justify-between">
        <span className="tnum text-2xl font-semibold text-[var(--color-ink)]">
          {fmtNum(last, 4)}
        </span>
        <span className={`tnum text-sm ${dirColor(periodPct)}`}>
          30日 {fmtPct(periodPct)}
        </span>
      </div>
      <svg
        viewBox={`0 0 ${w} ${h}`}
        preserveAspectRatio="none"
        role="img"
        aria-label={`${code} 近30日单位净值走势`}
        className="h-24 w-full"
      >
        <path
          d={path}
          fill="none"
          stroke="var(--color-accent)"
          strokeWidth={1.5}
          strokeLinejoin="round"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      <div className="mt-1 flex justify-between text-xs text-[var(--color-ink-faint)]">
        <span className="tnum">{pts[0].date}</span>
        <span className="tnum">
          区间 {fmtNum(min, 4)} ~ {fmtNum(max, 4)}
        </span>
        <span className="tnum">{pts[pts.length - 1].date}</span>
      </div>
    </div>
  );
}

const inputCls =
  "min-h-11 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

const primaryBtnCls =
  "flex min-h-11 items-center gap-1.5 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-semibold text-white transition-colors hover:bg-[color-mix(in_srgb,var(--color-accent)_88%,black)] disabled:opacity-50";

const ghostBtnCls =
  "flex min-h-11 items-center gap-1.5 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/45 hover:text-[var(--color-ink)]";
