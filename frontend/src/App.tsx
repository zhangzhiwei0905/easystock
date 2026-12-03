import { useEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { AnimatePresence, motion } from "motion/react";
import {
  Books,
  Wallet,
  FolderSimple,
  Sun,
  Moon,
  List,
  X,
  Newspaper,
  BellRinging,
  SquaresFour,
  Lightning,
  MagnifyingGlass,
  ShieldCheck,
  ChartLineUp,
} from "@phosphor-icons/react";
import { useTheme } from "./lib/theme";
import { useAdminStatus } from "./lib/useAdminStatus";
import { useActivityHeartbeat } from "./lib/useActivityHeartbeat";
import StockSearch from "./components/StockSearch";
import { StockDrawerProvider, useStockDrawer } from "./components/StockDrawerProvider";
import { ChatDanmakuProvider, useChatDanmaku, type DanmakuMode } from "./components/ChatDanmakuProvider";
import DanmakuLayer from "./components/DanmakuLayer";
import ChatRoomPanel from "./components/ChatRoomPanel";
import AccountSettingsModal from "./components/AccountSettingsModal";
import GlobalMarketTicker from "./components/GlobalMarketTicker";

const PUBLIC_NAV_GROUPS = [
  {
    label: "我的",
    items: [
      { to: "/portfolio", label: "我的持仓", icon: Wallet },
      { to: "/groups", label: "自选分组", icon: FolderSimple },
    ],
  },
  {
    label: "行情资讯",
    items: [
      { to: "/news", label: "实时快讯", icon: Lightning },
      { to: "/leaders", label: "板块龙头", icon: SquaresFour },
      { to: "/reports", label: "收盘日报", icon: Newspaper },
    ],
  },
];

const ADMIN_NAV_GROUP = {
  label: "管理员专属",
  items: [
    { to: "/alerts", label: "盯盘", icon: BellRinging },
    { to: "/knowledge", label: "行业知识库", icon: Books },
    { to: "/admin", label: "管理后台", icon: ShieldCheck },
  ],
};

const EXTRA_TITLES = [
  { prefix: "/stock", label: "综合分析", icon: ChartLineUp },
  { prefix: "/funds", label: "基金详情", icon: Wallet },
];

/** 品牌标记：深黑方圆角底框与复利曲线，末端圆点使用强调蓝 */
export function BrandMark({ size = 36 }: { size?: number }) {
  return (
    <svg
      viewBox="0 0 64 64"
      width={size}
      height={size}
      aria-hidden="true"
      className="shrink-0 rounded-[22%]"
    >
      <rect width="64" height="64" rx="14" fill="#141314" />
      <rect
        x="1"
        y="1"
        width="62"
        height="62"
        rx="13"
        fill="none"
        stroke="#343336"
        strokeWidth="1.5"
      />
      <path
        d="M14 45 C 22 42, 30 36, 37 28 C 42 22.5, 46 19, 51 15"
        fill="none"
        stroke="#fcfcfd"
        strokeWidth="4.4"
        strokeLinecap="round"
      />
      <circle cx="14" cy="45" r="2.6" fill="#fcfcfd" opacity=".6" />
      <circle cx="31" cy="34" r="3.1" fill="#fcfcfd" opacity=".85" />
      <circle cx="51" cy="15" r="4.6" fill="#2e5bff" />
    </svg>
  );
}

function Brand() {
  return (
    <div className="flex items-center gap-3">
      <BrandMark />
      <div>
        <span className="block text-[15px] font-semibold text-[var(--color-ink)]">EasyStock</span>
        <span className="mt-0.5 block text-[10px] tracking-[0.06em] text-[var(--color-ink-faint)]">
          EASYSTOCK
        </span>
      </div>
    </div>
  );
}

function Navigation({
  isAdmin,
  onNavigate,
}: {
  isAdmin: boolean;
  onNavigate?: () => void;
}) {
  const groups = useMemo(
    () => (isAdmin ? [...PUBLIC_NAV_GROUPS, ADMIN_NAV_GROUP] : PUBLIC_NAV_GROUPS),
    [isAdmin]
  );

  return (
    <nav aria-label="主导航" className="space-y-6">
      {groups.map((group) => (
        <div key={group.label}>
          <p className="px-3 text-xs font-medium text-[var(--color-ink-faint)]">{group.label}</p>
          <div className="mt-2 space-y-1">
            {group.items.map(({ to, label, icon: Icon }) => (
              <NavLink
                key={to}
                to={to}
                onClick={onNavigate}
                className={({ isActive }) =>
                  `flex min-h-11 items-center gap-3 rounded-lg border px-3 text-sm transition-colors duration-150 ${
                    isActive
                      ? "border-[var(--color-line)] bg-[var(--color-surface)] font-semibold text-[var(--color-ink)]"
                      : "border-transparent font-medium text-[var(--color-ink-soft)] hover:bg-[var(--color-surface3)]/70 hover:text-[var(--color-ink)]"
                  }`
                }
              >
                {({ isActive }) => (
                  <>
                    <Icon
                      size={19}
                      aria-hidden="true"
                      className={isActive ? "text-[var(--color-ink)]" : undefined}
                    />
                    <span>{label}</span>
                  </>
                )}
              </NavLink>
            ))}
          </div>
        </div>
      ))}
    </nav>
  );
}

export default function App() {
  return (
    <StockDrawerProvider>
      <ChatDanmakuProvider>
        <AppShell />
      </ChatDanmakuProvider>
    </StockDrawerProvider>
  );
}

function AppShell() {
  const { theme, toggle } = useTheme();
  const { isAdmin } = useAdminStatus();
  const { pathname } = useLocation();
  const { open: openStockDrawer } = useStockDrawer();
  const { enabled: chatEnabled, profile, dmMode, setDmMode, docked } = useChatDanmaku();
  useActivityHeartbeat(pathname);

  const [menuOpen, setMenuOpen] = useState(false);
  const [searchOpen, setSearchOpen] = useState(false);
  const [accountOpen, setAccountOpen] = useState(false);
  const menuButtonRef = useRef<HTMLButtonElement>(null);
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const drawerRef = useRef<HTMLDivElement>(null);
  const headerSearchRef = useRef<HTMLInputElement | null>(null);
  const mainRef = useRef<HTMLElement>(null);
  const previousPathnameRef = useRef(pathname);
  const isMac =
    typeof navigator !== "undefined" && /Mac|iPhone|iPad/i.test(navigator.platform);

  useEffect(() => {
    function onGlobalKey(event: KeyboardEvent) {
      const target = event.target as HTMLElement | null;
      const isEditing =
        target?.tagName === "INPUT" ||
        target?.tagName === "TEXTAREA" ||
        target?.tagName === "SELECT" ||
        target?.isContentEditable;
      const isCmdK = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
      const isSlash = event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey && !isEditing;
      if (!isCmdK && !isSlash) return;

      event.preventDefault();
      if (window.matchMedia("(min-width: 768px)").matches) {
        headerSearchRef.current?.focus();
        headerSearchRef.current?.select();
      } else {
        setSearchOpen(true);
      }
    }
    document.addEventListener("keydown", onGlobalKey);
    return () => document.removeEventListener("keydown", onGlobalKey);
  }, []);

  const navItems = useMemo(
    () =>
      (isAdmin ? [...PUBLIC_NAV_GROUPS, ADMIN_NAV_GROUP] : PUBLIC_NAV_GROUPS).flatMap(
        (g) => g.items
      ),
    [isAdmin]
  );

  const currentPage =
    navItems.find((item) => pathname.startsWith(item.to))?.label ||
    EXTRA_TITLES.find((item) => pathname.startsWith(item.prefix))?.label ||
    "EasyStock";

  useEffect(() => {
    if (previousPathnameRef.current === pathname) return;
    previousPathnameRef.current = pathname;
    setSearchOpen(false);
    mainRef.current?.focus({ preventScroll: true });
  }, [pathname]);

  useEffect(() => {
    if (!searchOpen) return;
    function onKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape") setSearchOpen(false);
    }
    document.addEventListener("keydown", onKeyDown);
    return () => document.removeEventListener("keydown", onKeyDown);
  }, [searchOpen]);

  useEffect(() => {
    if (!menuOpen) return;

    const previousOverflow = document.body.style.overflow;
    const menuButton = menuButtonRef.current;
    const desktopQuery = window.matchMedia("(min-width: 1024px)");
    document.body.style.overflow = "hidden";
    closeButtonRef.current?.focus();

    function onDesktopChange(event: MediaQueryListEvent) {
      if (event.matches) setMenuOpen(false);
    }

    function onResize() {
      if (desktopQuery.matches) setMenuOpen(false);
    }

    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setMenuOpen(false);
        return;
      }
      if (event.key !== "Tab") return;

      const focusable = drawerRef.current?.querySelectorAll<HTMLElement>(
        'a[href], button:not([disabled]), input:not([disabled]), [tabindex]:not([tabindex="-1"])'
      );
      if (!focusable?.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", onKeyDown);
    desktopQuery.addEventListener("change", onDesktopChange);
    window.addEventListener("resize", onResize);
    return () => {
      document.body.style.overflow = previousOverflow;
      document.removeEventListener("keydown", onKeyDown);
      desktopQuery.removeEventListener("change", onDesktopChange);
      window.removeEventListener("resize", onResize);
      if (menuButton?.offsetParent !== null) menuButton?.focus({ preventScroll: true });
    };
  }, [menuOpen]);

  const themeLabel = theme === "dark" ? "切换到浅色模式" : "切换到深色模式";
  const themeIcon = theme === "dark" ? <Sun size={19} /> : <Moon size={19} />;

  return (
    <div className="min-h-dvh bg-[var(--color-bg)]">
      <a
        href="#main-content"
        className="fixed left-4 top-3 z-[60] -translate-y-20 rounded-lg bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white transition-transform focus:translate-y-0"
      >
        跳到主要内容
      </a>

      <GlobalMarketTicker />

      <div className="min-h-[calc(100dvh-2.5rem)] lg:grid lg:grid-cols-[232px_minmax(0,1fr)]">
        <aside className="hidden lg:sticky lg:top-10 lg:flex lg:h-[calc(100dvh-2.5rem)] lg:flex-col lg:border-r lg:border-[var(--color-line)] lg:bg-[var(--color-surface2)]">
          <div className="flex h-16 items-center border-b border-[var(--color-line-soft)] px-5">
            <Brand />
          </div>
          <div className="flex-1 overflow-y-auto px-3 py-5">
            <Navigation isAdmin={isAdmin} />
          </div>
          <div className="border-t border-[var(--color-line-soft)] px-5 py-4 text-xs leading-5 text-[var(--color-ink-faint)]">
            <span>个人投资记录看板</span>
          </div>
        </aside>

        <div
          className="min-w-0"
          style={
            {
              "--sticky-top-offset": chatEnabled && dmMode === "ribbon" ? "10.25rem" : "7.5rem",
            } as CSSProperties
          }
        >
          <header className="sticky top-10 z-40 border-b border-[var(--color-line)] bg-[var(--color-bg)]/95 backdrop-blur-sm">
          <div className="flex h-16 items-center justify-between gap-3 px-4 sm:px-6 md:grid md:grid-cols-[auto_minmax(180px,340px)_1fr] lg:grid-cols-[minmax(90px,1fr)_minmax(240px,380px)_minmax(240px,1fr)] lg:px-8">
            <div className="flex min-w-0 items-center">
              <div className="lg:hidden">
                <Brand />
              </div>
              <p className="hidden shrink-0 text-sm font-medium text-[var(--color-ink)] lg:block">
                {currentPage}
              </p>
            </div>
            <div className="hidden min-w-0 md:block">
              <StockSearch
                variant="header"
                showRecent
                shortcutHint={isMac ? "⌘K" : "Ctrl K"}
                showButton={false}
                clearOnPick
                inputRef={headerSearchRef}
                placeholder="速查股票 / ETF（代码、简称或拼音）"
                onPick={(code, hit) => openStockDrawer(code, hit?.name)}
              />
            </div>
            <div className="flex items-center justify-end gap-2">
              {chatEnabled && (
                <div
                  className="hidden items-center gap-0.5 rounded-full border border-[var(--color-line-soft)] bg-[var(--color-surface2)] p-1 sm:inline-flex"
                  role="group"
                  aria-label="弹幕展示模式"
                >
                  {(
                    [
                      { key: "ribbon", label: "顶条" },
                      { key: "float", label: "飘屏" },
                      { key: "off", label: "关" },
                    ] as { key: DanmakuMode; label: string }[]
                  ).map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setDmMode(item.key)}
                      className={`rounded-full px-2.5 py-1 text-xs font-medium whitespace-nowrap transition-colors ${
                        dmMode === item.key
                          ? "bg-[var(--color-ink)] font-semibold text-[var(--color-bg)]"
                          : "text-[var(--color-ink-soft)] hover:text-[var(--color-ink)]"
                      }`}
                    >
                      {item.label}
                    </button>
                  ))}
                </div>
              )}
              <button
                type="button"
                onClick={() => setSearchOpen(true)}
                aria-label="速查股票或 ETF"
                title="速查股票或 ETF"
                className="grid h-10 w-10 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors duration-150 hover:border-[var(--color-ink)]/40 hover:text-[var(--color-ink)] active:scale-[0.98] md:hidden"
              >
                <MagnifyingGlass size={19} />
              </button>
              <button
                type="button"
                onClick={toggle}
                title={themeLabel}
                aria-label={themeLabel}
                className="grid h-10 w-10 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors duration-150 hover:border-[var(--color-ink)]/40 hover:text-[var(--color-ink)] active:scale-[0.98]"
              >
                {themeIcon}
              </button>
              {chatEnabled ? (
                <button
                  type="button"
                  onClick={() => setAccountOpen(true)}
                  title="账号与绑定设置"
                  className="inline-flex h-10 items-center gap-1.5 rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] pr-3 pl-1.5 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]/50"
                >
                  <span className="grid h-7 w-7 place-items-center rounded-full bg-[var(--color-ink)] text-[11px] font-semibold text-[var(--color-bg)]">
                    {(profile?.display_name || profile?.username || "友").slice(0, 1).toUpperCase()}
                  </span>
                  <span className="hidden max-w-20 truncate sm:inline">
                    {profile?.display_name || profile?.username || "账号"}
                  </span>
                </button>
              ) : (
                <NavLink
                  to="/portfolio"
                  className="inline-flex h-10 items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] px-3.5 text-xs font-medium text-[var(--color-ink)] transition-colors hover:border-[var(--color-ink)]"
                >
                  登录
                </NavLink>
              )}
              <button
                ref={menuButtonRef}
                type="button"
                onClick={() => setMenuOpen(true)}
                aria-label="打开导航菜单"
                aria-expanded={menuOpen}
                aria-controls="mobile-navigation"
                className="relative grid h-10 w-10 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface)] text-[var(--color-ink-soft)] transition-colors duration-150 hover:border-[var(--color-ink)]/40 hover:text-[var(--color-ink)] active:scale-[0.98] lg:hidden"
              >
                <List size={19} />
              </button>
            </div>
          </div>
        </header>

        <DanmakuLayer />

        <main
          ref={mainRef}
          id="main-content"
          className={`mx-auto max-w-[1440px] px-4 py-6 outline-none focus-visible:outline-none sm:px-6 lg:px-8 lg:py-8 ${
            docked ? "xl:pr-[416px]" : ""
          }`}
          tabIndex={-1}
        >
          <Outlet />
        </main>
        <footer className="mx-auto max-w-[1440px] px-4 pb-8 sm:px-6 lg:px-8">
          <div className="flex flex-col gap-2 border-t border-[var(--color-line-soft)] pt-5 text-xs leading-5 text-[var(--color-ink-faint)] sm:flex-row sm:items-center sm:justify-between">
            <div className="flex flex-wrap items-center gap-2">
              <span>EasyStock · 个人持仓与行情看板</span>
              <span aria-hidden="true">·</span>
              <a
                href="https://linux.do"
                target="_blank"
                rel="noreferrer"
                className="font-medium text-[var(--color-ink-soft)] underline-offset-4 transition-colors hover:text-[var(--color-ink)] hover:underline"
              >
                LINUX DO
              </a>
            </div>
            <p>数据来自公开接口，仅供学习参考，不构成投资建议</p>
          </div>
        </footer>
        </div>
      </div>

      <ChatRoomPanel />
      <AccountSettingsModal open={accountOpen} onClose={() => setAccountOpen(false)} />

      <AnimatePresence>
        {searchOpen && (
          <div
            className="fixed inset-0 z-50 md:hidden"
            role="dialog"
            aria-modal="true"
            aria-label="个股与 ETF 速查"
          >
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.16 }}
              className="absolute inset-0 bg-black/50 backdrop-blur-xs"
              aria-hidden="true"
              onClick={() => setSearchOpen(false)}
            />
            <motion.div
              initial={{ opacity: 0, y: -12 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -12 }}
              transition={{ duration: 0.18, ease: "easeOut" }}
              className="relative border-b border-[var(--color-line)] bg-[var(--color-surface)] p-3 pt-[max(0.75rem,env(safe-area-inset-top))] shadow-[var(--shadow-popover)]"
            >
              <div className="flex items-center gap-2">
                <div className="min-w-0 flex-1">
                  <StockSearch
                    variant="header"
                    showRecent
                    autoFocus
                    showButton={false}
                    clearOnPick
                    placeholder="代码 / 名称或简写 / 拼音首字母"
                    onPick={(code, hit) => {
                      setSearchOpen(false);
                      openStockDrawer(code, hit?.name);
                    }}
                  />
                </div>
                <button
                  type="button"
                  onClick={() => setSearchOpen(false)}
                  aria-label="关闭搜索"
                  className="grid h-10 w-10 shrink-0 place-items-center rounded-full border border-[var(--color-line)] bg-[var(--color-surface2)] text-[var(--color-ink-soft)]"
                >
                  <X size={18} />
                </button>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>

      <AnimatePresence>
        {menuOpen && (
          <div className="fixed inset-0 z-50 lg:hidden">
            <motion.div
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              transition={{ duration: 0.16 }}
              className="absolute inset-0 bg-black/45"
              aria-hidden="true"
              onClick={() => setMenuOpen(false)}
            />
            <motion.div
              ref={drawerRef}
              id="mobile-navigation"
              role="dialog"
              aria-modal="true"
              aria-label="导航菜单"
              initial={{ x: "-100%" }}
              animate={{ x: 0 }}
              exit={{ x: "-100%" }}
              transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
              className="absolute inset-y-0 left-0 flex w-[min(20rem,calc(100vw-2rem))] flex-col border-r border-[var(--color-line)] bg-[var(--color-surface)] shadow-[var(--shadow-popover)]"
            >
              <div className="flex h-16 items-center justify-between border-b border-[var(--color-line-soft)] pl-5 pr-3">
                <Brand />
                <button
                  ref={closeButtonRef}
                  type="button"
                  onClick={() => setMenuOpen(false)}
                  aria-label="关闭导航菜单"
                  className="grid h-10 w-10 place-items-center rounded-full text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                >
                  <X size={18} />
                </button>
              </div>
              <div className="flex-1 overflow-y-auto px-3 py-5">
                <Navigation isAdmin={isAdmin} onNavigate={() => setMenuOpen(false)} />
              </div>
              <div className="space-y-1 border-t border-[var(--color-line-soft)] p-3 pb-[max(0.75rem,env(safe-area-inset-bottom))]">
                <button
                  type="button"
                  onClick={toggle}
                  className="flex min-h-11 w-full items-center gap-3 rounded-lg px-3 text-sm font-medium text-[var(--color-ink-soft)] transition-colors hover:bg-[var(--color-surface2)] hover:text-[var(--color-ink)]"
                >
                  {themeIcon}
                  {themeLabel}
                </button>
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
}
