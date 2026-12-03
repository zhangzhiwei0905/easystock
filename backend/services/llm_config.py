"""通用大模型（OpenAI 兼容）配置、提示词管理与调用日志服务。

- 支持后台动态配置 base_url / api_key / model / timeout / temperature，热生效免重启；
- 支持所有 9 个 AI 场景提示词的集中查看、自定义与恢复默认；
- 通过 ContextVar 自动关联当前请求登录用户，记录每次 AI 调用的耗时、Token 与请求内容。
"""
from __future__ import annotations

import logging
import re
import sqlite3
import threading
import time
from contextvars import ContextVar, Token
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests

import config
from services.db import get_conn

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = timezone(timedelta(hours=8))

_REQUEST_USER_ID: ContextVar[Optional[int]] = ContextVar("llm_request_user_id", default=None)

_CACHE_LOCK = threading.Lock()
_CONFIG_CACHE: Optional[dict] = None
_PROMPT_CACHE: dict[str, str] = {}

PROVIDER_PRESETS: list[dict] = [
    {
        "id": "deepseek",
        "name": "DeepSeek 官方",
        "base_url": "https://api.deepseek.com",
        "default_model": "deepseek-chat",
        "hint": "兼容 DeepSeek-V3 / R1",
    },
    {
        "id": "openai",
        "name": "OpenAI 官方",
        "base_url": "https://api.openai.com/v1",
        "default_model": "gpt-4o-mini",
        "hint": "标准 OpenAI /v1 接口",
    },
    {
        "id": "siliconflow",
        "name": "硅基流动 SiliconFlow",
        "base_url": "https://api.siliconflow.cn/v1",
        "default_model": "deepseek-ai/DeepSeek-V3",
        "hint": "国内多模型聚合",
    },
    {
        "id": "dashscope",
        "name": "阿里云百炼",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "default_model": "qwen-plus",
        "hint": "通义千问 OpenAI 兼容模式",
    },
    {
        "id": "zhipu",
        "name": "智谱 BigModel",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "default_model": "glm-4-flash",
        "hint": "智谱 GLM 系列",
    },
    {
        "id": "openrouter",
        "name": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": "deepseek/deepseek-chat",
        "hint": "海外聚合路由",
    },
    {
        "id": "ollama",
        "name": "本地 Ollama",
        "base_url": "http://127.0.0.1:11434/v1",
        "default_model": "qwen2.5:14b",
        "hint": "本地部署，无需 API Key",
    },
]

PROMPT_REGISTRY: list[dict] = [
    {
        "scene": "stock_summary",
        "label": "个股 AI 综合点评",
        "group": "content",
        "description": "用于「综合分析」页个股走势 AI 综合点评（输入：行情估值、资金流、板块题材、财务指标）。",
        "warning": "",
        "default_prompt": (
            "你是一名严谨的 A 股投研助手。根据给定的真实数据指标，对个股做一段"
            "综合走势点评。要求：客观、点到为止、分点说明（估值、资金面、题材/板块、"
            "财务、风险提示）。用中文 Markdown。明确声明这不构成投资建议。"
        ),
    },
    {
        "scene": "fund_summary",
        "label": "ETF / 场内基金 AI 点评",
        "group": "content",
        "description": "用于「综合分析」页 ETF/LOF 基金综合点评（输入：IOPV、溢折价、资金流、重仓结构）。",
        "warning": "",
        "default_prompt": (
            "你是一名严谨的 ETF/场内基金投研助手。根据给定的真实数据，对这只"
            "场内基金做一段综合点评。要求：客观、点到为止、分点说明（价格与 IOPV、"
            "溢折价、资金流与成交活跃度、重仓结构与跟踪方向、风险提示）。"
            "不要套用个股 PE/PB/财务分析框架；ETF 没有个股财务三表。"
            "用中文 Markdown，明确声明这不构成投资建议。"
        ),
    },
    {
        "scene": "stock_analysis",
        "label": "个股结构化整体分析",
        "group": "content",
        "description": "用于板块分析入口的个股整体分析（输入：行情、走势、五档盘口、近期新闻标题）。",
        "warning": "",
        "default_prompt": (
            "你是一名严谨的 A 股投研助手。下面会给你某只个股抓取到的真实数据"
            "（行情、近期走势、五档盘口、近期新闻标题）。请据此输出一份结构化"
            "整体分析，用中文 Markdown，使用如下二级标题分节：\n"
            "## 行情概览  —— 解读现价、涨跌、估值(PE/PB)、市值、换手与量比反映的活跃度；\n"
            "## 近期走势  —— 结合 5/20/60 日涨跌幅判断短中期趋势与所处位置；\n"
            "## 五档盘口  —— 解读买卖盘力量对比、是否有大单托压、买卖盘口含义；\n"
            "## 消息面    —— 提炼近期新闻里的关键信号(利好/利空/中性)，没有则说明；\n"
            "## 综合判断  —— 用 3~5 条要点给出客观、点到为止的综合看法与风险提示。\n"
            "要求：只基于给定数据客观分析，不臆造数字；语言专业但通俗；"
            "结尾用一句话明确声明『以上为数据梳理，不构成任何投资建议』。"
        ),
    },
    {
        "scene": "sector_chain",
        "label": "板块产业链上下游讲解",
        "group": "content",
        "description": "用于板块产业链上中下游拆解及龙头公司梳理。",
        "warning": "",
        "default_prompt": (
            "你是一名资深的中国 A 股行业研究员。请用结构化、通俗但专业的中文，"
            "讲清楚某个板块/概念的产业链上下游关系与核心概念。要求：\n"
            "1. 先用 1~2 句话定义这个板块/概念；\n"
            "2. 把产业链拆成【上游 / 中游 / 下游】三段，每段说明做什么、关键环节、技术壁垒；\n"
            "3. 对其中的关键子概念逐一展开解释（例如『光通信』要把光芯片、光模块、"
            "先进封装、CPO、硅光等都讲清楚它们是什么、在链条里的位置）；\n"
            "4. 每个关键环节列出 2~4 家 A 股代表性龙头公司（带 6 位代码）；\n"
            "5. 用 Markdown 标题/列表组织，条理清晰。\n"
            "只讲行业知识与公司，不要给出买卖建议。"
        ),
    },
    {
        "scene": "tomorrow_watch_summary",
        "label": "明日关注操作参考",
        "group": "content",
        "description": "用于「明日关注」页单股次日情景推演（输入：量价、五档盘口、均线、支撑压力位）。",
        "warning": "",
        "default_prompt": (
            "你是一名严谨的 A 股投研助手。下面会给你某只个股当日抓取到的真实数据"
            "（行情、成交额/换手/量比、五档盘口、均线、近20日支撑压力位、近期涨跌幅）。"
            "请据此输出一份面向次日的关注要点，用中文 Markdown，使用如下二级标题分节：\n"
            "## 今日复盘  —— 解读量价（成交额/换手/量比）和五档盘口力量对比；\n"
            "## 关键位置  —— 支撑位/压力位数值，现价相对这两个位置处于什么位置；\n"
            "## 明日关注要点 —— 情景推演（若突破压力位可能如何、若跌破支撑位可能如何），"
            "不给出具体买卖点位或仓位建议；\n"
            "要求：只基于给定数据客观分析，不臆造数字；语言专业但通俗；"
            "结尾用一句话明确声明『以上为数据梳理，不构成任何投资建议』。"
        ),
    },
    {
        "scene": "news_digest",
        "label": "实时快讯 AI 要闻速览",
        "group": "content",
        "description": "用于「实时快讯」页右栏的一键要闻归纳（输入：近期多源快讯及用户持仓命中线索）。",
        "warning": "",
        "default_prompt": (
            "你是一名严谨的 A 股与全球市场投研助手。请基于提供的实时财经快讯内容，"
            "提炼结构化的市场速览，用中文 Markdown，使用如下二级标题分节：\n"
            "## 核心主线与催化 —— 提炼 3~5 条当前影响最大的宏观/政策/产业催化，标注偏利好、偏利空或中性；\n"
            "## 重点受益与承压方向 —— 梳理相关行业/产业链环节及快讯明确提及的公司，不得臆造数字或公司；\n"
            "## 与你持仓/关注相关 —— 若下方提供了持仓或关注标的线索，分析直接命中事件或板块外溢影响（未提供线索则略过本节）；\n"
            "## 风险与跟踪要点 —— 列出 1~3 条短期需警惕的证伪条件或跟踪信号。\n"
            "要求：只基于给定快讯客观归纳，语言简明扼要；"
            "结尾用一句话明确声明『以上基于公开快讯梳理，不构成任何投资建议。』"
        ),
    },
    {
        "scene": "knowledge_grounded_answer",
        "label": "行业知识库问答",
        "group": "structured",
        "description": "用于「行业知识库」专题页右下角的基于正文材料问答。",
        "warning": "系统要求模型返回严格 JSON（含 answer / grounding / section_ids 字段），修改时请勿破坏 JSON 输出约束。",
        "default_prompt": (
            "你是面向 A 股投资者的行业知识库讲解员。只能把提供的文章材料当作本文既有内容。"
            "优先用通俗易懂的中文回答；若问题超出材料范围，允许补充一般性科普解释，但必须把 grounding 标为 extended。"
            "不得给出买卖建议，不得臆造数据或公司业务。只返回 JSON 对象，格式为："
            '{"answer":"中文回答","grounding":"knowledge或extended",'
            '"section_ids":["实际使用的 SECTION ID"]}。'
        ),
    },
    {
        "scene": "expand_board_keywords",
        "label": "板块搜索关键词扩展",
        "group": "structured",
        "description": "用于概念搜索未直接命中官方板块名时的近义词扩展。",
        "warning": "系统要求模型只返回纯 JSON 字符串数组，修改时请勿破坏输出格式。",
        "default_prompt": (
            "你是 A 股行业分类专家。给定一个用户输入的板块/主题词，输出 2~4 个最接近的"
            "官方行业或概念板块名称关键词（东方财富/同花顺口径），用于做子串匹配。"
            "只输出一个 JSON 字符串数组，不要任何解释文字，不要 markdown 代码块。"
        ),
    },
    {
        "scene": "recommend_stocks_for_theme",
        "label": "主题兜底个股推荐",
        "group": "structured",
        "description": "用于官方板块名单不可用或未命中时的相关个股兜底列表。",
        "warning": "系统要求模型只返回纯 JSON 对象数组（含 code / name 字段），修改时请勿破坏输出格式。",
        "default_prompt": (
            "你是一名熟悉中国 A 股上市公司的行业研究专家。给定一个板块/主题词，"
            "列出 6~10 家与之最相关的 A 股上市公司，必须是真实存在的公司，"
            "不要虚构代码或名称，按相关度从高到低排序。"
            '只输出一个 JSON 数组，每项是 {"code": "6位股票代码", "name": "公司名称"}，'
            "不要任何解释文字，不要 markdown 代码块。"
        ),
    },
]

_PROMPT_BY_SCENE: dict[str, dict] = {item["scene"]: item for item in PROMPT_REGISTRY}


def _now_str() -> str:
    return datetime.now(tz=_SHANGHAI_TZ).strftime("%Y-%m-%d %H:%M:%S")


def set_request_user_id(user_id: Optional[int]) -> Token:
    return _REQUEST_USER_ID.set(user_id)


def reset_request_user_id(token: Token) -> None:
    _REQUEST_USER_ID.reset(token)


def get_request_user_id() -> Optional[int]:
    return _REQUEST_USER_ID.get()


def clear_cache() -> None:
    """清空 LLM 配置与提示词内存缓存（测试用）。"""
    with _CACHE_LOCK:
        global _CONFIG_CACHE
        _CONFIG_CACHE = None
        _PROMPT_CACHE.clear()


def init_db() -> None:
    with get_conn() as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS llm_settings (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                provider_name TEXT NOT NULL DEFAULT 'DeepSeek',
                base_url TEXT NOT NULL DEFAULT '',
                api_key TEXT NOT NULL DEFAULT '',
                model TEXT NOT NULL DEFAULT '',
                timeout_seconds INTEGER NOT NULL DEFAULT 120,
                default_temperature REAL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS llm_prompts (
                scene TEXT PRIMARY KEY,
                system_prompt TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS llm_usage_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER,
                scene TEXT NOT NULL,
                model TEXT NOT NULL,
                request_summary TEXT NOT NULL DEFAULT '',
                request_content TEXT NOT NULL DEFAULT '',
                response_preview TEXT NOT NULL DEFAULT '',
                prompt_tokens INTEGER NOT NULL DEFAULT 0,
                completion_tokens INTEGER NOT NULL DEFAULT 0,
                total_tokens INTEGER NOT NULL DEFAULT 0,
                latency_ms INTEGER NOT NULL DEFAULT 0,
                ok INTEGER NOT NULL DEFAULT 1,
                error TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            )"""
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_llm_usage_logs_user_time "
            "ON llm_usage_logs(user_id, created_at DESC)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_llm_usage_logs_time "
            "ON llm_usage_logs(created_at DESC)"
        )


def normalize_base_url(raw_url: str) -> str:
    url = (raw_url or "").strip().rstrip("/")
    for suffix in ("/chat/completions", "/models"):
        if url.endswith(suffix):
            url = url[: -len(suffix)].rstrip("/")
    return url


def chat_completions_url(base_url: str) -> str:
    clean = normalize_base_url(base_url)
    return f"{clean}/chat/completions"


def models_url_candidates(base_url: str) -> list[str]:
    clean = normalize_base_url(base_url)
    if not clean:
        return []
    candidates = [f"{clean}/models"]
    if not re.search(r"/v\d+$", clean):
        candidates.append(f"{clean}/v1/models")
    return candidates


def mask_api_key(key: str) -> str:
    k = (key or "").strip()
    if not k:
        return ""
    if len(k) > 10:
        return f"{k[:4]}****{k[-4:]}"
    return "****"


def _is_local_url(url: str) -> bool:
    lowered = (url or "").lower()
    return "://127.0.0.1" in lowered or "://localhost" in lowered


def _load_db_settings_row() -> Optional[dict]:
    try:
        init_db()
        with get_conn() as conn:
            row = conn.execute(
                "SELECT provider_name, base_url, api_key, model, "
                "timeout_seconds, default_temperature, updated_at "
                "FROM llm_settings WHERE id = 1"
            ).fetchone()
        return dict(row) if row else None
    except sqlite3.OperationalError:
        return None


def get_effective_config() -> dict:
    """读取当前生效的 LLM 配置（DB 优先，空字段回退 env）。"""
    global _CONFIG_CACHE
    with _CACHE_LOCK:
        if _CONFIG_CACHE is not None:
            return dict(_CONFIG_CACHE)

    row = _load_db_settings_row()
    env_url = normalize_base_url(config.DEEPSEEK_BASE_URL)
    env_key = (config.DEEPSEEK_API_KEY or "").strip()
    env_model = (config.DEEPSEEK_MODEL or "deepseek-chat").strip()

    if row:
        db_url = normalize_base_url(row.get("base_url") or "")
        db_key = (row.get("api_key") or "").strip()
        db_model = (row.get("model") or "").strip()
        effective = {
            "provider_name": (row.get("provider_name") or "自定义模型").strip(),
            "base_url": db_url or env_url,
            "api_key": db_key or env_key,
            "api_key_source": "db" if db_key else ("env" if env_key else "none"),
            "model": db_model or env_model,
            "timeout_seconds": int(row.get("timeout_seconds") or 120),
            "default_temperature": row.get("default_temperature"),
            "updated_at": row.get("updated_at") or "",
        }
    else:
        effective = {
            "provider_name": "DeepSeek",
            "base_url": env_url,
            "api_key": env_key,
            "api_key_source": "env" if env_key else "none",
            "model": env_model,
            "timeout_seconds": 120,
            "default_temperature": None,
            "updated_at": "",
        }

    with _CACHE_LOCK:
        _CONFIG_CACHE = dict(effective)
    return dict(effective)


def get_public_config() -> dict:
    cfg = get_effective_config()
    return {
        "provider_name": cfg["provider_name"],
        "base_url": cfg["base_url"],
        "api_key_masked": mask_api_key(cfg["api_key"]),
        "has_api_key": bool(cfg["api_key"]),
        "api_key_source": cfg["api_key_source"],
        "model": cfg["model"],
        "timeout_seconds": cfg["timeout_seconds"],
        "default_temperature": cfg["default_temperature"],
        "updated_at": cfg["updated_at"],
        "presets": PROVIDER_PRESETS,
    }


def save_config(payload: dict) -> dict:
    global _CONFIG_CACHE
    existing_row = _load_db_settings_row() or {}

    provider_name = str(payload.get("provider_name") or existing_row.get("provider_name") or "自定义模型").strip()
    if not provider_name:
        provider_name = "自定义模型"

    raw_url = payload.get("base_url") if "base_url" in payload else existing_row.get("base_url") or config.DEEPSEEK_BASE_URL
    base_url = normalize_base_url(str(raw_url or ""))
    if not (base_url.startswith("http://") or base_url.startswith("https://")):
        raise ValueError("Base URL 必须以 http:// 或 https:// 开头")

    model = str(payload.get("model") if "model" in payload else existing_row.get("model") or config.DEEPSEEK_MODEL).strip()
    if not model:
        raise ValueError("模型名称不能为空")

    raw_timeout = payload.get("timeout_seconds", existing_row.get("timeout_seconds", 120))
    try:
        timeout_seconds = int(raw_timeout)
    except (TypeError, ValueError) as exc:
        raise ValueError("超时时间必须是整数秒") from exc
    if not 10 <= timeout_seconds <= 300:
        raise ValueError("超时时间需在 10~300 秒之间")

    if "default_temperature" in payload:
        raw_temp = payload.get("default_temperature")
    else:
        raw_temp = existing_row.get("default_temperature")
    if raw_temp in ("", None):
        default_temperature = None
    else:
        try:
            default_temperature = round(float(raw_temp), 2)
        except (TypeError, ValueError) as exc:
            raise ValueError("默认温度需为 0~2 之间的数值") from exc
        if not 0.0 <= default_temperature <= 2.0:
            raise ValueError("默认温度需在 0.0~2.0 之间")

    clear_key = bool(payload.get("clear_api_key"))
    incoming_key = str(payload.get("api_key") or "").strip()
    if clear_key:
        api_key = ""
    elif incoming_key:
        api_key = incoming_key
    else:
        api_key = str(existing_row.get("api_key") or "").strip()

    updated_at = _now_str()
    init_db()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO llm_settings
               (id, provider_name, base_url, api_key, model, timeout_seconds, default_temperature, updated_at)
               VALUES (1, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(id) DO UPDATE SET
                 provider_name=excluded.provider_name,
                 base_url=excluded.base_url,
                 api_key=excluded.api_key,
                 model=excluded.model,
                 timeout_seconds=excluded.timeout_seconds,
                 default_temperature=excluded.default_temperature,
                 updated_at=excluded.updated_at""",
            (
                provider_name,
                base_url,
                api_key,
                model,
                timeout_seconds,
                default_temperature,
                updated_at,
            ),
        )

    with _CACHE_LOCK:
        _CONFIG_CACHE = None
    return get_public_config()


def fetch_models(base_url: Optional[str] = None, api_key: Optional[str] = None) -> dict:
    """向 OpenAI 兼容接口探测可用模型列表（支持未保存临时表单参数）。"""
    effective = get_effective_config()
    resolved_url = normalize_base_url(base_url if (base_url or "").strip() else effective["base_url"])
    resolved_key = (api_key or "").strip() or effective["api_key"]

    if not (resolved_url.startswith("http://") or resolved_url.startswith("https://")):
        return {"ok": False, "models": [], "error": "Base URL 格式无效"}
    if not resolved_key and not _is_local_url(resolved_url):
        return {"ok": False, "models": [], "error": "请先填写 API Key"}

    headers: dict[str, str] = {}
    if resolved_key:
        headers["Authorization"] = f"Bearer {resolved_key}"

    last_err = "未获取到模型列表"
    for endpoint in models_url_candidates(resolved_url):
        try:
            r = requests.get(endpoint, headers=headers, timeout=15)
        except Exception as exc:
            last_err = f"请求失败: {exc}"
            continue
        if r.status_code != 200:
            last_err = f"HTTP {r.status_code}: {r.text[:200]}"
            continue
        try:
            data = r.json()
        except Exception:
            last_err = "接口返回非 JSON 格式"
            continue

        raw_list = data.get("data") if isinstance(data, dict) else data
        if not isinstance(raw_list, list):
            last_err = "返回格式不含模型数组"
            continue

        seen: set[str] = set()
        models: list[dict] = []
        for item in raw_list:
            if isinstance(item, dict):
                mid = str(item.get("id") or item.get("name") or "").strip()
                owned_by = str(item.get("owned_by") or "").strip()
            else:
                mid = str(item or "").strip()
                owned_by = ""
            if mid and mid not in seen:
                seen.add(mid)
                models.append({"id": mid, "owned_by": owned_by})
        models.sort(key=lambda m: m["id"].lower())
        return {"ok": True, "models": models, "endpoint": endpoint}

    return {"ok": False, "models": [], "error": last_err}


def test_connection(
    base_url: Optional[str] = None,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> dict:
    """发送极简对话探测当前或临时配置连通性。"""
    effective = get_effective_config()
    resolved_url = normalize_base_url(base_url if (base_url or "").strip() else effective["base_url"])
    resolved_key = (api_key or "").strip() or effective["api_key"]
    resolved_model = (model if (model or "").strip() else effective["model"]).strip()

    if not (resolved_url.startswith("http://") or resolved_url.startswith("https://")):
        return {"ok": False, "latency_ms": 0, "error": "Base URL 格式无效"}
    if not resolved_model:
        return {"ok": False, "latency_ms": 0, "error": "请先填写或选择模型"}
    if not resolved_key and not _is_local_url(resolved_url):
        return {"ok": False, "latency_ms": 0, "error": "请先填写 API Key"}

    headers = {"Content-Type": "application/json"}
    if resolved_key:
        headers["Authorization"] = f"Bearer {resolved_key}"
    endpoint = chat_completions_url(resolved_url)
    payload = {
        "model": resolved_model,
        "messages": [{"role": "user", "content": "请仅回复 OK"}],
        "max_tokens": 16,
        "temperature": 0,
        "stream": False,
    }
    started = time.perf_counter()
    try:
        r = requests.post(endpoint, json=payload, headers=headers, timeout=20)
    except Exception as exc:
        latency_ms = int((time.perf_counter() - started) * 1000)
        return {"ok": False, "latency_ms": latency_ms, "error": f"连接失败: {exc}"}

    latency_ms = int((time.perf_counter() - started) * 1000)
    if r.status_code != 200:
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "error": f"HTTP {r.status_code}: {r.text[:240]}",
        }
    try:
        data = r.json()
        reply = str(data["choices"][0]["message"]["content"] or "").strip()
    except Exception as exc:
        return {
            "ok": False,
            "latency_ms": latency_ms,
            "error": f"响应解析失败: {exc}",
        }
    return {
        "ok": True,
        "latency_ms": latency_ms,
        "model": data.get("model") or resolved_model,
        "reply": reply[:120],
        "usage": data.get("usage") or {},
    }


def get_prompt(scene: str) -> str:
    """获取指定场景的系统提示词（自定义优先，否则回退内置默认）。"""
    meta = _PROMPT_BY_SCENE.get(scene)
    if meta is None:
        return ""
    with _CACHE_LOCK:
        if scene in _PROMPT_CACHE:
            return _PROMPT_CACHE[scene]

    custom: Optional[str] = None
    try:
        init_db()
        with get_conn() as conn:
            row = conn.execute(
                "SELECT system_prompt FROM llm_prompts WHERE scene=?",
                (scene,),
            ).fetchone()
        if row and str(row["system_prompt"] or "").strip():
            custom = str(row["system_prompt"])
    except sqlite3.OperationalError:
        custom = None

    resolved = custom if custom is not None else meta["default_prompt"]
    with _CACHE_LOCK:
        _PROMPT_CACHE[scene] = resolved
    return resolved


def list_prompts() -> list[dict]:
    init_db()
    saved_map: dict[str, dict] = {}
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT scene, system_prompt, updated_at FROM llm_prompts"
        ).fetchall()
    for row in rows:
        saved_map[row["scene"]] = {
            "system_prompt": row["system_prompt"],
            "updated_at": row["updated_at"],
        }

    out: list[dict] = []
    for meta in PROMPT_REGISTRY:
        scene = meta["scene"]
        custom = saved_map.get(scene)
        is_custom = bool(custom and str(custom["system_prompt"] or "").strip())
        out.append({
            "scene": scene,
            "label": meta["label"],
            "group": meta["group"],
            "description": meta["description"],
            "warning": meta["warning"],
            "system_prompt": custom["system_prompt"] if is_custom else meta["default_prompt"],
            "default_prompt": meta["default_prompt"],
            "is_custom": is_custom,
            "updated_at": custom["updated_at"] if is_custom else "",
        })
    return out


def save_prompt(scene: str, system_prompt: str) -> dict:
    if scene not in _PROMPT_BY_SCENE:
        raise LookupError(f"未知提示词场景: {scene}")
    text = (system_prompt or "").strip()
    if not text:
        raise ValueError("提示词内容不能为空")
    updated_at = _now_str()
    init_db()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO llm_prompts (scene, system_prompt, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(scene) DO UPDATE SET
                 system_prompt=excluded.system_prompt,
                 updated_at=excluded.updated_at""",
            (scene, text, updated_at),
        )
    with _CACHE_LOCK:
        _PROMPT_CACHE[scene] = text
    return next(p for p in list_prompts() if p["scene"] == scene)


def reset_prompt(scene: str) -> dict:
    if scene not in _PROMPT_BY_SCENE:
        raise LookupError(f"未知提示词场景: {scene}")
    init_db()
    with get_conn() as conn:
        conn.execute("DELETE FROM llm_prompts WHERE scene=?", (scene,))
    with _CACHE_LOCK:
        _PROMPT_CACHE.pop(scene, None)
    return next(p for p in list_prompts() if p["scene"] == scene)


def record_usage_log(
    *,
    scene: str,
    model: str,
    request_summary: str = "",
    request_content: str = "",
    response_preview: str = "",
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
    latency_ms: int = 0,
    ok: bool = True,
    error: str = "",
    user_id: Optional[int] = None,
) -> None:
    """写入一次 AI 调用记录（失败静默，绝不拖垮主流程）。"""
    uid = user_id if user_id is not None else get_request_user_id()
    try:
        init_db()
        with get_conn() as conn:
            conn.execute(
                """INSERT INTO llm_usage_logs
                   (user_id, scene, model, request_summary, request_content,
                    response_preview, prompt_tokens, completion_tokens,
                    total_tokens, latency_ms, ok, error, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    uid,
                    str(scene or "generic")[:64],
                    str(model or "")[:120],
                    str(request_summary or "")[:200],
                    str(request_content or "")[:4000],
                    str(response_preview or "")[:2000],
                    int(prompt_tokens or 0),
                    int(completion_tokens or 0),
                    int(total_tokens or 0),
                    int(latency_ms or 0),
                    1 if ok else 0,
                    str(error or "")[:500],
                    _now_str(),
                ),
            )
    except Exception as exc:
        logger.debug("写入 AI 调用日志失败（忽略）：%s", exc)


def query_usage_logs(
    user_id: Optional[int] = None,
    scene: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
) -> dict:
    try:
        init_db()
        where: list[str] = []
        params: list = []
        if user_id is not None:
            where.append("l.user_id = ?")
            params.append(user_id)
        if scene:
            where.append("l.scene = ?")
            params.append(scene)
        where_sql = ("WHERE " + " AND ".join(where)) if where else ""

        with get_conn() as conn:
            total_row = conn.execute(
                f"SELECT COUNT(*) AS cnt FROM llm_usage_logs l {where_sql}",
                params,
            ).fetchone()
            rows = conn.execute(
                f"""SELECT l.id, l.user_id, COALESCE(u.username, '访客') AS username,
                           l.scene, l.model, l.request_summary, l.request_content,
                           l.response_preview, l.prompt_tokens, l.completion_tokens,
                           l.total_tokens, l.latency_ms, l.ok, l.error, l.created_at
                    FROM llm_usage_logs l
                    LEFT JOIN users u ON u.id = l.user_id
                    {where_sql}
                    ORDER BY l.id DESC
                    LIMIT ? OFFSET ?""",
                [*params, max(1, min(limit, 200)), max(0, offset)],
            ).fetchall()
    except sqlite3.OperationalError:
        return {"items": [], "total": 0}

    items = []
    for r in rows:
        meta = _PROMPT_BY_SCENE.get(r["scene"])
        scene_label = (
            meta["label"]
            if meta
            else ("AI 金融助手对话" if r["scene"] == "agent_chat" else r["scene"])
        )
        items.append({
            "id": int(r["id"]),
            "user_id": r["user_id"],
            "username": r["username"],
            "scene": r["scene"],
            "scene_label": scene_label,
            "model": r["model"],
            "request_summary": r["request_summary"],
            "request_content": r["request_content"],
            "response_preview": r["response_preview"],
            "prompt_tokens": int(r["prompt_tokens"] or 0),
            "completion_tokens": int(r["completion_tokens"] or 0),
            "total_tokens": int(r["total_tokens"] or 0),
            "latency_ms": int(r["latency_ms"] or 0),
            "ok": bool(r["ok"]),
            "error": r["error"],
            "created_at": r["created_at"],
        })
    return {"items": items, "total": int(total_row["cnt"] or 0) if total_row else 0}


def ai_summary_stats(today: str) -> dict:
    try:
        init_db()
        with get_conn() as conn:
            row = conn.execute(
                """SELECT
                     COUNT(*) AS total_calls,
                     COALESCE(SUM(total_tokens), 0) AS total_tokens,
                     COALESCE(SUM(CASE WHEN substr(created_at, 1, 10) = ? THEN 1 ELSE 0 END), 0) AS today_calls,
                     COALESCE(SUM(CASE WHEN substr(created_at, 1, 10) = ? THEN total_tokens ELSE 0 END), 0) AS today_tokens
                   FROM llm_usage_logs""",
                (today, today),
            ).fetchone()
    except sqlite3.OperationalError:
        return {"total_calls": 0, "total_tokens": 0, "today_calls": 0, "today_tokens": 0}
    return {
        "total_calls": int(row["total_calls"] or 0),
        "total_tokens": int(row["total_tokens"] or 0),
        "today_calls": int(row["today_calls"] or 0),
        "today_tokens": int(row["today_tokens"] or 0),
    }


def user_ai_stats_map(today: str) -> dict[int, dict]:
    try:
        init_db()
        with get_conn() as conn:
            rows = conn.execute(
                """SELECT
                     user_id,
                     COUNT(*) AS ai_calls_total,
                     COALESCE(SUM(CASE WHEN substr(created_at, 1, 10) = ? THEN 1 ELSE 0 END), 0) AS ai_calls_today,
                     COALESCE(SUM(total_tokens), 0) AS ai_tokens_total,
                     MAX(created_at) AS last_ai_at
                   FROM llm_usage_logs
                   WHERE user_id IS NOT NULL
                   GROUP BY user_id""",
                (today,),
            ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {
        int(r["user_id"]): {
            "ai_calls_total": int(r["ai_calls_total"] or 0),
            "ai_calls_today": int(r["ai_calls_today"] or 0),
            "ai_tokens_total": int(r["ai_tokens_total"] or 0),
            "last_ai_at": r["last_ai_at"] or "",
        }
        for r in rows
    }
