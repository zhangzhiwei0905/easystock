/** 沪深场内基金（ETF/LOF）代码：沪市 5xxxxx，深市 15/16/18xxxx。 */
export function isFundCode(code?: string): boolean {
  const normalized = (code || "").replace(/\D/g, "").slice(0, 6);
  return /^5\d{5}$/.test(normalized) || /^1(?:5|6|8)\d{4}$/.test(normalized);
}

/** 股票/ETF 的统一展示名：基金用 ETF/LOF，个股不额外加标签。 */
export function instrumentBadge(
  code?: string,
  instrumentType?: string,
): string | null {
  const type = (instrumentType || "").toUpperCase();
  if (type.includes("ETF")) return "ETF";
  if (type === "LOF") return "LOF";
  if (isFundCode(code)) return "场内基金";
  return null;
}
