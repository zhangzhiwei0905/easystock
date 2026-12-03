import { useState, useEffect, useRef, useCallback } from "react";
import { createPortal } from "react-dom";
import { FolderPlus, Check, X } from "@phosphor-icons/react";
import { api, ApiError } from "../api/client";

interface GroupInfo {
  id: number;
  name: string;
  is_reserved: number;
  stock_count: number;
}

export default function AddToGroupButton({ code, name }: { code: string; name: string }) {
  const [open, setOpen] = useState(false);
  const [groupsList, setGroupsList] = useState<GroupInfo[]>([]);
  const [memberOf, setMemberOf] = useState<Set<number>>(new Set());
  const [newName, setNewName] = useState("");
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(false);
  const [toggling, setToggling] = useState<Set<number>>(new Set());
  const inputRef = useRef<HTMLInputElement>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [gRes, mRes] = await Promise.all([
        api.get<{ groups: GroupInfo[] }>("/api/groups"),
        api.get<{ group_ids: number[] }>(`/api/groups/membership/${code}`),
      ]);
      setGroupsList(gRes.groups);
      setMemberOf(new Set(mRes.group_ids));
      setErr("");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [code]);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  useEffect(() => {
    if (!open) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const { overflow } = document.body.style;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = overflow;
    };
  }, [open]);

  async function toggle(gid: number, checked: boolean) {
    if (toggling.has(gid)) return;
    setToggling((s) => new Set(s).add(gid));
    try {
      if (checked) {
        await api.post(`/api/groups/${gid}/stocks`, { code });
        setMemberOf((s) => new Set(s).add(gid));
      } else {
        await api.del(`/api/groups/${gid}/stocks/${code}`);
        setMemberOf((s) => {
          const next = new Set(s);
          next.delete(gid);
          return next;
        });
      }
      setErr("");
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "操作失败");
    } finally {
      setToggling((s) => {
        const next = new Set(s);
        next.delete(gid);
        return next;
      });
    }
  }

  async function createAndAdd() {
    const trimmed = newName.trim();
    if (!trimmed) return;
    try {
      const r = await api.post<{ ok: boolean; id: number }>("/api/groups", { name: trimmed });
      await api.post(`/api/groups/${r.id}/stocks`, { code });
      setNewName("");
      setErr("");
      await load();
      inputRef.current?.focus();
    } catch (e) {
      setErr(e instanceof ApiError ? e.message : "操作失败");
    }
  }

  const panel = open ? (
    <div
      className="fixed inset-0 z-[9999] flex items-end justify-center bg-black/45 p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))] sm:items-center sm:p-4"
      role="dialog"
      aria-modal="true"
      aria-label={`加入分组：${name}`}
      onMouseDown={() => setOpen(false)}
    >
      <div
        className="flex max-h-[calc(100dvh-1.5rem)] w-full max-w-sm flex-col overflow-hidden rounded-lg border border-[var(--color-line)] bg-[var(--color-surface2)] shadow-2xl shadow-black/50 sm:max-h-[calc(100dvh-2rem)]"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-[var(--color-line-soft)] px-3 py-2.5">
          <div className="min-w-0">
            <div className="text-sm font-semibold text-[var(--color-ink)]">加入分组</div>
            <div className="truncate text-xs text-[var(--color-ink-faint)]">
              {name} · {code}
            </div>
          </div>
          <button
            onClick={() => setOpen(false)}
            className="grid h-8 w-8 shrink-0 place-items-center rounded-lg text-[var(--color-ink-soft)] hover:bg-[var(--color-surface3)] hover:text-[var(--color-ink)]"
            aria-label="关闭加入分组弹窗"
            title="关闭"
          >
            <X size={15} weight="bold" />
          </button>
        </div>

        <div className="min-h-0 flex-1 space-y-0.5 overflow-y-auto p-2">
          {loading ? (
            <div className="px-3 py-6 text-center text-sm text-[var(--color-ink-faint)]">加载分组...</div>
          ) : groupsList.length === 0 ? (
            <div className="px-3 py-6 text-center text-sm text-[var(--color-ink-faint)]">暂无分组</div>
          ) : (
            groupsList.map((g) => {
              const checked = memberOf.has(g.id);
              const isToggling = toggling.has(g.id);
              return (
                <button
                  key={g.id}
                  onClick={() => toggle(g.id, !checked)}
                  disabled={isToggling}
                  aria-pressed={checked}
                  className="flex w-full items-center justify-between gap-2 rounded-lg px-3 py-2.5 text-left text-sm text-[var(--color-ink)] hover:bg-[var(--color-surface3)] disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <span className="truncate">{g.name}</span>
                  {checked && (
                    <Check size={15} className="shrink-0 text-[var(--color-accent-strong)]" weight="bold" />
                  )}
                </button>
              );
            })
          )}
        </div>

        {err && (
          <div className="mx-3 mb-2 shrink-0 rounded-lg border border-[var(--color-up)]/30 bg-[var(--color-up-soft)] px-2 py-1.5 text-xs text-[var(--color-up)]">
            {err}
          </div>
        )}

        <div className="flex shrink-0 gap-1.5 border-t border-[var(--color-line-soft)] p-3">
          <input
            ref={inputRef}
            value={newName}
            onChange={(e) => setNewName(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && createAndAdd()}
            placeholder="新建分组"
            className="min-w-0 flex-1 rounded-lg border border-[var(--color-line)] bg-[var(--color-surface)] px-2.5 py-1.5 text-xs text-[var(--color-ink)] outline-none focus:border-[var(--color-accent)]"
          />
          <button
            onClick={createAndAdd}
            className="shrink-0 rounded-lg bg-[var(--color-accent)] px-3 text-xs font-medium text-white"
          >
            新建
          </button>
        </div>
      </div>
    </div>
  ) : null;

  return (
    <div className="relative inline-block">
      <button
        onClick={() => setOpen(true)}
        title={`加入分组：${name}`}
        className={`flex h-8 w-8 items-center justify-center rounded-lg border transition-colors ${
          memberOf.size > 0
            ? "border-[var(--color-accent)]/40 bg-[var(--color-accent-soft)] text-[var(--color-accent-strong)]"
            : "border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] hover:border-[var(--color-accent)]/50 hover:text-[var(--color-ink)]"
        }`}
      >
        <FolderPlus size={15} weight="bold" />
      </button>
      {panel && createPortal(panel, document.body)}
    </div>
  );
}
