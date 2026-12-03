import {
  createContext,
  useCallback,
  useContext,
  useLayoutEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { useLocation } from "react-router-dom";
import StockDrawer from "./StockDrawer";

interface StockDrawerApi {
  /** 打开个股详情；抽屉已打开时直接切换到这只股票 */
  open: (code: string, name?: string) => void;
  close: () => void;
}

const StockDrawerCtx = createContext<StockDrawerApi>({
  open: () => {},
  close: () => {},
});

/** 应用级个股抽屉：全站同一时刻只有一份，页面通过 useStockDrawer().open 在当前页展开详情。 */
export function StockDrawerProvider({ children }: { children: ReactNode }) {
  const [stock, setStock] = useState<{ code: string; name?: string } | null>(null);
  const { key: locationKey } = useLocation();

  const open = useCallback((code: string, name?: string) => setStock({ code, name }), []);
  const close = useCallback(() => setStock(null), []);

  // 任何导航都关闭抽屉，包括同一路径下只改查询参数的跳转（location.key 每次导航都会变），
  // 否则新内容会被旧抽屉盖住。路由跳转是 React 的过渡更新，普通 effect 要等浏览器绘制后才执行，
  // 新页面会先带着旧抽屉显示一两帧；放在 layout effect 里可以赶在绘制前关掉。
  useLayoutEffect(() => {
    close();
  }, [locationKey, close]);

  const api = useMemo(() => ({ open, close }), [open, close]);

  return (
    <StockDrawerCtx.Provider value={api}>
      {children}
      <StockDrawer code={stock?.code ?? null} name={stock?.name} onClose={close} />
    </StockDrawerCtx.Provider>
  );
}

// Provider 与 hook 放在同一个文件，这里豁免 fast refresh 的“只能导出组件”告警
// eslint-disable-next-line react-refresh/only-export-components
export function useStockDrawer() {
  return useContext(StockDrawerCtx);
}
