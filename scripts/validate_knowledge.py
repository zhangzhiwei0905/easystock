#!/usr/bin/env python3
"""Validate canonical knowledge topics (content contract v3) and build the committed frontend bundle."""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path
from typing import Any

SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
ID_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
STOCK_CODE_RE = re.compile(r"^\d{6}$")
BOARD_CODE_RE = re.compile(r"^BK\d{4}$")
FENCE_RE = re.compile(r"^[ \t]*(```|~~~)")
H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$")

TEMPLATE_VERSION = 3
REQUIRED_META_FIELDS = {
    "template_version",
    "slug",
    "title",
    "subtitle",
    "category",
    "tags",
    "reading_minutes",
    "updated_at",
    "key_takeaways",
    "board",
    "chain",
    "glossary",
}


class KnowledgeValidationError(ValueError):
    """Raised when a canonical topic violates the v3 content contract."""


def _load_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise KnowledgeValidationError(f"missing file: {path}") from exc
    except json.JSONDecodeError as exc:
        raise KnowledgeValidationError(f"invalid JSON in {path}: {exc}") from exc


def _require_id(value: object, label: str) -> str:
    if not isinstance(value, str) or not ID_RE.fullmatch(value):
        raise KnowledgeValidationError(f"invalid {label}: {value!r}")
    return value


def _require_date(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise KnowledgeValidationError(f"invalid {label}: {value!r}")
    try:
        date.fromisoformat(value)
    except ValueError as exc:
        raise KnowledgeValidationError(f"invalid {label}: {value!r}") from exc
    return value


def _require_text(value: object, subject: str, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise KnowledgeValidationError(f"{subject} requires {field}")
    return value.strip()


def _text_list(value: object, subject: str, field: str, *, min_len: int = 0, max_len: int | None = None) -> list[str]:
    if not isinstance(value, list):
        raise KnowledgeValidationError(f"{subject} {field} must be a list")
    cleaned: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise KnowledgeValidationError(f"{subject} {field} must only contain non-empty strings")
        cleaned.append(item.strip())
    if len(cleaned) < min_len:
        raise KnowledgeValidationError(f"{subject} {field} requires at least {min_len} item(s)")
    if max_len is not None and len(cleaned) > max_len:
        raise KnowledgeValidationError(f"{subject} {field} allows at most {max_len} item(s)")
    return cleaned


def parse_article(raw_text: str) -> tuple[str, list[dict]]:
    """Parse standard ATX Markdown into lead prose plus ## sections."""
    text = raw_text.replace("\r\n", "\n").strip()
    if not text:
        raise KnowledgeValidationError("article.md must not be empty")

    in_fence = False
    fence_marker = ""
    lead_lines: list[str] = []
    sections: list[dict[str, Any]] = []
    current_title: str | None = None
    current_lines: list[str] = []

    def flush_section() -> None:
        if current_title is None:
            return
        body = "\n".join(current_lines).strip()
        if not body:
            raise KnowledgeValidationError(f"empty section body for heading: {current_title!r}")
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
            if line.startswith(":::"):
                raise KnowledgeValidationError(f"legacy ::: marker is not allowed in article.md: {line.strip()!r}")
            heading_match = H2_RE.match(line)
            if heading_match:
                flush_section()
                current_title = heading_match.group(1).strip()
                current_lines = []
                continue

        if current_title is None:
            lead_lines.append(line)
        else:
            current_lines.append(line)

    flush_section()
    if len(sections) < 2:
        raise KnowledgeValidationError(f"article.md requires at least 2 ## sections, found {len(sections)}")
    return "\n".join(lead_lines).strip(), sections


def _validate_board(board: object) -> dict:
    if not isinstance(board, dict):
        raise KnowledgeValidationError("board must be an object")
    name = _require_text(board.get("name"), "board", "name")
    result: dict[str, str] = {"name": name}
    code = board.get("code")
    if code is not None and code != "":
        if not isinstance(code, str) or not BOARD_CODE_RE.fullmatch(code):
            raise KnowledgeValidationError(f"invalid board code (expected BKxxxx): {code!r}")
        result["code"] = code
    return result


def _validate_chain(raw_chain: object) -> tuple[list[dict], list[dict]]:
    if not isinstance(raw_chain, list) or not raw_chain:
        raise KnowledgeValidationError("chain must be a non-empty list")

    stage_ids: set[str] = set()
    node_ids: set[str] = set()
    companies_by_code: dict[str, dict[str, Any]] = {}
    normalized_chain: list[dict] = []

    for stage_raw in raw_chain:
        if not isinstance(stage_raw, dict):
            raise KnowledgeValidationError(f"invalid chain stage: {stage_raw!r}")
        stage_id = _require_id(stage_raw.get("id"), "chain stage id")
        if stage_id in stage_ids:
            raise KnowledgeValidationError(f"duplicate chain stage id: {stage_id}")
        stage_ids.add(stage_id)

        subject = f"chain stage {stage_id}"
        stage_label = _require_text(stage_raw.get("stage"), subject, "stage")
        stage_title = _require_text(stage_raw.get("title"), subject, "title")
        raw_nodes = stage_raw.get("nodes")
        if not isinstance(raw_nodes, list) or not raw_nodes:
            raise KnowledgeValidationError(f"{subject} requires nodes")

        normalized_nodes: list[dict] = []
        for node_raw in raw_nodes:
            if not isinstance(node_raw, dict):
                raise KnowledgeValidationError(f"invalid chain node in {stage_id}: {node_raw!r}")
            node_id = _require_id(node_raw.get("id"), "chain node id")
            if node_id in node_ids:
                raise KnowledgeValidationError(f"duplicate chain node id: {node_id}")
            node_ids.add(node_id)

            node_subject = f"node {node_id}"
            node_name = _require_text(node_raw.get("name"), node_subject, "name")
            summary = _require_text(node_raw.get("summary"), node_subject, "summary")
            key_logic = _require_text(node_raw.get("key_logic"), node_subject, "key_logic")

            raw_leaders = node_raw.get("leaders")
            if not isinstance(raw_leaders, list):
                raise KnowledgeValidationError(f"{node_subject} leaders must be a list")

            seen_in_node: set[str] = set()
            normalized_leaders: list[dict] = []
            for leader_raw in raw_leaders:
                if not isinstance(leader_raw, dict):
                    raise KnowledgeValidationError(f"invalid leader in {node_subject}: {leader_raw!r}")
                raw_code = leader_raw.get("code")
                if not isinstance(raw_code, str) or not STOCK_CODE_RE.fullmatch(raw_code):
                    raise KnowledgeValidationError(
                        f"invalid company code (must be a 6-digit string) in {node_subject}: {raw_code!r}"
                    )
                if raw_code in seen_in_node:
                    raise KnowledgeValidationError(f"duplicate company code {raw_code} in {node_subject}")
                seen_in_node.add(raw_code)

                leader_name = _require_text(leader_raw.get("name"), f"company {raw_code}", "name")
                highlight = _require_text(leader_raw.get("highlight"), f"company {raw_code}", "highlight")
                normalized_leaders.append({
                    "code": raw_code,
                    "name": leader_name,
                    "highlight": highlight,
                })

                existing = companies_by_code.get(raw_code)
                if existing is None:
                    companies_by_code[raw_code] = {
                        "code": raw_code,
                        "name": leader_name,
                        "highlight": highlight,
                        "stage_names": [stage_label],
                        "node_names": [node_name],
                        "node_ids": [node_id],
                    }
                else:
                    if existing["name"] != leader_name:
                        raise KnowledgeValidationError(
                            f"conflicting company name for code {raw_code}: "
                            f"{existing['name']!r} vs {leader_name!r}"
                        )
                    if stage_label not in existing["stage_names"]:
                        existing["stage_names"].append(stage_label)
                    if node_name not in existing["node_names"]:
                        existing["node_names"].append(node_name)
                    if node_id not in existing["node_ids"]:
                        existing["node_ids"].append(node_id)

            raw_globals = node_raw.get("global_leaders", [])
            global_leaders = _text_list(raw_globals, node_subject, "global_leaders")

            normalized_nodes.append({
                "id": node_id,
                "name": node_name,
                "summary": summary,
                "key_logic": key_logic,
                "leaders": normalized_leaders,
                "global_leaders": global_leaders,
            })

        normalized_chain.append({
            "id": stage_id,
            "stage": stage_label,
            "title": stage_title,
            "nodes": normalized_nodes,
        })

    if not companies_by_code:
        raise KnowledgeValidationError("chain must include at least one A-share leader company")
    return normalized_chain, list(companies_by_code.values())


def _validate_glossary(raw_glossary: object) -> list[dict]:
    if not isinstance(raw_glossary, list):
        raise KnowledgeValidationError("glossary must be a list")
    seen_terms: set[str] = set()
    normalized: list[dict] = []
    for item in raw_glossary:
        if not isinstance(item, dict):
            raise KnowledgeValidationError(f"invalid glossary entry: {item!r}")
        term = _require_text(item.get("term"), "glossary entry", "term")
        if term in seen_terms:
            raise KnowledgeValidationError(f"duplicate glossary term: {term}")
        seen_terms.add(term)
        plain = _require_text(item.get("plain"), f"glossary {term}", "plain")
        entry: dict[str, str] = {"term": term, "plain": plain}
        definition = item.get("definition")
        if definition is not None and definition != "":
            entry["definition"] = _require_text(definition, f"glossary {term}", "definition")
        normalized.append(entry)
    return normalized


def validate_topic(topic_dir: Path) -> dict:
    meta = _load_json(topic_dir / "meta.json")
    if not isinstance(meta, dict):
        raise KnowledgeValidationError("meta.json must be an object")

    version = meta.get("template_version")
    if isinstance(version, bool) or version != TEMPLATE_VERSION:
        raise KnowledgeValidationError(
            f"unsupported template_version: {version!r} (expected {TEMPLATE_VERSION})"
        )

    missing = REQUIRED_META_FIELDS - meta.keys()
    if missing:
        raise KnowledgeValidationError(f"meta.json missing fields: {sorted(missing)}")

    slug = meta.get("slug")
    if not isinstance(slug, str) or not SLUG_RE.fullmatch(slug):
        raise KnowledgeValidationError(f"invalid slug: {slug!r}")
    if topic_dir.name != slug:
        raise KnowledgeValidationError(f"directory {topic_dir.name!r} does not match slug {slug!r}")

    title = _require_text(meta.get("title"), "meta", "title")
    subtitle = _require_text(meta.get("subtitle"), "meta", "subtitle")
    category = _require_text(meta.get("category"), "meta", "category")
    tags = _text_list(meta.get("tags"), "meta", "tags", min_len=1)

    minutes = meta.get("reading_minutes")
    if isinstance(minutes, bool) or not isinstance(minutes, int) or minutes <= 0:
        raise KnowledgeValidationError("reading_minutes must be a positive integer")

    updated_at = _require_date(meta.get("updated_at"), "updated_at")
    key_takeaways = _text_list(meta.get("key_takeaways"), "meta", "key_takeaways", min_len=2, max_len=5)
    board = _validate_board(meta.get("board"))
    chain, companies = _validate_chain(meta.get("chain"))
    glossary = _validate_glossary(meta.get("glossary"))

    article_path = topic_dir / "article.md"
    try:
        article_raw = article_path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise KnowledgeValidationError(f"missing file: {article_path}") from exc
    lead, sections = parse_article(article_raw)

    return {
        "template_version": TEMPLATE_VERSION,
        "slug": slug,
        "title": title,
        "subtitle": subtitle,
        "category": category,
        "tags": tags,
        "reading_minutes": minutes,
        "updated_at": updated_at,
        "key_takeaways": key_takeaways,
        "board": board,
        "chain": chain,
        "companies": companies,
        "glossary": glossary,
        "lead": lead,
        "sections": sections,
    }


def build_all(repo_root: Path, *, write: bool = True) -> list[dict]:
    topics_root = repo_root / "knowledge" / "topics"
    topic_dirs = sorted(path for path in topics_root.iterdir() if path.is_dir())
    if not topic_dirs:
        raise KnowledgeValidationError(f"no topics found in {topics_root}")
    topics = [validate_topic(path) for path in topic_dirs]
    slugs = [topic["slug"] for topic in topics]
    if len(slugs) != len(set(slugs)):
        raise KnowledgeValidationError("duplicate topic slug")

    if write:
        output_dir = repo_root / "frontend" / "src" / "generated" / "knowledge"
        output_dir.mkdir(parents=True, exist_ok=True)
        payload = {"generated_at": date.today().isoformat(), "topics": topics}
        (output_dir / "index.json").write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return topics


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="validate without writing generated files")
    args = parser.parse_args()
    repo_root = Path(__file__).resolve().parent.parent
    try:
        topics = build_all(repo_root, write=not args.check)
    except KnowledgeValidationError as exc:
        print(f"knowledge validation failed: {exc}", file=sys.stderr)
        return 1
    mode = "validated" if args.check else "validated and generated"
    print(f"{mode} {len(topics)} topic(s): {', '.join(topic['slug'] for topic in topics)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
