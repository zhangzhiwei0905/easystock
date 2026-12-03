import { Link } from "react-router-dom";
import { ArrowLeft } from "@phosphor-icons/react";
import { BrandMark } from "../App";

/** 404：未知路径兜底，替代原本的空白页 */
export default function NotFound() {
  return (
    <div className="grid min-h-[60dvh] place-items-center py-16">
      <div className="flex flex-col items-center text-center">
        <BrandMark size={56} />
        <p className="tnum mt-8 text-[13px] font-medium text-[var(--color-ink-faint)]">404</p>
        <h1 className="mt-3 text-2xl font-semibold text-[var(--color-ink)]">
          这一页还没有写
        </h1>
        <p className="mt-3 max-w-[38ch] text-sm leading-6 text-[var(--color-ink-faint)]">
          访问的路径不存在，可能已被移动或从未创建。
        </p>
        <Link
          to="/stock"
          className="mt-8 inline-flex min-h-11 items-center gap-2 rounded-lg bg-[var(--color-accent)] px-4 py-2.5 text-sm font-medium text-white transition-colors hover:bg-[color-mix(in_srgb,var(--color-accent)_88%,black)]"
        >
          <ArrowLeft size={15} weight="bold" />
          回到综合分析
        </Link>
      </div>
    </div>
  );
}
