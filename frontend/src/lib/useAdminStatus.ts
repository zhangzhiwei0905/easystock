import { useEffect, useState } from "react";
import {
  ADMIN_AUTH_CHANGE_EVENT,
  adminApi,
  clearAdminToken,
  getAdminToken,
  getEffectiveAdminToken,
} from "../api/admin";
import { AUTH_CHANGE_EVENT } from "../api/client";

interface AdminStatus {
  isAdmin: boolean;
  checking: boolean;
}

const verifiedByToken = new Map<string, boolean>();
const inflightByToken = new Map<string, Promise<boolean>>();

function verifyTokenOnce(token: string): Promise<boolean> {
  if (verifiedByToken.has(token)) {
    return Promise.resolve(Boolean(verifiedByToken.get(token)));
  }
  const existing = inflightByToken.get(token);
  if (existing) {
    return existing;
  }
  const req = adminApi
    .me()
    .then(() => {
      verifiedByToken.set(token, true);
      return true;
    })
    .catch(() => {
      verifiedByToken.set(token, false);
      if (getAdminToken()) clearAdminToken();
      return false;
    })
    .finally(() => {
      inflightByToken.delete(token);
    });
  inflightByToken.set(token, req);
  return req;
}

/** 管理员会话探测：未持有后台或已授权前台 token 时零请求同步返回 false。 */
export function useAdminStatus(): AdminStatus {
  const [token, setTokenState] = useState<string | null>(() => getEffectiveAdminToken());
  const [status, setStatus] = useState<AdminStatus>(() => {
    const t = getEffectiveAdminToken();
    if (!t) return { isAdmin: false, checking: false };
    if (verifiedByToken.has(t)) {
      return { isAdmin: Boolean(verifiedByToken.get(t)), checking: false };
    }
    return { isAdmin: false, checking: true };
  });

  useEffect(() => {
    const sync = () => {
      setTokenState(getEffectiveAdminToken());
    };
    window.addEventListener(ADMIN_AUTH_CHANGE_EVENT, sync);
    window.addEventListener(AUTH_CHANGE_EVENT, sync);
    window.addEventListener("storage", sync);
    return () => {
      window.removeEventListener(ADMIN_AUTH_CHANGE_EVENT, sync);
      window.removeEventListener(AUTH_CHANGE_EVENT, sync);
      window.removeEventListener("storage", sync);
    };
  }, []);

  useEffect(() => {
    if (!token) {
      setStatus({ isAdmin: false, checking: false });
      return;
    }
    if (verifiedByToken.has(token)) {
      setStatus({ isAdmin: Boolean(verifiedByToken.get(token)), checking: false });
      return;
    }
    let cancelled = false;
    setStatus({ isAdmin: false, checking: true });
    void verifyTokenOnce(token).then((ok) => {
      if (!cancelled) {
        setStatus({ isAdmin: ok, checking: false });
      }
    });
    return () => {
      cancelled = true;
    };
  }, [token]);

  return status;
}
