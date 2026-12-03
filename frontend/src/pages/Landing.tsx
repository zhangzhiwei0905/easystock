import { useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { List, X } from "@phosphor-icons/react";
import { BrandMark } from "../App";

const NAV_LINKS = [
  { href: "#features", label: "功能特性" },
  { href: "#process", label: "使用流程" },
  { href: "#pricing", label: "版本方案" },
  { href: "#faq", label: "常见问题" },
];

const HERO_KPIS = [
  { value: "10s", label: "盘中行情自动刷新" },
  { value: "T+1", label: "今日可卖实时校验" },
  { value: "3类", label: "股票、ETF 与场外基" },
  { value: "100%", label: "税后净额盈亏口径" },
];

const PREVIEW_HOLDINGS = [
  {
    name: "冰山冷热",
    code: "000530",
    tag: "T+1 锁200",
    price: "14.34",
    change: "+5.13%",
    shares: "400 / 200",
    todayPnl: "+47.00",
    up: true,
    pnlUp: true,
  },
  {
    name: "华菱线缆",
    code: "001208",
    tag: "今日买入",
    price: "11.43",
    change: "+1.42%",
    shares: "300 / 0",
    todayPnl: "-21.00",
    up: true,
    pnlUp: false,
  },
  {
    name: "创业板ETF易方达",
    code: "159915",
    tag: "",
    price: "2.482",
    change: "-0.72%",
    shares: "2000 / 2000",
    todayPnl: "-36.00",
    up: false,
    pnlUp: false,
  },
  {
    name: "九阳股份",
    code: "002242",
    tag: "",
    price: "36.99",
    change: "-10.00%",
    shares: "100 / 100",
    todayPnl: "-411.00",
    up: false,
    pnlUp: false,
  },
];

const MARKET_MARKS = [
  { shape: "square", label: "沪市主板" },
  { shape: "circle", label: "深市创业板" },
  { shape: "diamond", label: "北交所" },
  { shape: "square", label: "场内 ETF" },
  { shape: "circle", label: "场外公募" },
  { shape: "diamond", label: "收盘日报" },
] as const;

const PROCESS_STEPS = [
  {
    num: "1",
    title: "录入现有持仓或今日买入",
    desc: "支持代码、简称或拼音首字母统一检索股票、场内 ETF 与场外公募基金，明确区分老仓与今日新买，自动核算今日收益起点。",
  },
  {
    num: "2",
    title: "盘中记录加减仓与 T+1 校验",
    desc: "直接在持仓行记入买卖流水，系统自动扣减佣金、印花税与过户费并锁定当日新增份额，不再把老仓与新仓混算。",
  },
  {
    num: "3",
    title: "结合快讯、龙头与 K 线复盘",
    desc: "收盘后在个股抽屉或日报里对照买卖点与市场主线，持续积累自己的交易纪律与行业认知笔记。",
  },
];

const PRICING_PLANS = [
  {
    name: "基础记录",
    price: "¥0",
    unit: "/ 永久可用",
    desc: "适合快速录入持仓与关注每日净值波动",
    ctaLabel: "免费开始",
    ctaTo: "/portfolio",
    featured: false,
    features: [
      "股票、场内 ETF 与场外基金统一看板",
      "盘中 10 秒实时行情自动刷新",
      "自选分组与快捷个股抽屉",
      "隐私金额一键隐藏开关",
      "多端自适应桌面与手机视图",
    ],
  },
  {
    name: "完整投研版",
    price: "¥0",
    unit: "/ 公测开放",
    desc: "包含完整交易流水、T+1 规则与收盘复盘体系",
    ctaLabel: "立即体验",
    ctaTo: "/portfolio",
    featured: true,
    features: [
      "含基础记录全部功能",
      "加仓合并与税后净额今日盈亏",
      "A 股 T+1 可卖股数实时校验",
      "K 线买卖打点复盘与收盘日报",
      "与我相关快讯匹配与板块龙头",
    ],
  },
  {
    name: "私有自托管",
    price: "自部署",
    unit: "/ 独立数据",
    desc: "适合希望数据完全掌握在自己服务器的用户",
    ctaLabel: "查看部署说明",
    ctaTo: "#faq",
    featured: false,
    features: [
      "本地 SQLite 单文件完整持仓库",
      "自定义管理员盯盘与 Bark 推送",
      "自定义 AI 模型与复盘提示词",
      "行业知识库与产业链图谱沉淀",
      "一键构建发布脚本直接上线",
    ],
  },
];

const FAQ_ITEMS = [
  {
    q: "为什么今日盈亏和券商 App 里的税后净额能对齐？",
    a: "系统会区分“已有持仓”与“今日买入”两种起算基准，并在记录买卖流水时自动按实际费率扣减佣金、印花税与沪市过户费，按昨日收盘市值与当日净现金流共同核算当日盈亏。",
  },
  {
    q: "同一只股票加仓时，会重复建两条记录吗？",
    a: "不会。从持仓行点击“买入”或从底部录入同一只标的，都会自动合并到同一持仓行并重新计算加权持仓成本；若是当日新买入部分，会自动标记为 T+1 锁定。",
  },
  {
    q: "场外公募基金和场内 ETF 的口径有什么区别？",
    a: "场内 ETF 按实时盘口价与股数计算市值和涨跌；场外基金则录入持有金额，在盘中结合重仓股估值与最新净值给出当日参考收益估算。",
  },
  {
    q: "不同账号的持仓和自选数据是隔离的吗？",
    a: "是的。持仓明细、交易流水、自选分组和基金记录全部按登录用户 ID 严格隔离，未登录无法读取任何个人持仓数据。",
  },
  {
    q: "盘中看盘时不想让旁边的人看到具体金额怎么办？",
    a: "工作台顶部内置“隐藏金额”切换按钮，开启后市值、成本与盈亏金额会自动脱敏掩码显示，仅保留涨跌比例方便关注节奏。",
  },
  {
    q: "行情和资讯数据来源是什么？可以用于自动下单吗？",
    a: "行情与公开资讯来自标准市场数据源，仅用于个人学习、持仓记录与复盘分析，不连接券商实盘交易通道，也不构成任何投资建议。",
  },
];

export default function Landing() {
  const [menuOpen, setMenuOpen] = useState(false);
  const [openFaqs, setOpenFaqs] = useState<Set<number>>(() => new Set([0]));
  const menuBtnRef = useRef<HTMLButtonElement>(null);
  const closeBtnRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!menuOpen) return;
    const prevOverflow = document.body.style.overflow;
    const menuBtn = menuBtnRef.current;
    const desktopQuery = window.matchMedia("(min-width: 1024px)");
    document.body.style.overflow = "hidden";
    closeBtnRef.current?.focus();

    function onDesktopChange(event: MediaQueryListEvent) {
      if (event.matches) setMenuOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") setMenuOpen(false);
    }

    document.addEventListener("keydown", onKeyDown);
    desktopQuery.addEventListener("change", onDesktopChange);
    return () => {
      document.body.style.overflow = prevOverflow;
      document.removeEventListener("keydown", onKeyDown);
      desktopQuery.removeEventListener("change", onDesktopChange);
      if (menuBtn?.offsetParent !== null) menuBtn?.focus({ preventScroll: true });
    };
  }, [menuOpen]);

  function toggleFaq(index: number) {
    setOpenFaqs((prev) => {
      const next = new Set(prev);
      if (next.has(index)) next.delete(index);
      else next.add(index);
      return next;
    });
  }

  return (
    <div className="min-h-dvh bg-[#ffffff] text-[#201f20] antialiased">
      {/* 1. 顶部导航栏 */}
      <header className="bg-[#ffffff]">
        <div className="mx-auto flex h-[76px] max-w-[1248px] items-center justify-between gap-6 px-6">
          <a href="#top" className="inline-flex shrink-0 items-center gap-2.5 whitespace-nowrap">
            <BrandMark size={28} />
            <span className="text-[18px] font-semibold tracking-[-0.02em] text-[#201f20]">
              EasyStock
            </span>
          </a>

          <nav aria-label="主导航" className="hidden items-center gap-8 lg:flex">
            {NAV_LINKS.map((item) => (
              <a
                key={item.href}
                href={item.href}
                className="whitespace-nowrap text-[15px] text-[#494949] transition-colors hover:text-[#201f20]"
              >
                {item.label}
              </a>
            ))}
          </nav>

          <div className="hidden items-center gap-5 lg:flex">
            <Link
              to="/portfolio"
              className="whitespace-nowrap text-[15px] font-medium text-[#201f20] transition-opacity hover:opacity-75"
            >
              登录看板
            </Link>
            <Link
              to="/portfolio"
              className="inline-flex h-11 items-center justify-center rounded-full bg-[#2e5bff] px-[22px] text-[15px] font-medium whitespace-nowrap text-[#fcfcfd] transition-colors hover:bg-[#2149db]"
            >
              免费开始
            </Link>
          </div>

          <button
            ref={menuBtnRef}
            type="button"
            onClick={() => setMenuOpen((open) => !open)}
            aria-label={menuOpen ? "关闭导航菜单" : "打开导航菜单"}
            aria-expanded={menuOpen}
            className="inline-flex h-11 w-11 items-center justify-center rounded-full border border-[#e0e0df] bg-[#ffffff] text-[#201f20] lg:hidden"
          >
            {menuOpen ? <X size={20} /> : <List size={20} />}
          </button>
        </div>

        {menuOpen && (
          <div className="border-y border-[#e0e0df] bg-[#ffffff] px-6 pt-4 pb-6 lg:hidden">
            <div className="flex flex-col gap-3">
              {NAV_LINKS.map((item) => (
                <a
                  key={item.href}
                  href={item.href}
                  onClick={() => setMenuOpen(false)}
                  className="py-1.5 text-base font-medium text-[#201f20]"
                >
                  {item.label}
                </a>
              ))}
              <Link
                to="/portfolio"
                onClick={() => setMenuOpen(false)}
                className="py-1.5 text-base font-medium text-[#201f20]"
              >
                登录看板
              </Link>
              <div className="mt-2 flex items-center gap-3">
                <Link
                  to="/portfolio"
                  onClick={() => setMenuOpen(false)}
                  className="inline-flex h-11 flex-1 items-center justify-center rounded-full bg-[#2e5bff] px-5 text-[15px] font-medium text-[#fcfcfd]"
                >
                  免费开始
                </Link>
                <button
                  ref={closeBtnRef}
                  type="button"
                  onClick={() => setMenuOpen(false)}
                  className="inline-flex h-11 items-center justify-center rounded-full border border-[#e0e0df] px-5 text-[15px] font-medium text-[#201f20]"
                >
                  收起
                </button>
              </div>
            </div>
          </div>
        )}
      </header>

      <main id="top">
        {/* 2. 首屏 Hero 区域 */}
        <section className="pt-10 pb-12 lg:pt-[72px] lg:pb-16">
          <div className="mx-auto grid max-w-[1248px] grid-cols-[minmax(0,1fr)] items-center gap-9 px-6 lg:grid-cols-[minmax(0,0.92fr)_minmax(0,1.08fr)] lg:gap-14">
            <div className="min-w-0">
              <h1 className="text-[36px] leading-[1.18] font-medium tracking-[-0.025em] text-[#201f20] lg:text-[48px] lg:leading-[1.14]">
                让每一笔持仓清晰有序
              </h1>
              <p className="mt-5 max-w-[480px] text-base leading-[1.65] text-[#494949]">
                EasyStock将 A 股、场内 ETF 与场外公募基金放进同一个安静工作台，对齐税后净额、T+1 可卖约束与每日复盘节奏。
              </p>

              <div className="mt-7 flex flex-wrap items-center gap-3">
                <Link
                  to="/portfolio"
                  className="inline-flex h-11 items-center justify-center rounded-full bg-[#2e5bff] px-[22px] text-[15px] font-medium whitespace-nowrap text-[#fcfcfd] transition-colors hover:bg-[#2149db]"
                >
                  免费开始
                </Link>
                <Link
                  to="/news"
                  className="inline-flex h-11 items-center justify-center rounded-full border border-[#e0e0df] bg-[#ffffff] px-[22px] text-[15px] font-medium whitespace-nowrap text-[#201f20] transition-colors hover:border-[#201f20]"
                >
                  进入实时看板
                </Link>
              </div>

              <div className="mt-7 flex items-center gap-3">
                <span className="inline-flex items-center" aria-hidden="true">
                  <span className="inline-flex h-7 w-7 items-center justify-center rounded-full border-2 border-[#ffffff] bg-[#201f20] text-[11px] font-semibold text-[#fcfcfd]">
                    陈
                  </span>
                  <span className="-ml-2 inline-flex h-7 w-7 items-center justify-center rounded-full border-2 border-[#ffffff] bg-[#494949] text-[11px] font-semibold text-[#fcfcfd]">
                    林
                  </span>
                  <span className="-ml-2 inline-flex h-7 w-7 items-center justify-center rounded-full border-2 border-[#ffffff] bg-[#2e5bff] text-[11px] font-semibold text-[#fcfcfd]">
                    周
                  </span>
                </span>
                <span className="text-sm text-[#606060]">
                  面向个人投资者的股基持仓与复盘工作台
                </span>
              </div>

              <div className="mt-7 grid grid-cols-2 gap-5 border-t border-[#e0e0df] pt-6 sm:grid-cols-4 sm:gap-4">
                {HERO_KPIS.map((kpi) => (
                  <div key={kpi.label} className="min-w-0">
                    <div className="tnum text-[28px] leading-[1.15] font-medium tracking-[-0.02em] text-[#201f20]">
                      {kpi.value}
                    </div>
                    <div className="mt-1.5 text-[13px] leading-[1.4] text-[#606060]">
                      {kpi.label}
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* 浏览器外框包裹的持仓看板产品预览 */}
            <div
              className="min-w-0 overflow-hidden rounded-lg border border-[#e0e0df] bg-[#ffffff]"
              aria-label="EasyStock持仓工作台预览"
            >
              <div className="flex h-9 items-center gap-1.5 border-b border-[#e0e0df] bg-[#f7f6f6] px-3.5">
                <span className="h-2 w-2 rounded-full bg-[#201f20]" />
                <span className="h-2 w-2 rounded-full bg-[#9f9f9d]" />
                <span className="h-2 w-2 rounded-full bg-[#9f9f9d]" />
              </div>

              <div className="flex h-11 items-center justify-between border-b border-[#e0e0df] bg-[#ffffff] px-4">
                <div className="flex items-center gap-2.5">
                  <span className="h-3.5 w-3.5 rounded-[4px] bg-[#201f20]" />
                  <span className="text-[13px] font-semibold text-[#201f20]">我的持仓</span>
                </div>
                <div className="flex items-center gap-2">
                  <span className="h-2.5 w-11 rounded-full bg-[#dcdcdc]" />
                  <span className="h-2.5 w-11 rounded-full bg-[#dcdcdc]" />
                  <span className="hidden h-2.5 w-11 rounded-full bg-[#dcdcdc] sm:inline-block" />
                  <span className="h-4 w-12 rounded-full bg-[#2e5bff]" />
                </div>
              </div>

              <div className="bg-[#f7f6f6] p-3.5 sm:p-5">
                <div className="mb-3.5 grid grid-cols-[minmax(0,1fr)] gap-2 sm:grid-cols-3 sm:gap-3">
                  <div className="flex items-baseline justify-between rounded-lg border border-[#e0e0df] bg-[#ffffff] px-3.5 py-2.5 sm:block sm:py-3">
                    <div className="text-xs text-[#606060]">股票总市值</div>
                    <div className="tnum text-base font-semibold text-[#201f20] sm:mt-1 sm:text-lg">
                      ¥17,816.00
                    </div>
                  </div>
                  <div className="flex items-baseline justify-between rounded-lg border border-[#e0e0df] bg-[#ffffff] px-3.5 py-2.5 sm:block sm:py-3">
                    <div className="text-xs text-[#606060]">持仓总成本</div>
                    <div className="tnum text-base font-semibold text-[#201f20] sm:mt-1 sm:text-lg">
                      ¥18,767.05
                    </div>
                  </div>
                  <div className="flex items-baseline justify-between rounded-lg border border-[#e0e0df] bg-[#ffffff] px-3.5 py-2.5 sm:block sm:py-3">
                    <div className="text-xs text-[#606060]">已实现收益</div>
                    <div className="tnum text-base font-semibold text-[#c73542] sm:mt-1 sm:text-lg">
                      +477.81
                    </div>
                  </div>
                </div>

                <div className="overflow-hidden rounded-lg border border-[#e0e0df] bg-[#ffffff]">
                  <div className="grid grid-cols-[1.4fr_0.8fr_1fr] items-center gap-2 border-b border-[#e0e0df] bg-[#f7f6f6] px-3.5 py-2.5 text-xs font-medium text-[#555555] sm:grid-cols-[1.55fr_0.75fr_0.85fr_1fr_0.95fr]">
                    <div>标的</div>
                    <div className="text-right">现价</div>
                    <div className="hidden text-right sm:block">涨跌</div>
                    <div className="hidden text-right sm:block">持仓 / 可卖</div>
                    <div className="text-right">今日盈亏</div>
                  </div>

                  {PREVIEW_HOLDINGS.map((row, idx) => (
                    <div
                      key={row.code}
                      className={`grid grid-cols-[1.4fr_0.8fr_1fr] items-center gap-2 px-3.5 py-2.5 text-[13px] sm:grid-cols-[1.55fr_0.75fr_0.85fr_1fr_0.95fr] ${
                        idx < PREVIEW_HOLDINGS.length - 1 ? "border-b border-[#e0e0df]" : ""
                      }`}
                    >
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-1.5 font-semibold leading-snug text-[#201f20]">
                          <span>{row.name}</span>
                          {row.tag && (
                            <span className="rounded-full border border-[#e0e0df] bg-[#f7f6f6] px-1.5 py-0 text-[10px] font-medium text-[#494949]">
                              {row.tag}
                            </span>
                          )}
                        </div>
                        <div className="tnum text-[11px] text-[#606060]">{row.code}</div>
                      </div>
                      <div
                        className={`tnum text-right ${
                          row.up ? "text-[#c73542]" : "text-[#087f5b]"
                        }`}
                      >
                        {row.price}
                      </div>
                      <div
                        className={`tnum hidden text-right sm:block ${
                          row.up ? "text-[#c73542]" : "text-[#087f5b]"
                        }`}
                      >
                        {row.change}
                      </div>
                      <div className="tnum hidden text-right text-[#494949] sm:block">
                        {row.shares}
                      </div>
                      <div
                        className={`tnum text-right ${
                          row.pnlUp ? "text-[#c73542]" : "text-[#087f5b]"
                        }`}
                      >
                        {row.todayPnl}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 3. 多市场与数据链路标志条 */}
        <section className="py-12">
          <div className="mx-auto max-w-[1248px] px-6">
            <p className="mb-7 text-center text-sm text-[#606060]">
              覆盖多市场实时行情与个人投研数据链路
            </p>
            <div className="grid grid-cols-2 items-center gap-x-3 gap-y-4 lg:grid-cols-6 lg:gap-5">
              {MARKET_MARKS.map((mark) => (
                <div
                  key={mark.label}
                  className="inline-flex items-center justify-center gap-2.5 text-sm font-semibold whitespace-nowrap text-[#201f20]"
                >
                  <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true">
                    {mark.shape === "square" && (
                      <rect x="2" y="2" width="12" height="12" rx="3" fill="#201f20" />
                    )}
                    {mark.shape === "circle" && (
                      <circle cx="8" cy="8" r="6" fill="#d9d9d8" />
                    )}
                    {mark.shape === "diamond" && (
                      <path
                        d="M8 2 L14 8 L8 14 L2 8 Z"
                        fill="none"
                        stroke="#201f20"
                        strokeWidth="1.6"
                      />
                    )}
                  </svg>
                  <span>{mark.label}</span>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 4. 交替图文功能区 */}
        <section id="features" className="pt-16 pb-12 lg:pt-24 lg:pb-16">
          <div className="mx-auto max-w-[1248px] px-6">
            <div className="mx-auto mb-12 max-w-[640px] text-center lg:mb-16">
              <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#201f20] lg:text-[36px]">
                一个工作台，管住持仓与复盘节奏
              </h2>
              <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                从盘中报价、手续费口径核算到收盘后的交易复盘与快讯过滤，把零散的工具整合成一条清晰链路。
              </p>
            </div>

            <div className="flex flex-col gap-12 lg:gap-[72px]">
              {/* 行 1：左图右文 */}
              <div className="grid grid-cols-[minmax(0,1fr)] items-center gap-9 lg:grid-cols-2 lg:gap-16">
                <div className="min-w-0 rounded-lg border border-[#e0e0df] bg-[#ffffff] p-5">
                  <div className="rounded-md border border-[#e0e0df] bg-[#f7f6f6] p-6">
                    <svg viewBox="0 0 460 270" width="100%" aria-hidden="true">
                      <rect x="16" y="16" width="428" height="238" rx="8" fill="#ffffff" stroke="#e0e0df" />
                      <rect x="40" y="42" width="170" height="58" rx="6" fill="#f7f6f6" stroke="#e0e0df" />
                      <rect x="56" y="56" width="64" height="8" rx="4" fill="#d2d2d0" />
                      <rect x="56" y="74" width="108" height="12" rx="4" fill="#201f20" />
                      <rect x="226" y="42" width="194" height="58" rx="6" fill="#f7f6f6" stroke="#e0e0df" />
                      <rect x="242" y="56" width="84" height="8" rx="4" fill="#d2d2d0" />
                      <rect x="242" y="74" width="110" height="12" rx="4" fill="#2e5bff" />
                      <rect x="40" y="118" width="380" height="110" rx="6" fill="#f7f6f6" stroke="#e0e0df" />
                      <path
                        d="M64 202 L124 182 L182 190 L248 152 L316 164 L394 134"
                        fill="none"
                        stroke="#201f20"
                        strokeWidth="3"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                      <circle cx="248" cy="152" r="5.5" fill="#2e5bff" />
                      <circle cx="394" cy="134" r="5.5" fill="#201f20" />
                    </svg>
                  </div>
                </div>
                <div className="min-w-0">
                  <h3 className="text-[24px] leading-[1.25] font-medium tracking-[-0.015em] text-[#201f20] lg:text-[28px]">
                    股基统一持仓与税后今日盈亏
                  </h3>
                  <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                    同一只股票多次加仓自动按加权成本合并，清晰区分“已有持仓”与“今日买入”。T+1 可卖股数、佣金、印花税与过户费自动计入，对齐券商 App 真实净额。
                  </p>
                  <Link
                    to="/portfolio"
                    className="mt-5 inline-flex items-center gap-1.5 text-[15px] font-medium text-[#201f20] underline-offset-4 hover:underline"
                  >
                    查看持仓看板 →
                  </Link>
                </div>
              </div>

              {/* 行 2：左文右图 */}
              <div className="grid grid-cols-[minmax(0,1fr)] items-center gap-9 lg:grid-cols-2 lg:gap-16">
                <div className="min-w-0">
                  <h3 className="text-[24px] leading-[1.25] font-medium tracking-[-0.015em] text-[#201f20] lg:text-[28px]">
                    关联持仓的实时快讯与板块龙头
                  </h3>
                  <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                    聚合多源财经快讯，自动高亮与当前持仓及自选分组相关的事件，并支持 AI 要闻速览与板块龙头梯队联动，不被无关噪音打断判断。
                  </p>
                  <Link
                    to="/news"
                    className="mt-5 inline-flex items-center gap-1.5 text-[15px] font-medium text-[#201f20] underline-offset-4 hover:underline"
                  >
                    查看实时快讯 →
                  </Link>
                </div>
                <div className="order-first min-w-0 rounded-lg border border-[#e0e0df] bg-[#ffffff] p-5 lg:order-last">
                  <div className="rounded-md border border-[#e0e0df] bg-[#f7f6f6] p-6">
                    <svg viewBox="0 0 460 270" width="100%" aria-hidden="true">
                      <rect x="16" y="16" width="428" height="238" rx="8" fill="#ffffff" stroke="#e0e0df" />
                      <rect x="40" y="42" width="120" height="22" rx="11" fill="#201f20" />
                      <rect x="172" y="42" width="96" height="22" rx="11" fill="#f7f6f6" stroke="#e0e0df" />
                      <rect x="280" y="42" width="84" height="22" rx="11" fill="#f7f6f6" stroke="#e0e0df" />
                      <rect x="40" y="84" width="380" height="44" rx="6" fill="#f7f6f6" stroke="#e0e0df" />
                      <circle cx="62" cy="106" r="6" fill="#2e5bff" />
                      <rect x="80" y="101" width="210" height="10" rx="5" fill="#201f20" />
                      <rect x="330" y="101" width="68" height="10" rx="5" fill="#c7c7c5" />
                      <rect x="40" y="140" width="380" height="44" rx="6" fill="#f7f6f6" stroke="#e0e0df" />
                      <circle cx="62" cy="162" r="6" fill="#8f8f8d" />
                      <rect x="80" y="157" width="248" height="10" rx="5" fill="#494949" />
                      <rect x="40" y="196" width="380" height="36" rx="6" fill="#ffffff" stroke="#e0e0df" />
                      <rect x="58" y="210" width="180" height="8" rx="4" fill="#c7c7c5" />
                    </svg>
                  </div>
                </div>
              </div>

              {/* 行 3：左图右文 */}
              <div className="grid grid-cols-[minmax(0,1fr)] items-center gap-9 lg:grid-cols-2 lg:gap-16">
                <div className="min-w-0 rounded-lg border border-[#e0e0df] bg-[#ffffff] p-5">
                  <div className="rounded-md border border-[#e0e0df] bg-[#f7f6f6] p-6">
                    <svg viewBox="0 0 460 270" width="100%" aria-hidden="true">
                      <rect x="16" y="16" width="428" height="238" rx="8" fill="#ffffff" stroke="#e0e0df" />
                      <line x1="56" y1="214" x2="404" y2="214" stroke="#e0e0df" strokeWidth="1.5" />
                      <rect x="78" y="138" width="22" height="48" rx="3" fill="#087f5b" opacity="0.82" />
                      <line x1="89" y1="122" x2="89" y2="198" stroke="#087f5b" strokeWidth="2" />
                      <rect x="128" y="110" width="22" height="54" rx="3" fill="#c73542" opacity="0.88" />
                      <line x1="139" y1="92" x2="139" y2="178" stroke="#c73542" strokeWidth="2" />
                      <rect x="178" y="96" width="22" height="42" rx="3" fill="#c73542" opacity="0.88" />
                      <line x1="189" y1="80" x2="189" y2="150" stroke="#c73542" strokeWidth="2" />
                      <rect x="228" y="116" width="22" height="46" rx="3" fill="#087f5b" opacity="0.82" />
                      <line x1="239" y1="100" x2="239" y2="174" stroke="#087f5b" strokeWidth="2" />
                      <rect x="278" y="82" width="22" height="58" rx="3" fill="#c73542" opacity="0.88" />
                      <line x1="289" y1="64" x2="289" y2="152" stroke="#c73542" strokeWidth="2" />
                      <rect x="328" y="64" width="22" height="44" rx="3" fill="#2e5bff" />
                      <circle cx="139" cy="188" r="7" fill="#2e5bff" />
                      <circle cx="339" cy="52" r="7" fill="#201f20" />
                    </svg>
                  </div>
                </div>
                <div className="min-w-0">
                  <h3 className="text-[24px] leading-[1.25] font-medium tracking-[-0.015em] text-[#201f20] lg:text-[28px]">
                    交易 K 线复盘与每日收盘沉淀
                  </h3>
                  <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                    每笔模拟买卖自动标注在个股日 K 线均线图上，搭配每日收盘日报、涨停连板梯队与行业知识库，让每笔操作都有迹可循。
                  </p>
                  <Link
                    to="/reports"
                    className="mt-5 inline-flex items-center gap-1.5 text-[15px] font-medium text-[#201f20] underline-offset-4 hover:underline"
                  >
                    查看收盘日报 →
                  </Link>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* 5. 三步接入流程 */}
        <section id="process" className="pt-16 pb-12 lg:pt-24 lg:pb-16">
          <div className="mx-auto grid max-w-[1248px] grid-cols-[minmax(0,1fr)] items-start gap-9 px-6 lg:grid-cols-[minmax(0,0.78fr)_minmax(0,1.22fr)] lg:gap-16">
            <div className="min-w-0">
              <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#201f20] lg:text-[36px]">
                三步建立你的个人投研看板
              </h2>
              <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                不需要复杂表格和繁琐导出，几分钟内即可同步当前持仓并开启盘中跟踪。
              </p>
            </div>

            <div className="relative flex min-w-0 flex-col gap-10">
              <span
                aria-hidden="true"
                className="absolute top-[18px] bottom-6 left-[17px] w-px bg-[#e0e0df]"
              />
              {PROCESS_STEPS.map((step) => (
                <div
                  key={step.num}
                  className="relative grid grid-cols-[36px_minmax(0,1fr)] items-start gap-5"
                >
                  <span className="relative z-10 inline-flex h-9 w-9 items-center justify-center rounded-full bg-[#201f20] text-sm font-semibold text-[#fcfcfd]">
                    {step.num}
                  </span>
                  <div className="min-w-0">
                    <h3 className="mt-0.5 text-lg font-medium text-[#201f20]">{step.title}</h3>
                    <p className="mt-2 text-[15px] leading-[1.65] text-[#494949]">{step.desc}</p>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </section>

        {/* 6. 使用场景证言 */}
        <section className="pt-16 pb-12 lg:pt-24 lg:pb-16">
          <div className="mx-auto max-w-[1248px] px-6">
            <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#201f20] lg:text-[36px]">
              认真记录的人，更看重数字可信
            </h2>

            <div className="mt-10">
              <div aria-hidden="true" className="mb-3 text-[40px] leading-none font-semibold text-[#201f20]">
                “
              </div>
              <blockquote className="m-0 max-w-[820px] text-[22px] leading-[1.42] font-medium tracking-[-0.015em] text-[#201f20] lg:text-[28px] lg:leading-[1.38]">
                以前在表格里算加仓成本和当日盈亏总是对不上券商 App，现在只看这一个看板就够了，可卖股数和手续费也一目了然。
              </blockquote>
              <div className="mt-5 flex items-center gap-3">
                <span className="inline-flex h-[38px] w-[38px] items-center justify-center rounded-full border border-[#e0e0df] bg-[#f7f6f6] text-[13px] font-semibold text-[#201f20]">
                  周
                </span>
                <div>
                  <div className="text-sm font-semibold text-[#201f20]">周明远</div>
                  <div className="text-[13px] text-[#606060]">
                    个人投资者 · 7 年 A 股与 ETF 交易经验
                  </div>
                </div>
              </div>
            </div>

            <div className="mt-14 grid grid-cols-[minmax(0,1fr)] gap-8 lg:grid-cols-2 lg:gap-12">
              <div className="min-w-0">
                <div aria-hidden="true" className="mb-2 text-[28px] leading-none font-semibold text-[#201f20]">
                  “
                </div>
                <p className="text-base leading-[1.65] text-[#494949]">
                  把股票和场外基金放在一起看很省心，盘中不再需要频繁切几个软件对估值，隐藏金额按钮在公司看盘也更安心。
                </p>
                <div className="mt-5 flex items-center gap-3">
                  <span className="inline-flex h-[38px] w-[38px] items-center justify-center rounded-full border border-[#e0e0df] bg-[#f7f6f6] text-[13px] font-semibold text-[#201f20]">
                    林
                  </span>
                  <div>
                    <div className="text-sm font-semibold text-[#201f20]">林舒晴</div>
                    <div className="text-[13px] text-[#606060]">定投基金与宽基 ETF 持有者</div>
                  </div>
                </div>
              </div>

              <div className="min-w-0">
                <div aria-hidden="true" className="mb-2 text-[28px] leading-none font-semibold text-[#201f20]">
                  “
                </div>
                <p className="text-base leading-[1.65] text-[#494949]">
                  收盘日报加上 K 线买卖打点，周末复盘一周操作时能一眼看出哪笔是追高、哪笔是按计划减仓。
                </p>
                <div className="mt-5 flex items-center gap-3">
                  <span className="inline-flex h-[38px] w-[38px] items-center justify-center rounded-full border border-[#e0e0df] bg-[#f7f6f6] text-[13px] font-semibold text-[#201f20]">
                    陈
                  </span>
                  <div>
                    <div className="text-sm font-semibold text-[#201f20]">陈致远</div>
                    <div className="text-[13px] text-[#606060]">短线交易记录与复盘用户</div>
                  </div>
                </div>
              </div>
            </div>

            <p className="mt-6 text-[13px] text-[#606060]">
              注：以上为典型使用场景与角色示例反馈，用于展示功能适用方向。
            </p>
          </div>
        </section>

        {/* 7. 版本方案对比 */}
        <section id="pricing" className="pt-16 pb-12 lg:pt-24 lg:pb-16">
          <div className="mx-auto max-w-[1248px] px-6">
            <div className="mx-auto mb-12 max-w-[640px] text-center lg:mb-16">
              <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#201f20] lg:text-[36px]">
                清晰透明的使用方式
              </h2>
              <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                个人日常持仓与复盘核心能力完整开放，也支持完全私有化自托管部署。
              </p>
            </div>

            <div className="grid grid-cols-[minmax(0,1fr)] items-stretch gap-6 lg:grid-cols-3">
              {PRICING_PLANS.map((plan) => {
                const ctaClass = plan.featured
                  ? "inline-flex h-11 items-center justify-center rounded-full bg-[#2e5bff] px-[22px] text-[15px] font-medium text-[#fcfcfd] transition-colors hover:bg-[#2149db]"
                  : "inline-flex h-11 items-center justify-center rounded-full border border-[#e0e0df] bg-[#ffffff] px-[22px] text-[15px] font-medium text-[#201f20] transition-colors hover:border-[#201f20]";

                return (
                  <div
                    key={plan.name}
                    className={`flex min-w-0 flex-col rounded-lg px-7 py-8 ${
                      plan.featured ? "border-[1.5px] border-[#201f20] bg-[#ffffff]" : ""
                    }`}
                  >
                    <div className="flex items-center justify-between gap-3">
                      <h3 className="text-lg font-semibold text-[#201f20]">{plan.name}</h3>
                      {plan.featured && (
                        <span className="rounded-full bg-[#201f20] px-2.5 py-0.5 text-xs font-medium text-[#fcfcfd]">
                          推荐
                        </span>
                      )}
                    </div>

                    <div className="mt-4 flex items-baseline gap-1.5">
                      <span className="tnum text-[36px] leading-none font-medium tracking-[-0.02em] text-[#201f20]">
                        {plan.price}
                      </span>
                      <span className="text-sm text-[#606060]">{plan.unit}</span>
                    </div>

                    <p className="mt-2.5 mb-6 text-sm text-[#494949]">{plan.desc}</p>

                    {plan.ctaTo.startsWith("#") ? (
                      <a href={plan.ctaTo} className={ctaClass}>
                        {plan.ctaLabel}
                      </a>
                    ) : (
                      <Link to={plan.ctaTo} className={ctaClass}>
                        {plan.ctaLabel}
                      </Link>
                    )}

                    <ul className="mt-6 flex flex-col gap-3 border-t border-[#e0e0df] pt-6 text-sm text-[#494949]">
                      {plan.features.map((feat) => (
                        <li key={feat} className="flex items-center gap-2.5">
                          <span
                            aria-hidden="true"
                            className="inline-flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full border border-[#e0e0df] bg-[#f7f6f6] text-[11px] text-[#201f20]"
                          >
                            ✓
                          </span>
                          <span>{feat}</span>
                        </li>
                      ))}
                    </ul>
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* 8. 常见问题 */}
        <section id="faq" className="pt-16 pb-12 lg:pt-24 lg:pb-16">
          <div className="mx-auto grid max-w-[1248px] grid-cols-[minmax(0,1fr)] items-start gap-9 px-6 lg:grid-cols-[minmax(0,0.78fr)_minmax(0,1.22fr)] lg:gap-16">
            <div className="min-w-0">
              <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#201f20] lg:text-[36px]">
                常见使用问题
              </h2>
              <p className="mt-3.5 text-base leading-[1.65] text-[#494949]">
                关于盈亏计算口径、T+1 校验、数据来源与隐私隔离的常见解答。
              </p>
              <Link
                to="/portfolio"
                className="mt-5 inline-flex items-center gap-1.5 text-[15px] font-medium text-[#201f20] underline-offset-4 hover:underline"
              >
                直接进入工作台 →
              </Link>
            </div>

            <div className="min-w-0 border-t border-[#e0e0df]">
              {FAQ_ITEMS.map((item, idx) => {
                const isOpen = openFaqs.has(idx);
                return (
                  <div key={item.q} className="border-b border-[#e0e0df]">
                    <button
                      type="button"
                      aria-expanded={isOpen}
                      onClick={() => toggleFaq(idx)}
                      className="flex w-full items-center justify-between gap-4 py-5 text-left text-base font-medium text-[#201f20]"
                    >
                      <span>{item.q}</span>
                      <span
                        aria-hidden="true"
                        className="inline-flex h-[26px] w-[26px] shrink-0 items-center justify-center rounded-full border border-[#e0e0df] text-sm text-[#494949]"
                      >
                        {isOpen ? "−" : "+"}
                      </span>
                    </button>
                    {isOpen && (
                      <div className="pr-10 pb-5 text-[15px] leading-[1.65] text-[#494949]">
                        {item.a}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </div>
        </section>

        {/* 9. 反色收尾行动横幅 */}
        <section className="mt-10 bg-[#141314] py-20 text-[#fcfcfd]">
          <div className="mx-auto flex max-w-[1248px] flex-col items-start justify-between gap-8 px-6 lg:flex-row lg:items-center">
            <h2 className="text-[28px] leading-[1.2] font-medium tracking-[-0.02em] text-[#fcfcfd] lg:text-[36px]">
              把看盘、记录与复盘，收拢在一张安静的页面里。
            </h2>
            <div className="flex shrink-0 flex-wrap items-center gap-3">
              <Link
                to="/portfolio"
                className="inline-flex h-11 items-center justify-center rounded-full bg-[#fcfcfd] px-[22px] text-[15px] font-medium whitespace-nowrap text-[#141314] transition-opacity hover:opacity-90"
              >
                免费开始
              </Link>
              <Link
                to="/portfolio"
                className="inline-flex h-11 items-center justify-center rounded-full border border-[#4b4a4d] bg-transparent px-[22px] text-[15px] font-medium whitespace-nowrap text-[#fcfcfd] transition-colors hover:border-[#fcfcfd]"
              >
                进入我的持仓
              </Link>
            </div>
          </div>
        </section>
      </main>

      {/* 10. 页脚 */}
      <footer className="bg-[#ffffff] pt-[72px] pb-12">
        <div className="mx-auto max-w-[1248px] px-6">
          <div className="grid grid-cols-[minmax(0,1fr)] gap-10 lg:grid-cols-[1.4fr_repeat(3,minmax(0,1fr))]">
            <div className="min-w-0">
              <a href="#top" className="inline-flex items-center gap-2.5">
                <BrandMark size={26} />
                <span className="text-[18px] font-semibold tracking-[-0.02em] text-[#201f20]">
                  EasyStock
                </span>
              </a>
              <p className="mt-3.5 max-w-[280px] text-sm leading-[1.6] text-[#606060]">
                个人理财与投资记录工作台，聚焦清晰可靠的股基持仓统计、实时盯盘与收盘复盘。
              </p>
            </div>

            <div>
              <h3 className="mb-3.5 text-[13px] font-semibold text-[#201f20]">核心功能</h3>
              <ul className="flex flex-col gap-2.5 text-sm text-[#606060]">
                <li><Link to="/portfolio" className="hover:text-[#201f20]">我的持仓</Link></li>
                <li><Link to="/groups" className="hover:text-[#201f20]">自选分组</Link></li>
                <li><Link to="/portfolio" className="hover:text-[#201f20]">交易流水</Link></li>
                <li><Link to="/portfolio" className="hover:text-[#201f20]">K 线复盘</Link></li>
              </ul>
            </div>

            <div>
              <h3 className="mb-3.5 text-[13px] font-semibold text-[#201f20]">行情与研究</h3>
              <ul className="flex flex-col gap-2.5 text-sm text-[#606060]">
                <li><Link to="/news" className="hover:text-[#201f20]">实时快讯</Link></li>
                <li><Link to="/leaders" className="hover:text-[#201f20]">板块龙头</Link></li>
                <li><Link to="/reports" className="hover:text-[#201f20]">收盘日报</Link></li>
                <li><Link to="/stock" className="hover:text-[#201f20]">综合分析</Link></li>
              </ul>
            </div>

            <div>
              <h3 className="mb-3.5 text-[13px] font-semibold text-[#201f20]">使用支持</h3>
              <ul className="flex flex-col gap-2.5 text-sm text-[#606060]">
                <li><a href="#process" className="hover:text-[#201f20]">快速上手</a></li>
                <li><a href="#pricing" className="hover:text-[#201f20]">版本方案</a></li>
                <li><a href="#faq" className="hover:text-[#201f20]">常见问题</a></li>
                <li><Link to="/portfolio" className="hover:text-[#201f20]">登录工作台</Link></li>
              </ul>
            </div>
          </div>

          <div className="mt-14 flex flex-wrap items-center justify-between gap-4 border-t border-[#e0e0df] pt-6 text-[13px] text-[#606060]">
            <span>© 2026 EasyStock · 数据仅供学习与持仓记录，不构成投资建议</span>
            <div className="flex items-center gap-5">
              <a href="#features" className="hover:text-[#201f20]">功能概览</a>
              <a href="#pricing" className="hover:text-[#201f20]">版本方案</a>
              <a href="#faq" className="hover:text-[#201f20]">数据口径说明</a>
            </div>
          </div>
        </div>
      </footer>
    </div>
  );
}
