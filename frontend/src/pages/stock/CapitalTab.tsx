import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, EmptyState } from "../../components/ui";
import { fmtWan, fmtNum, dirColor } from "../../lib/format";
import type {
  DragonTigerData,
  MarginRow,
  BlockTradeRow,
  HolderRow,
  DividendRow,
  LockupData,
} from "../../api/client";

function ListCard({
  title,
  desc,
  empty,
  children,
}: {
  title: string;
  desc?: string;
  empty: boolean;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHead title={title} desc={desc} />
      {empty ? <EmptyState /> : <div className="border-t border-[var(--color-line-soft)]">{children}</div>}
    </Card>
  );
}

/** 资金面六个源各自独立请求、独立渲染：快的面板先出来，谁也不等谁。 */
function Panel<T>({
  code,
  suffix,
  render,
}: {
  code: string;
  suffix: string;
  render: (data: T) => React.ReactNode;
}) {
  const { data, loading, error } = useFetch<T>(`/api/stock/${code}/${suffix}`);
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  return <>{data == null ? null : render(data)}</>;
}

const rowCls = "flex items-center justify-between px-5 py-2.5 text-sm border-b border-[var(--color-line-soft)] last:border-0";

function DragonTigerCard({ code }: { code: string }) {
  return (
    <Panel<DragonTigerData>
      code={code}
      suffix="dragon-tiger"
      render={(data) => {
        const dt = data.records || [];
        return (
          <ListCard title="龙虎榜" desc="近30日上榜" empty={dt.length === 0}>
            {dt.map((r, i) => (
              <div key={i} className={rowCls}>
                <div className="min-w-0">
                  <span className="tnum text-xs text-[var(--color-ink-faint)]">{r.date}</span>
                  <span className="ml-2 text-[var(--color-ink-soft)]">{r.reason}</span>
                </div>
                <span className={`tnum ${dirColor(r.net_buy)}`}>{fmtWan(r.net_buy)}</span>
              </div>
            ))}
          </ListCard>
        );
      }}
    />
  );
}

function MarginCard({ code }: { code: string }) {
  return (
    <Panel<MarginRow[]>
      code={code}
      suffix="margin"
      render={(margin) => (
        <ListCard title="融资融券" desc="融资余额 / 融券余额" empty={margin.length === 0}>
          {margin.slice(0, 8).map((m, i) => (
            <div key={i} className={rowCls}>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{m.date}</span>
              <span className="tnum text-[var(--color-ink)]">
                融资 {fmtNum(m.rzye / 1e8)}亿
                <span className="ml-3 text-[var(--color-ink-soft)]">
                  融券 {fmtNum(m.rqye / 1e8)}亿
                </span>
              </span>
            </div>
          ))}
        </ListCard>
      )}
    />
  );
}

function BlockTradeCard({ code }: { code: string }) {
  return (
    <Panel<BlockTradeRow[]>
      code={code}
      suffix="block-trade"
      render={(block) => (
        <ListCard title="大宗交易" desc="成交价 / 溢价 / 买方" empty={block.length === 0}>
          {block.slice(0, 8).map((b, i) => (
            <div key={i} className={rowCls}>
              <div className="min-w-0">
                <span className="tnum text-xs text-[var(--color-ink-faint)]">{b.date}</span>
                <span className="ml-2 truncate text-[var(--color-ink-soft)]">{b.buyer}</span>
              </div>
              <span className="tnum">
                <span className="text-[var(--color-ink)]">{fmtNum(b.price)}</span>
                <span className={`ml-2 ${dirColor(b.premium_pct)}`}>{fmtNum(b.premium_pct)}%</span>
              </span>
            </div>
          ))}
        </ListCard>
      )}
    />
  );
}

function HoldersCard({ code }: { code: string }) {
  return (
    <Panel<HolderRow[]>
      code={code}
      suffix="holders"
      render={(holders) => (
        <ListCard title="股东户数" desc="环比变化（减少=筹码集中）" empty={holders.length === 0}>
          {holders.slice(0, 8).map((h, i) => (
            <div key={i} className={rowCls}>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{h.date}</span>
              <span className="tnum text-[var(--color-ink)]">
                {fmtNum(h.holder_num, 0)} 户
                <span className={`ml-3 ${dirColor(-h.change_ratio)}`}>
                  {fmtNum(h.change_ratio)}%
                </span>
              </span>
            </div>
          ))}
        </ListCard>
      )}
    />
  );
}

function DividendsCard({ code }: { code: string }) {
  return (
    <Panel<DividendRow[]>
      code={code}
      suffix="dividends"
      render={(div) => (
        <ListCard title="分红送转" empty={div.length === 0}>
          {div.slice(0, 8).map((d, i) => (
            <div key={i} className={rowCls}>
              <span className="tnum text-xs text-[var(--color-ink-faint)]">{d.date}</span>
              <span className="text-[var(--color-ink-soft)]">
                派息 <b className="tnum text-[var(--color-ink)]">{d.bonus_rmb}</b> 元 · 转 {d.transfer_ratio} · 送 {d.bonus_ratio}
              </span>
            </div>
          ))}
        </ListCard>
      )}
    />
  );
}

function LockupCard({ code }: { code: string }) {
  return (
    <Panel<LockupData>
      code={code}
      suffix="lockup"
      render={(data) => {
        const lockUp = data.upcoming || [];
        const lockHist = data.history || [];
        return (
          <ListCard
            title="限售解禁"
            desc={`未来 ${lockUp.length} 批 · 历史 ${lockHist.length} 批`}
            empty={lockUp.length === 0 && lockHist.length === 0}
          >
            {(lockUp.length ? lockUp : lockHist).slice(0, 8).map((l, i) => (
              <div key={i} className={rowCls}>
                <div className="min-w-0">
                  <span className="tnum text-xs text-[var(--color-ink-faint)]">{l.date}</span>
                  <span className="ml-2 truncate text-[var(--color-ink-soft)]">{l.type}</span>
                </div>
                <span className="tnum text-[var(--color-ink)]">{fmtNum(l.ratio)}%</span>
              </div>
            ))}
          </ListCard>
        );
      }}
    />
  );
}

export default function CapitalTab({ code }: { code: string }) {
  return (
    <div className="grid gap-4 lg:grid-cols-2">
      <DragonTigerCard code={code} />
      <MarginCard code={code} />
      <BlockTradeCard code={code} />
      <HoldersCard code={code} />
      <DividendsCard code={code} />
      <LockupCard code={code} />
    </div>
  );
}
