import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { BellRinging } from "@phosphor-icons/react";
import { useFetch } from "../../lib/useFetch";
import type { Quote, StockQuoteResponse } from "../../api/client";
import { Tabs, Card } from "../../components/ui";
import AddToGroupButton from "../../components/AddToGroupButton";
import { fmtNum, fmtPct, fmtSignedNum, dirColor } from "../../lib/format";
import type { StockHist } from "../../lib/history";
import { instrumentBadge, isFundCode } from "../../lib/instrument";
import { useAdminStatus } from "../../lib/useAdminStatus";
import AiSummary from "./AiSummary";
import OverviewTab from "./OverviewTab";
import EtfInfoTab from "./EtfInfoTab";
import FundFlowTab from "./FundFlowTab";
import SectorsTab from "./SectorsTab";
import FinancialsTab from "./FinancialsTab";
import ValuationTab from "./ValuationTab";
import ReportsTab from "./ReportsTab";
import CapitalTab from "./CapitalTab";
import NewsTab from "./NewsTab";
import AnnouncementsTab from "./AnnouncementsTab";

const STOCK_TABS = [
  { id: "overview", label: "概览" },
  { id: "fundflow", label: "资金流" },
  { id: "sectors", label: "板块归属" },
  { id: "financials", label: "财务" },
  { id: "valuation", label: "估值" },
  { id: "reports", label: "研报" },
  { id: "capital", label: "资金面" },
  { id: "news", label: "舆情" },
  { id: "announcements", label: "公告" },
];

const FUND_TABS = [
  { id: "overview", label: "概览" },
  { id: "fundinfo", label: "基金资料" },
  { id: "fundflow", label: "资金流" },
  { id: "news", label: "舆情" },
  { id: "announcements", label: "公告" },
];

function normalizeStockCode(code?: string): string {
  return (code || "").replace(/\D/g, "").slice(0, 6);
}

/** 个股详情主体：综合分析页与日报/速查抽屉共用，窄屏和抽屉宽度下自适应。 */
export default function StockDetail({
  code,
  onNameResolved,
}: {
  code: string;
  onNameResolved?: (item: StockHist) => void;
}) {
  const [tab, setTab] = useState("overview");
  const normalizedCode = normalizeStockCode(code);
  const isFund = isFundCode(normalizedCode);
  const tabs = isFund ? FUND_TABS : STOCK_TABS;
  const quoteResponse = useFetch<StockQuoteResponse>(
    normalizedCode ? `/api/stock/${normalizedCode}/quote` : null
  );
  const quote = quoteResponse.data?.code === normalizedCode
    ? quoteResponse.data.quote
    : undefined;

  useEffect(() => {
    setTab("overview");
  }, [normalizedCode]);

  useEffect(() => {
    if (quote?.name) onNameResolved?.({ code: normalizedCode, name: quote.name });
    // 仅在拿到名称后记录一次，避免父组件回调身份变化触发重复写入
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [normalizedCode, quote?.name]);

  if (!normalizedCode) {
    return (
      <Card className="px-5 py-10 text-center text-sm text-[var(--color-ink-faint)]">
        请输入 6 位股票代码
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      <PriceHeader code={normalizedCode} quote={quote} isFund={isFund} />
      <AiSummary code={normalizedCode} isFund={isFund} />
      <div className="space-y-4">
        <Tabs tabs={tabs} active={tab} onChange={setTab} />
        <div key={`${normalizedCode}-${tab}`}>
          {tab === "overview" && (
            <OverviewTab code={normalizedCode} quote={quote} isFund={isFund} />
          )}
          {tab === "fundinfo" && <EtfInfoTab code={normalizedCode} quote={quote} />}
          {tab === "fundflow" && <FundFlowTab code={normalizedCode} />}
          {tab === "sectors" && <SectorsTab code={normalizedCode} />}
          {tab === "financials" && <FinancialsTab code={normalizedCode} />}
          {tab === "valuation" && <ValuationTab code={normalizedCode} />}
          {tab === "reports" && <ReportsTab code={normalizedCode} />}
          {tab === "capital" && <CapitalTab code={normalizedCode} />}
          {tab === "news" && <NewsTab code={normalizedCode} />}
          {tab === "announcements" && <AnnouncementsTab code={normalizedCode} />}
        </div>
      </div>
    </div>
  );
}

function PriceHeader({
  code,
  quote,
  isFund,
}: {
  code: string;
  quote?: Partial<Quote>;
  isFund: boolean;
}) {
  const badge = instrumentBadge(code, quote?.instrument_type);
  const { isAdmin } = useAdminStatus();
  return (
    <Card className="flex flex-wrap items-end justify-between gap-3 px-4 py-4 sm:gap-4 sm:px-6 sm:py-5">
      <div className="flex min-w-0 max-w-full flex-wrap items-end gap-x-4 gap-y-2">
        <div>
          <div className="flex flex-wrap items-center gap-x-2.5 gap-y-2">
            <h2 className="max-w-full break-words text-2xl font-semibold text-[var(--color-ink)]">
              {quote?.name || "—"}
            </h2>
            <span className="tnum rounded-md bg-[var(--color-surface2)] px-2 py-0.5 text-sm text-[var(--color-ink-soft)]">
              {code}
            </span>
            {badge && (
              <span className="rounded-md border border-[var(--color-accent)]/35 bg-[var(--color-accent-soft)] px-1.5 py-0.5 text-xs font-medium text-[var(--color-accent-strong)]">
                {badge}
              </span>
            )}
            {quote?.name && <AddToGroupButton code={code} name={quote.name} />}
            {isAdmin && (
              <Link
                to={`/alerts?code=${code}`}
                title="设盯盘：添加价位预警与涨跌幅提醒"
                className="inline-flex h-8 items-center gap-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2 text-xs text-[var(--color-ink-soft)] transition-colors hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
              >
                <BellRinging size={14} weight="bold" />
                盯盘
              </Link>
            )}
          </div>
        </div>
        <div className={`flex items-end gap-3 ${dirColor(quote?.change_pct)}`}>
          <span className="tnum text-4xl font-semibold leading-none">
            {quote ? fmtNum(quote.price) : "—"}
          </span>
          {quote && (
            <span className="tnum pb-1 text-base">
              {fmtSignedNum(quote.change_amt)} ({fmtPct(quote.change_pct)})
            </span>
          )}
        </div>
      </div>
      {quote && (
        <div className="flex flex-wrap gap-x-6 gap-y-3 text-sm">
          <HeadStat label="最高" value={fmtNum(quote.high)} cls="text-[var(--color-up)]" />
          <HeadStat label="最低" value={fmtNum(quote.low)} cls="text-[var(--color-down)]" />
          <HeadStat label="换手" value={`${fmtNum(quote.turnover_pct)}%`} />
          {isFund && (
            <HeadStat
              label="溢折价"
              value={fmtPct(quote.iopv ? quote.premium_pct : undefined)}
              cls={dirColor(quote.iopv ? quote.premium_pct : undefined)}
            />
          )}
          <HeadStat
            label={isFund ? "规模" : "市值"}
            value={`${fmtNum(quote.mcap_yi)}亿`}
          />
        </div>
      )}
    </Card>
  );
}

function HeadStat({ label, value, cls = "" }: { label: string; value: string; cls?: string }) {
  return (
    <div className="text-right">
      <div className="text-xs text-[var(--color-ink-faint)]">{label}</div>
      <div className={`tnum mt-0.5 ${cls || "text-[var(--color-ink)]"}`}>{value}</div>
    </div>
  );
}
