"""Knowledge v3 content loader and grounded Q&A helpers."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
TOPICS_ROOT = REPO_ROOT / "knowledge" / "topics"
SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")


class KnowledgeNotFoundError(LookupError):
    pass


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _parse_article(raw_text: str) -> tuple[str, list[dict]]:
    text = raw_text.replace("\r\n", "\n").strip()
    in_fence = False
    fence_marker = ""
    lead_lines: list[str] = []
    sections: list[dict[str, str]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    def flush() -> None:
        if current_title is None:
            return
        body = "\n".join(current_lines).strip()
        if body:
            sections.append({
                "id": f"sec-{len(sections) + 1}",
                "title": current_title,
                "body": body,
            })

    for line in text.split("\n"):
        fence_match = FENCE_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
        elif not in_fence:
            heading_match = H2_RE.match(line)
            if heading_match:
                flush()
                current_title = heading_match.group(1).strip()
                current_lines = []
                continue
        if current_title is None:
            lead_lines.append(line)
        else:
            current_lines.append(line)

    flush()
    return "\n".join(lead_lines).strip(), sections


def _aggregate_companies(chain: list[dict]) -> list[dict]:
    by_code: dict[str, dict[str, Any]] = {}
    for stage in chain:
        stage_label = str(stage.get("stage", "")).strip()
        for node in stage.get("nodes") or []:
            node_id = str(node.get("id", "")).strip()
            node_name = str(node.get("name", "")).strip()
            for leader in node.get("leaders") or []:
                code = str(leader.get("code", "")).strip()
                if not code:
                    continue
                existing = by_code.get(code)
                if existing is None:
                    by_code[code] = {
                        "code": code,
                        "name": str(leader.get("name", "")).strip(),
                        "highlight": str(leader.get("highlight", "")).strip(),
                        "stage_names": [stage_label] if stage_label else [],
                        "node_names": [node_name] if node_name else [],
                        "node_ids": [node_id] if node_id else [],
                    }
                else:
                    if stage_label and stage_label not in existing["stage_names"]:
                        existing["stage_names"].append(stage_label)
                    if node_name and node_name not in existing["node_names"]:
                        existing["node_names"].append(node_name)
                    if node_id and node_id not in existing["node_ids"]:
                        existing["node_ids"].append(node_id)
    return list(by_code.values())


def load_topic(slug: str) -> dict:
    if not SLUG_RE.fullmatch(slug or ""):
        raise KnowledgeNotFoundError(slug)
    topic_dir = TOPICS_ROOT / slug
    try:
        meta = _read_json(topic_dir / "meta.json")
        article_raw = (topic_dir / "article.md").read_text(encoding="utf-8")
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        raise KnowledgeNotFoundError(slug) from exc
    if not isinstance(meta, dict) or meta.get("slug") != slug:
        raise KnowledgeNotFoundError(slug)

    lead, sections = _parse_article(article_raw)
    chain = meta.get("chain") if isinstance(meta.get("chain"), list) else []
    companies = _aggregate_companies(chain)
    return {
        **meta,
        "lead": lead,
        "sections": sections,
        "companies": companies,
    }


def _question_terms(question: str, topic: dict) -> list[str]:
    terms = [entry.get("term", "") for entry in topic.get("glossary", [])]
    terms.extend(section.get("title", "") for section in topic.get("sections", []))
    terms.extend(str(tag) for tag in topic.get("tags", []))
    terms.extend(company.get("name", "") for company in topic.get("companies", []))
    return [term for term in terms if term and term in question]


def select_sections(topic: dict, question: str, limit: int = 3) -> list[dict]:
    """Small-corpus deterministic retrieval across article sections."""
    matched_terms = _question_terms(question, topic)
    keywords = re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9]{2,}", question)
    ranked = []
    for index, section in enumerate(topic.get("sections", [])):
        haystack = f"{section.get('title', '')}\n{section.get('body', '')}"
        score = sum(2 for term in matched_terms if term in haystack)
        score += sum(1 for word in keywords if word.lower() in haystack.lower())
        ranked.append((score, -index, section))
    ranked.sort(reverse=True, key=lambda item: (item[0], item[1]))
    return [item[2] for item in ranked[:limit]]


def _chain_summary(topic: dict) -> str:
    lines: list[str] = []
    for stage in topic.get("chain", []):
        stage_title = f"{stage.get('stage', '')} - {stage.get('title', '')}".strip(" -")
        lines.append(f"【{stage_title}】")
        for node in stage.get("nodes", []):
            leaders = "、".join(
                f"{item.get('name')}({item.get('code')}): {item.get('highlight')}"
                for item in node.get("leaders", [])
            )
            globals_text = "、".join(node.get("global_leaders", []))
            line = f"- {node.get('name')}：{node.get('summary')} 逻辑：{node.get('key_logic')}"
            if leaders:
                line += f" | A股龙头：{leaders}"
            if globals_text:
                line += f" | 全球对标：{globals_text}"
            lines.append(line)
    return "\n".join(lines)


def grounding_context(topic: dict, question: str) -> tuple[str, list[str]]:
    selected = select_sections(topic, question)
    section_ids = [section["id"] for section in selected]
    parts: list[str] = []
    if topic.get("lead"):
        parts.append(f"[LEAD] {topic['lead']}")
    for section in selected:
        parts.append(f"[SECTION:{section['id']}] {section['title']}\n{section['body']}")
    chain_text = _chain_summary(topic)
    if chain_text:
        parts.append(f"[CHAIN]\n{chain_text}")
    glossary_hits = [
        entry for entry in topic.get("glossary", [])
        if entry.get("term") and entry["term"] in question
    ]
    if glossary_hits:
        glossary_lines = [
            f"- {entry['term']}：{entry.get('plain', '')}"
            + (f"（{entry['definition']}）" if entry.get("definition") else "")
            for entry in glossary_hits
        ]
        parts.append("[GLOSSARY]\n" + "\n".join(glossary_lines))
    return "\n\n".join(parts), section_ids


def validate_answer(payload: object, topic: dict, fallback_sections: list[str]) -> dict:
    if not isinstance(payload, dict) or not isinstance(payload.get("answer"), str):
        raise ValueError("AI 返回格式无效")
    answer = payload["answer"].strip()
    if not answer:
        raise ValueError("AI 返回了空回答")
    valid_sections = {section["id"] for section in topic.get("sections", [])}
    raw_sections = payload.get("section_ids", fallback_sections)
    if not isinstance(raw_sections, list):
        raw_sections = fallback_sections
    section_ids = [
        value for value in raw_sections
        if isinstance(value, str) and value in valid_sections
    ]
    grounding = payload.get("grounding")
    if grounding not in {"knowledge", "extended"}:
        grounding = "knowledge" if section_ids else "extended"
    if grounding == "knowledge" and not section_ids:
        grounding = "extended"
    return {
        "answer": answer,
        "grounding": grounding,
        "section_ids": list(dict.fromkeys(section_ids)),
    }
