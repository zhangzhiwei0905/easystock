import type { AnchorHTMLAttributes, MouseEventHandler } from "react";
import { Link, useLocation } from "react-router-dom";
import { useStockDrawer } from "./StockDrawerProvider";

type StockLinkProps = Omit<AnchorHTMLAttributes<HTMLAnchorElement>, "href"> & {
  code: string;
  /** 股票名称，有则显示在抽屉标题 */
  name?: string;
};

/** 个股入口：保留 /stock/:code 的真实链接（新标签打开、右键菜单照常），普通点击在当前页打开抽屉。
 *  必须渲染在 StockDrawerProvider 之内（当前只包住了路由页面，右下角的 AI 助手在其外）。 */
export default function StockLink({ code, name, onClick, ...rest }: StockLinkProps) {
  const { open } = useStockDrawer();
  const { pathname } = useLocation();

  const handleClick: MouseEventHandler<HTMLAnchorElement> = (event) => {
    onClick?.(event);
    if (event.defaultPrevented || event.button !== 0) return;
    if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    if (event.currentTarget.target && event.currentTarget.target !== "_self") return;
    // 综合分析页本身就是个股详情，页内点击仍走路由跳转
    if (pathname.startsWith("/stock")) return;
    event.preventDefault();
    open(code, name);
  };

  return <Link to={`/stock/${code}`} onClick={handleClick} {...rest} />;
}
