import { useFetch } from "../../lib/useFetch";
import { Card, CardHead, Loading, ErrorBox, Stat } from "../../components/ui";
import FundFlowChart from "../../components/charts/FundFlowChart";
import { fmtMoney, dirColor } from "../../lib/format";

interface DayFlow {
  date: string;
  main_net: number;
  super_net: number;
  large_net: number;
  mid_net: number;
  small_net: number;
}
interface FundFlowData {
  minute: { time: string; main_net: number }[];
  daily: DayFlow[];
  main_net_20d: number;
}

export default function FundFlowTab({ code }: { code: string }) {
  const { data, loading, error } = useFetch<FundFlowData>(
    `/api/stock/${code}/fundflow`
  );
  if (loading) return <Loading />;
  if (error) return <ErrorBox message={error} />;
  if (!data) return null;

  const today = data.daily?.[data.daily.length - 1];
  const minuteMain = data.minute?.length
    ? data.minute.reduce((a, b) => a + b.main_net, 0)
    : null;

  return (
    <div className="space-y-4">
      <Card>
        <CardHead title="主力资金流向" desc="近60日主力净流入(柱) + 累计(线)" />
        <div className="px-2 pb-3">
          <FundFlowChart data={data.daily} />
        </div>
      </Card>

      <Card>
        <CardHead title="资金分项" />
        <div className="grid grid-cols-2 divide-x divide-y divide-[var(--color-line-soft)] border-t border-[var(--color-line-soft)] sm:grid-cols-4">
          <Stat
            label="近20日主力净流入"
            value={fmtMoney(data.main_net_20d)}
            valueClass={dirColor(data.main_net_20d)}
          />
          <Stat
            label="今日盘中主力"
            value={minuteMain === null ? "-" : fmtMoney(minuteMain)}
            valueClass={dirColor(minuteMain)}
          />
          <Stat
            label="今日超大单"
            value={today ? fmtMoney(today.super_net) : "-"}
            valueClass={dirColor(today?.super_net)}
          />
          <Stat
            label="今日大单"
            value={today ? fmtMoney(today.large_net) : "-"}
            valueClass={dirColor(today?.large_net)}
          />
        </div>
      </Card>
    </div>
  );
}
