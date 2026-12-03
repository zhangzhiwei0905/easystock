import { useState } from "react";
import { Link } from "react-router-dom";
import { ChartLine, PencilSimple, Trash } from "@phosphor-icons/react";
import { ApiError } from "../../api/client";
import { fundApi, type FundRow } from "../../api/fund";
import { Card, CardHead, EmptyState, Pill } from "../../components/ui";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../../lib/format";

const inputCls =
  "min-h-11 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-3 py-2 text-base text-[var(--color-ink)] outline-none transition-colors placeholder:text-[var(--color-ink-faint)] focus:border-[var(--color-accent)] md:text-sm";

const primaryBtnCls =
  "flex min-h-11 items-center justify-center gap-1.5 rounded-full bg-[var(--color-accent)] px-5 py-2 text-sm font-semibold text-[#fcfcfd] transition-colors hover:bg-[var(--color-accent-strong)] disabled:opacity-50";

export default function FundHoldingsSection({
  rows,
  privacyHidden,
  onChanged,
}: {
  rows: FundRow[];
  privacyHidden: boolean;
  onChanged: () => void;
}) {
  return (
    <Card>
      <CardHead title="场外基金" desc={`${rows.length} 只 · 盘中每 60 秒更新估值`} />
      {rows.length === 0 ? (
        <EmptyState label="还没有场外基金持仓，可在上方搜索代码或名称添加" />
      ) : (
        <>
          <div className="hidden overflow-x-auto border-t border-[var(--color-line-soft)] md:block">
            <table className="w-full text-sm">
              <thead>
                <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  {["基金", "盘中估值", "涨跌幅", "持有金额(元)", "今日收益", "操作"].map(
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
                  <FundTableRow
                    key={row.id}
                    row={row}
                    privacyHidden={privacyHidden}
                    onChanged={onChanged}
                  />
                ))}
              </tbody>
            </table>
          </div>
          <div className="space-y-2 border-t border-[var(--color-line-soft)] p-2.5 md:hidden">
            {rows.map((row) => (
              <FundCard
                key={row.id}
                row={row}
                privacyHidden={privacyHidden}
                onChanged={onChanged}
              />
            ))}
          </div>
        </>
      )}
    </Card>
  );
}

function ChangePctCell({ row }: { row: FundRow }) {
  if (row.change_pct === null) {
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

function FundTableRow({
  row,
  privacyHidden,
  onChanged,
}: {
  row: FundRow;
  privacyHidden: boolean;
  onChanged: () => void;
}) {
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
          {privacyHidden ? (
            "****"
          ) : row.amount > 0 ? (
            fmtNum(row.amount, 0)
          ) : (
            <span className="text-[var(--color-ink-faint)]">未录入</span>
          )}
        </td>
        <td className={`tnum px-4 py-3 text-right ${privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.today_pnl)}`}>
          {privacyHidden ? "****" : row.today_pnl === null ? "-" : fmtSignedNum(row.today_pnl)}
        </td>
        <td className="px-3 py-3 text-right">
          <div className="flex justify-end gap-1.5">
            <RowAction title="修改金额" onClick={() => setEditing((v) => !v)}>
              <PencilSimple size={15} />
            </RowAction>
            <RowAction title="基金详情" asLink to={`/funds/${row.code}`}>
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
            <AmountEditForm
              row={row}
              onDone={() => {
                setEditing(false);
                onChanged();
              }}
            />
          </td>
        </tr>
      )}
    </>
  );
}

function FundCard({
  row,
  privacyHidden,
  onChanged,
}: {
  row: FundRow;
  privacyHidden: boolean;
  onChanged: () => void;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="rounded-lg border border-[var(--color-line-soft)] bg-[var(--color-surface)] p-3">
      <div className="flex items-start justify-between gap-2">
        <Link to={`/funds/${row.code}`} className="min-w-0 flex-1">
          <div className="truncate font-medium text-[var(--color-ink)]">{row.name}</div>
          <div className="tnum text-xs text-[var(--color-ink-faint)]">
            {row.code}
            {row.nav !== null && <span className="ml-2">净值 {fmtNum(row.nav, 4)}</span>}
          </div>
        </Link>
        <div className="flex shrink-0 items-center gap-1.5">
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
      </div>
      <div className="mt-2.5 grid grid-cols-3 gap-2 text-xs">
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
          <div className={`tnum ${privacyHidden ? "text-[var(--color-ink-faint)]" : dirColor(row.today_pnl)}`}>
            {privacyHidden ? "****" : row.today_pnl === null ? "-" : fmtSignedNum(row.today_pnl)}
          </div>
        </div>
        <div className="col-span-3">
          <span className="text-[var(--color-ink-faint)]">持有金额：</span>
          <span className="tnum text-[var(--color-ink-soft)]">
            {privacyHidden
              ? "****"
              : row.amount > 0
                ? fmtNum(row.amount, 0)
                : "未录入（仅看涨跌幅）"}
          </span>
        </div>
      </div>
      {editing && (
        <div className="mt-3 border-t border-[var(--color-line-soft)] pt-3">
          <AmountEditForm
            row={row}
            onDone={() => {
              setEditing(false);
              onChanged();
            }}
          />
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
  const cls = `grid h-9 w-9 place-items-center rounded-lg border shadow-[inset_0_1px_0_rgba(255,255,255,0.035)] transition-all hover:-translate-y-0.5 active:translate-y-0 md:h-8 md:w-8 ${toneCls}`;
  if (asLink) {
    return (
      <Link to={to} title={title} aria-label={title} className={cls}>
        {children}
      </Link>
    );
  }
  return (
    <button type="button" title={title} aria-label={title} onClick={onClick} className={cls}>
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
      <Pill tone="gold">持有金额(元)</Pill>
      <input
        value={amount}
        onChange={(e) => setAmount(e.target.value)}
        placeholder="留空表示仅看涨跌幅"
        inputMode="decimal"
        className={`${inputCls} tnum w-full sm:w-44`}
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
