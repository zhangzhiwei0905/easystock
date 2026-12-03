// 数字 / 涨跌格式化与配色（A股涨红跌绿）

export function fmtNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return v.toLocaleString("zh-CN", {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  });
}

export function fmtPct(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  const s = v.toFixed(digits);
  return `${v > 0 ? "+" : ""}${s}%`;
}

export function fmtSignedNum(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "-";
  return `${v > 0 ? "+" : ""}${fmtNum(v, digits)}`;
}

// 元 → 亿/万 自适应
export function fmtMoney(yuan: number | null | undefined): string {
  if (yuan === null || yuan === undefined || Number.isNaN(yuan)) return "-";
  const abs = Math.abs(yuan);
  if (abs >= 1e8) return `${(yuan / 1e8).toFixed(2)}亿`;
  if (abs >= 1e4) return `${(yuan / 1e4).toFixed(1)}万`;
  return yuan.toFixed(0);
}

// 万元输入
export function fmtWan(wan: number | null | undefined): string {
  if (wan === null || wan === undefined || Number.isNaN(wan)) return "-";
  if (Math.abs(wan) >= 1e4) return `${(wan / 1e4).toFixed(2)}亿`;
  return `${wan.toFixed(0)}万`;
}

// 涨跌方向 → 颜色 token
export function dirColor(v: number | null | undefined): string {
  if (v === null || v === undefined || v === 0 || Number.isNaN(v))
    return "text-[var(--color-flat)]";
  return v > 0 ? "text-[var(--color-up)]" : "text-[var(--color-down)]";
}

export function dirBg(v: number | null | undefined): string {
  if (v === null || v === undefined || v === 0 || Number.isNaN(v))
    return "bg-[var(--color-flat)]/10";
  return v > 0 ? "bg-[var(--color-up)]/12" : "bg-[var(--color-down)]/12";
}
