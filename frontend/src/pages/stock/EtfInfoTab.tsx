import { useFetch } from "../../lib/useFetch";
import type { Quote } from "../../api/client";
import type {
  FundInfoResp,
  FundNavPoint,
  FundStockHolding,
} from "../../api/fund";
import { Card, CardHead, EmptyState, ErrorBox, Loading, Stat } from "../../components/ui";
import StockLink from "../../components/StockLink";
import { dirColor, fmtNum, fmtPct, fmtSignedNum } from "../../lib/format";

/** ETF/LOF 基金资料：净值、IOPV、季报重仓、资产配置与净值走势。 */
export default function EtfInfoTab({
  code,
  quote,
}: {
  code: string;
  quote?: Partial<Quote>;
}) {
  const { data, loading, error } = useFetch<FundInfoResp>(
    `/api/stock/${code}/fund-info`
  );

  if (loading) return <Loading label="加载基金资料" />;
  if (error) return <ErrorBox message={error} />;
  if (!data || !data.is_fund) {
    return <EmptyState label="这不是场内基金，暂无基金资料" />;
  }

  const valuation = data.valuation;
  const holdings = data.holdings;
  const allocation = data.asset_allocation;
  const iopv = quote?.iopv && quote.iopv > 0 ? quote.iopv : undefined;
  const premium =
    iopv && quote?.premium_pct != null ? quote.premium_pct : undefined;
  const quotedNav = quote?.nav && quote.nav > 0 ? quote.nav : undefined;

  return (
    <div className="space-y-4">
      <Card>
        <CardHead
          title="基金概况"
          desc={
            valuation?.pdate
              ? `最新净值 ${fmtNum(valuation.nav, 4)}（${valuation.pdate}） · 盘中交易价以行情为准`
              : "净值来自天天基金，盘中实时参考 IOPV"
          }
        />
        <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)] sm:grid-cols-4">
          <Stat
            label="IOPV 参考净值"
            value={fmtNum(iopv, 4)}
            sub="交易所盘中参考净值"
            valueClass="text-[var(--color-accent-strong)]"
          />
          <Stat
            label="溢折价率"
            value={fmtPct(premium)}
            valueClass={dirColor(premium)}
            sub="交易价相对 IOPV"
          />
          <Stat
            label="最新单位净值"
            value={fmtNum(valuation?.nav ?? quotedNav, 4)}
            sub={valuation?.pdate ? `净值日 ${valuation.pdate}` : "暂无净值"}
          />
          <Stat
            label="可报价重仓加权"
            value={
              holdings?.weighted_change_pct != null
                ? fmtPct(holdings.weighted_change_pct)
                : "-"
            }
            valueClass={dirColor(holdings?.weighted_change_pct)}
            sub={
              holdings
                ? `前十大合计 ${fmtNum(holdings.total_ratio, 2)}% · 海外持仓不计`
                : "暂无季报"
            }
          />
        </div>
      </Card>

      <Card>
        <CardHead
          title="前十大重仓"
          desc={
            holdings?.report_label
              ? `${holdings.report_label} · 截止 ${holdings.report_date} · 仅 A 股/美股持仓带实时涨跌`
              : "暂无季报重仓数据"
          }
        />
        {!holdings || holdings.stocks.length === 0 ? (
          <EmptyState label="暂无重仓股数据" />
        ) : (
          <div className="overflow-x-auto border-t border-[var(--color-line-soft)]">
            <table className="w-full min-w-[680px] text-sm">
              <thead>
                <tr className="bg-[var(--color-surface2)]/55 text-[11px] font-medium text-[var(--color-ink-faint)]">
                  {["持仓", "市场", "占净值比", "实时涨跌", "加权贡献", "持仓市值(万元)"].map(
                    (title, index) => (
                      <th
                        key={title}
                        className={`px-4 py-2.5 font-normal ${
                          index === 0 ? "text-left" : "text-right"
                        }`}
                      >
                        {title}
                      </th>
                    ),
                  )}
                </tr>
              </thead>
              <tbody>
                {holdings.stocks.map((stock) => (
                  <HoldingRow key={`${stock.market}-${stock.code}`} stock={stock} />
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      <div className="grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHead
            title="资产配置"
            desc={
              allocation?.report_date
                ? `报告期 ${allocation.report_date}`
                : "暂无资产配置数据"
            }
          />
          {allocation ? (
            <div className="space-y-4 border-t border-[var(--color-line-soft)] px-5 py-5">
              <AllocationBar label="股票" value={allocation.stock} tone="accent" />
              <AllocationBar label="债券" value={allocation.bond} tone="gold" />
              <AllocationBar label="现金" value={allocation.cash} tone="muted" />
            </div>
          ) : (
            <EmptyState label="暂无资产配置数据" />
          )}
        </Card>

        <Card>
          <CardHead
            title="近 30 日单位净值"
            desc="收盘后更新，盘中交易价相对 IOPV 的溢折价见上方"
          />
          <div className="border-t border-[var(--color-line-soft)] px-5 py-5">
            <NavTrend points={data.nav_history} />
          </div>
        </Card>
      </div>
    </div>
  );
}

function HoldingRow({ stock }: { stock: FundStockHolding }) {
  const isAShare = stock.is_a_share ?? /^\d{6}$/.test(stock.code);
  const market = isAShare
    ? "A股"
    : ["105", "106", "107"].includes(stock.market || "")
      ? "美股"
      : stock.market === "116"
        ? "港股"
        : "海外";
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
          <StockLink
            code={stock.code}
            name={stock.name}
            className="hover:text-[var(--color-accent-strong)]"
          >
            {nameBlock}
          </StockLink>
        ) : (
          nameBlock
        )}
      </td>
      <td className="px-4 py-3 text-right text-xs text-[var(--color-ink-faint)]">
        {market}
      </td>
      <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
        {stock.ratio !== null ? `${fmtNum(stock.ratio, 2)}%` : "-"}
      </td>
      <td className={`tnum px-4 py-3 text-right ${dirColor(stock.change_pct)}`}>
        {stock.change_pct == null ? "-" : fmtPct(stock.change_pct)}
      </td>
      <td className={`tnum px-4 py-3 text-right ${dirColor(stock.contribution)}`}>
        {stock.contribution == null ? "-" : `${fmtSignedNum(stock.contribution, 3)}%p`}
      </td>
      <td className="tnum px-4 py-3 text-right text-[var(--color-ink-soft)]">
        {stock.mv_wan != null ? fmtNum(stock.mv_wan, 0) : "-"}
      </td>
    </tr>
  );
}

function AllocationBar({
  label,
  value,
  tone,
}: {
  label: string;
  value: number | null;
  tone: "accent" | "gold" | "muted";
}) {
  const pct = Math.max(0, Math.min(value ?? 0, 100));
  const color = {
    accent: "var(--color-accent)",
    gold: "var(--color-gold)",
    muted: "var(--color-ink-faint)",
  }[tone];
  return (
    <div>
      <div className="mb-1.5 flex items-center justify-between text-xs text-[var(--color-ink-soft)]">
        <span>{label}</span>
        <span className="tnum">{value == null ? "-" : `${fmtNum(value, 2)}%`}</span>
      </div>
      <div className="h-2 rounded-full bg-[var(--color-line-soft)]">
        <div
          className="h-2 rounded-full"
          style={{ width: `${pct}%`, background: color }}
        />
      </div>
    </div>
  );
}

function NavTrend({ points }: { points: FundNavPoint[] }) {
  const rows = points
    .filter((point) => point.nav != null)
    .slice()
    .reverse();
  if (rows.length < 2) return <EmptyState label="暂无足够净值数据" />;

  const values = rows.map((point) => Number(point.nav));
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const width = 600;
  const height = 150;
  const pad = 10;
  const coords = values
    .map((value, index) => {
      const x = pad + (index / (values.length - 1)) * (width - pad * 2);
      const y = pad + ((max - value) / span) * (height - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const first = rows[0];
  const last = rows[rows.length - 1];
  const change =
    first.nav && last.nav ? (Number(last.nav) / Number(first.nav) - 1) * 100 : null;

  return (
    <div>
      <div className="mb-3 flex items-end justify-between gap-3">
        <div>
          <div className="tnum text-2xl font-semibold text-[var(--color-ink)]">
            {fmtNum(last.nav, 4)}
          </div>
          <div className="mt-0.5 text-xs text-[var(--color-ink-faint)]">
            {last.date} · 区间 {fmtPct(change)}
          </div>
        </div>
        <div className="tnum text-right text-xs text-[var(--color-ink-faint)]">
          <div>最高 {fmtNum(max, 4)}</div>
          <div className="mt-1">最低 {fmtNum(min, 4)}</div>
        </div>
      </div>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        className="h-36 w-full overflow-visible"
        role="img"
        aria-label="近30日单位净值走势"
      >
        <polyline
          points={coords}
          fill="none"
          stroke="var(--color-accent)"
          strokeWidth="2.5"
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      </svg>
    </div>
  );
}
