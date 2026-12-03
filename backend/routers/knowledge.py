"""Knowledge v3 snapshots and article-grounded Q&A endpoints."""
from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from cache import ttl_cache
from config import TTL_AI, TTL_BOARD
from routers.admin import require_admin
from services import astock, knowledge
from services.deepseek import DeepSeekError, knowledge_grounded_answer

router = APIRouter(prefix="/api/knowledge", tags=["knowledge"])


class KnowledgeQuestion(BaseModel):
    question: str = Field(min_length=2, max_length=500)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _comparison_rows(comparison: dict) -> list[dict]:
    rows = comparison.get("top", []) + comparison.get("bottom", [])
    unique = []
    seen = set()
    for row in rows:
        key = row.get("code") or row.get("name")
        if key and key not in seen:
            seen.add(key)
            unique.append(row)
    return unique


def _match_row(rows: list[dict], keyword: str) -> dict | None:
    if not keyword:
        return None
    for row in rows:
        name = str(row.get("name", ""))
        if keyword == name or keyword in name or name in keyword:
            return row
    return None


def _board_payload(row: dict) -> dict:
    return {
        "name": row.get("name", ""),
        "code": row.get("code", ""),
        "change_pct": row.get("change_pct"),
        "change_5d_pct": row.get("change_5d_pct"),
        "up_count": row.get("up_count"),
        "down_count": row.get("down_count"),
        "leader": row.get("leader", ""),
        "source": "东方财富行业板块",
    }


def _resolve_industry(topic: dict) -> tuple[dict | None, list[str]]:
    board = topic.get("board") or {}
    code = str(board.get("code") or "").strip()
    name = str(board.get("name") or "").strip()

    industry = None
    by_code: dict[str, dict] = {}
    if code:
        by_code = astock.eastmoney_board_quotes([code])
        if code in by_code:
            industry = _board_payload(by_code[code])

    ranked_failed = False
    if industry is None and name:
        try:
            ranked = _comparison_rows(astock.industry_comparison(top_n=100))
            matched = _match_row(ranked, name)
            if matched:
                industry = _board_payload(matched)
        except Exception:
            ranked_failed = True

    warnings: list[str] = []
    if industry is None:
        warnings.append("行业板块数据暂不可用" if ranked_failed and not by_code else "暂未匹配到对应行业板块")
    return industry, warnings


def _quote_payload(code: str, quote: dict) -> dict:
    return {
        "code": code,
        "name": quote.get("name", code),
        "price": quote.get("price"),
        "change_pct": quote.get("change_pct"),
        "pe_ttm": quote.get("pe_ttm"),
        "mcap_yi": quote.get("mcap_yi"),
        "amount_wan": quote.get("amount_wan"),
        "quote_time": quote.get("quote_time", ""),
        "source": "腾讯财经",
    }


@router.get("/{slug}/snapshot")
@ttl_cache(TTL_BOARD)
def snapshot(slug: str, _: str = Depends(require_admin)):
    try:
        topic = knowledge.load_topic(slug)
    except knowledge.KnowledgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail="未找到该知识专题") from exc

    try:
        industry, warnings = _resolve_industry(topic)
    except Exception:
        industry, warnings = None, ["行业板块数据暂不可用"]

    companies = []
    codes = list(dict.fromkeys(
        str(company.get("code", "")) for company in topic.get("companies", []) if company.get("code")
    ))
    if codes:
        try:
            quotes = astock.tencent_quote(codes)
            companies = [_quote_payload(code, quotes[code]) for code in codes if code in quotes]
            if len(companies) != len(codes):
                warnings.append("部分龙头公司行情暂不可用")
        except Exception:
            warnings.append("龙头公司行情暂不可用")

    return {
        "ok": True,
        "slug": slug,
        "as_of": _now(),
        "industry": industry,
        "companies": companies,
        "warnings": warnings,
    }


@router.post("/{slug}/ask")
@ttl_cache(TTL_AI)
def ask(slug: str, req: KnowledgeQuestion, _: str = Depends(require_admin)):
    try:
        topic = knowledge.load_topic(slug)
    except knowledge.KnowledgeNotFoundError as exc:
        raise HTTPException(status_code=404, detail="未找到该知识专题") from exc
    question = req.question.strip()
    if len(question) < 2:
        raise HTTPException(status_code=422, detail="问题至少需要 2 个字符")
    context, section_ids = knowledge.grounding_context(topic, question)
    try:
        raw = knowledge_grounded_answer(topic["title"], question, context)
        answer = knowledge.validate_answer(raw, topic, section_ids)
    except (DeepSeekError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "generated_at": _now()}
    return {"ok": True, **answer, "generated_at": _now()}
