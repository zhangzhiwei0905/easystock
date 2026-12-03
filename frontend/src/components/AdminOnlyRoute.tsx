import type { ReactNode } from "react";
import NotFound from "../pages/NotFound";
import { Loading } from "./ui";
import { useAdminStatus } from "../lib/useAdminStatus";

/** 管理员专属页面门禁：普通用户与未登录访客统一回落 404，不暴露后台页面存在。 */
export default function AdminOnlyRoute({ children }: { children: ReactNode }) {
  const { isAdmin, checking } = useAdminStatus();
  if (checking) return <Loading label="校验访问权限" />;
  if (!isAdmin) return <NotFound />;
  return <>{children}</>;
}
