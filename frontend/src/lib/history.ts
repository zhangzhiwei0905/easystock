// 本地搜索历史（localStorage）。股票按代码去重，板块按名称去重，最近在前，上限 12。

const STOCK_KEY = "astock_hist_stock";
const SECTOR_KEY = "astock_hist_sector";
const CAP = 12;

export interface StockHist {
  code: string;
  name: string;
}

function read<T>(key: string): T[] {
  try {
    const v = JSON.parse(localStorage.getItem(key) || "[]");
    return Array.isArray(v) ? v : [];
  } catch {
    return [];
  }
}

function write<T>(key: string, arr: T[]) {
  localStorage.setItem(key, JSON.stringify(arr.slice(0, CAP)));
}

export function getStockHistory(): StockHist[] {
  return read<StockHist>(STOCK_KEY);
}

export function addStockHistory(item: StockHist) {
  if (!item.code) return;
  const list = getStockHistory().filter((x) => x.code !== item.code);
  list.unshift({ code: item.code, name: item.name || item.code });
  write(STOCK_KEY, list);
}

export function getSectorHistory(): string[] {
  return read<string>(SECTOR_KEY);
}

export function addSectorHistory(name: string) {
  const n = (name || "").trim();
  if (!n) return;
  const list = getSectorHistory().filter((x) => x !== n);
  list.unshift(n);
  write(SECTOR_KEY, list);
}

export function clearStockHistory() {
  localStorage.removeItem(STOCK_KEY);
}

export function clearSectorHistory() {
  localStorage.removeItem(SECTOR_KEY);
}
