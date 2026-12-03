// 判断当前是否 A股交易时段（北京时间，按本地时间近似；用于持仓页轮询）

export function isTradingHours(now = new Date()): boolean {
  const day = now.getDay();
  if (day === 0 || day === 6) return false; // 周末
  const mins = now.getHours() * 60 + now.getMinutes();
  const morning = mins >= 9 * 60 + 25 && mins <= 11 * 60 + 30;
  const afternoon = mins >= 13 * 60 && mins <= 15 * 60;
  return morning || afternoon;
}
