"""通用大模型客户端（OpenAI 兼容 /chat/completions 接口）— 产业链、个股点评、问答与快讯速览。

配置与提示词由 services/llm_config.py 统一管理（支持后台热更新，无 DB 配置时回退 .env），
仅用 requests，无额外依赖。
"""
from __future__ import annotations

import json
import re
import time

import requests

from services import llm_config


class DeepSeekError(Exception):
    pass


def _chat(
    system: str,
    user: str,
    temperature: float = 0.4,
    max_tokens: int = 2400,
    *,
    scene: str = "generic",
    request_summary: str = "",
) -> str:
    cfg = llm_config.get_effective_config()
    api_key = (cfg.get("api_key") or "").strip()
    base_url = cfg.get("base_url") or "https://api.deepseek.com"
    model = cfg.get("model") or "deepseek-chat"
    timeout_sec = int(cfg.get("timeout_seconds") or 120)
    eff_temp = (
        float(cfg["default_temperature"])
        if cfg.get("default_temperature") is not None
        else temperature
    )

    is_local = "://127.0.0.1" in base_url.lower() or "://localhost" in base_url.lower()
    if not api_key and not is_local:
        raise DeepSeekError("未配置大模型 API Key")

    url = llm_config.chat_completions_url(base_url)
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": eff_temp,
        "max_tokens": max_tokens,
        "stream": False,
    }

    started = time.perf_counter()
    try:
        r = requests.post(url, json=payload, headers=headers, timeout=timeout_sec)
    except Exception as e:
        latency_ms = int((time.perf_counter() - started) * 1000)
        err_msg = f"模型请求失败: {e}"
        llm_config.record_usage_log(
            scene=scene,
            model=model,
            request_summary=request_summary,
            request_content=user,
            latency_ms=latency_ms,
            ok=False,
            error=err_msg,
        )
        raise DeepSeekError(err_msg) from e

    latency_ms = int((time.perf_counter() - started) * 1000)
    if r.status_code != 200:
        err_msg = f"模型 HTTP {r.status_code}: {r.text[:200]}"
        llm_config.record_usage_log(
            scene=scene,
            model=model,
            request_summary=request_summary,
            request_content=user,
            latency_ms=latency_ms,
            ok=False,
            error=err_msg,
        )
        raise DeepSeekError(err_msg)

    data = r.json()
    try:
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        err_msg = f"模型返回异常: {str(data)[:200]}"
        llm_config.record_usage_log(
            scene=scene,
            model=model,
            request_summary=request_summary,
            request_content=user,
            latency_ms=latency_ms,
            ok=False,
            error=err_msg,
        )
        raise DeepSeekError(err_msg) from exc

    usage = data.get("usage") or {}
    llm_config.record_usage_log(
        scene=scene,
        model=str(data.get("model") or model),
        request_summary=request_summary,
        request_content=user,
        response_preview=str(content or ""),
        prompt_tokens=int(usage.get("prompt_tokens") or 0),
        completion_tokens=int(usage.get("completion_tokens") or 0),
        total_tokens=int(usage.get("total_tokens") or 0),
        latency_ms=latency_ms,
        ok=True,
    )
    return content


def sector_chain(name: str, real_data_hint: str = "") -> str:
    """生成板块/概念的产业链上下游讲解（Markdown）。"""
    system = llm_config.get_prompt("sector_chain")
    user = f"请讲清楚 A 股『{name}』这个板块/概念的完整产业链上下游关系及代表龙头企业。"
    if real_data_hint:
        user += f"\n\n参考：当前该板块相关的真实成分股/龙头数据如下，可在讲解中印证：\n{real_data_hint}"
    return _chat(system, user, scene="sector_chain", request_summary=f"板块产业链：{name}")


def stock_analysis(name: str, code: str, facts: str) -> str:
    """基于真实数据，对个股做一份结构化整体分析（Markdown）。"""
    system = llm_config.get_prompt("stock_analysis")
    user = (
        f"股票：{name}（{code}）。以下是抓取到的真实数据，请按要求做整体分析：\n\n{facts}"
    )
    return _chat(
        system,
        user,
        max_tokens=2200,
        scene="stock_analysis",
        request_summary=f"个股整体分析：{name}({code})",
    )


def stock_summary(name: str, code: str, facts: str) -> str:
    """基于真实指标生成个股走势 AI 综合点评（Markdown）。"""
    system = llm_config.get_prompt("stock_summary")
    user = f"股票：{name}（{code}）。以下是抓取到的真实数据指标，请综合点评其走势：\n\n{facts}"
    return _chat(
        system,
        user,
        max_tokens=1600,
        scene="stock_summary",
        request_summary=f"个股综合点评：{name}({code})",
    )


def fund_summary(name: str, code: str, facts: str) -> str:
    """基于真实指标生成 ETF/场内基金走势 AI 综合点评（Markdown）。"""
    system = llm_config.get_prompt("fund_summary")
    user = (
        f"场内基金：{name}（{code}）。以下是抓取到的真实数据指标，"
        f"请综合点评其走势：\n\n{facts}"
    )
    return _chat(
        system,
        user,
        max_tokens=1600,
        scene="fund_summary",
        request_summary=f"基金点评：{name}({code})",
    )


def expand_board_keywords(query: str) -> list[str]:
    """把用户输入的板块/主题词扩展成若干个可能匹配官方行业/概念板块名称的关键词。"""
    system = llm_config.get_prompt("expand_board_keywords")
    user = f"用户输入：{query}"
    text = _chat(
        system,
        user,
        temperature=0.2,
        max_tokens=200,
        scene="expand_board_keywords",
        request_summary=f"板块词扩展：{query}",
    )
    cleaned = text.strip().strip("`").strip()
    if cleaned.lower().startswith("json"):
        cleaned = cleaned[4:].strip()
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError:
        return []
    if not isinstance(result, list):
        return []
    return [str(x).strip() for x in result if str(x).strip()][:4]


def tomorrow_watch_summary(name: str, code: str, facts: str) -> str:
    """基于真实数据生成"明日关注"操作参考（Markdown）。"""
    system = llm_config.get_prompt("tomorrow_watch_summary")
    user = f"股票：{name}（{code}）。以下是抓取到的真实数据，请按要求生成明日关注要点：\n\n{facts}"
    return _chat(
        system,
        user,
        max_tokens=1800,
        scene="tomorrow_watch_summary",
        request_summary=f"明日关注：{name}({code})",
    )


def knowledge_grounded_answer(topic: str, question: str, context: str) -> dict:
    """Answer from industry knowledge context and return machine-verifiable section IDs."""
    system = llm_config.get_prompt("knowledge_grounded_answer")
    user = f"行业专题：{topic}\n问题：{question}\n\n文章材料：\n{context}"
    raw = _chat(
        system,
        user,
        temperature=0.2,
        max_tokens=1400,
        scene="knowledge_grounded_answer",
        request_summary=f"知识库问答({topic})：{question[:60]}",
    ).strip()
    cleaned = raw.strip("`").strip()
    if cleaned.lower().startswith("json"):
        cleaned = cleaned[4:].strip()
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise DeepSeekError("DeepSeek 未返回有效的知识库 JSON") from exc
    if not isinstance(result, dict):
        raise DeepSeekError("DeepSeek 知识库回答格式异常")
    return result


def recommend_stocks_for_theme(query: str) -> list[dict]:
    """板块搜索的最后一层兜底：让大模型推荐与主题相关的 A 股代码。"""
    system = llm_config.get_prompt("recommend_stocks_for_theme")
    user = f"主题：{query}"
    text = _chat(
        system,
        user,
        temperature=0.3,
        max_tokens=600,
        scene="recommend_stocks_for_theme",
        request_summary=f"主题个股推荐：{query}",
    )
    cleaned = text.strip().strip("`").strip()
    if cleaned.lower().startswith("json"):
        cleaned = cleaned[4:].strip()
    try:
        result = json.loads(cleaned)
    except json.JSONDecodeError:
        return []
    if not isinstance(result, list):
        return []
    out = []
    for item in result[:10]:
        if not isinstance(item, dict):
            continue
        code = re.sub(r"\D", "", str(item.get("code", "")))[:6]
        name = str(item.get("name", "")).strip()
        if len(code) == 6 and name:
            out.append({"code": code, "name": name})
    return out


def news_digest(news_lines: str, focus_hint: str = "") -> str:
    """基于实时财经快讯提炼结构化市场主线、催化方向与风险跟踪要点（Markdown）。"""
    system = llm_config.get_prompt("news_digest")
    user = f"以下是最新财经快讯：\n\n{news_lines}"
    if focus_hint:
        user += f"\n\n用户当前持仓/关注命中线索：\n{focus_hint}"
    return _chat(
        system,
        user,
        temperature=0.3,
        max_tokens=1600,
        scene="news_digest",
        request_summary="快讯 AI 要闻速览",
    )
