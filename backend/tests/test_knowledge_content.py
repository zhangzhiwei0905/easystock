import copy
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SHIPPED_SLUGS = ("electric-power", "memory-chip", "nonferrous-metals", "pharma", "semiconductor")


def _validator():
    path = REPO_ROOT / "scripts" / "validate_knowledge.py"
    spec = importlib.util.spec_from_file_location("validate_knowledge", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def _copy_topic(base_dir: Path, slug: str = "semiconductor") -> Path:
    target = base_dir / slug
    shutil.copytree(REPO_ROOT / "knowledge" / "topics" / slug, target)
    return target


def _mutate_meta(topic_dir: Path, mutate) -> None:
    path = topic_dir / "meta.json"
    data = copy.deepcopy(json.loads(path.read_text(encoding="utf-8")))
    mutate(data)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def test_all_five_shipped_topics_validate_and_match_committed_bundle():
    validator = _validator()
    topics = validator.build_all(REPO_ROOT, write=False)
    assert tuple(topic["slug"] for topic in topics) == SHIPPED_SLUGS
    bundle_path = REPO_ROOT / "frontend" / "src" / "generated" / "knowledge" / "index.json"
    bundle = json.loads(bundle_path.read_text(encoding="utf-8"))
    assert bundle["topics"] == topics


def test_check_mode_does_not_write_bundle(tmp_path):
    validator = _validator()
    topics_root = tmp_path / "knowledge" / "topics"
    topics_root.mkdir(parents=True)
    _copy_topic(topics_root, "semiconductor")
    topics = validator.build_all(tmp_path, write=False)
    assert len(topics) == 1
    assert not (tmp_path / "frontend").exists()


def test_parse_article_ignores_headings_inside_fenced_code_blocks():
    validator = _validator()
    raw = (
        "导语段落。\n\n"
        "## 第一节\n\n"
        "正文内容。\n\n"
        "```markdown\n"
        "## 这不是章节标题\n"
        "```\n\n"
        "## 第二节\n\n"
        "另一段正文。\n"
    )
    lead, sections = validator.parse_article(raw)
    assert lead == "导语段落。"
    assert [sec["id"] for sec in sections] == ["sec-1", "sec-2"]
    assert [sec["title"] for sec in sections] == ["第一节", "第二节"]
    assert "## 这不是章节标题" in sections[0]["body"]


def test_validate_topic_aggregates_duplicate_company_across_nodes(tmp_path):
    validator = _validator()
    topic_dir = _copy_topic(tmp_path, "semiconductor")

    def add_cross_node(meta):
        meta["chain"][1]["nodes"][0]["leaders"].append({
            "code": "002371",
            "name": "北方华创",
            "highlight": "跨环节测试",
        })

    _mutate_meta(topic_dir, add_cross_node)
    topic = validator.validate_topic(topic_dir)
    matches = [company for company in topic["companies"] if company["code"] == "002371"]
    assert len(matches) == 1
    assert len(matches[0]["node_ids"]) == 2


@pytest.mark.parametrize(
    ("mutator", "fragment"),
    [
        (lambda m: m.update(template_version=2), "unsupported template_version"),
        (lambda m: m.pop("board"), "meta.json missing fields"),
        (lambda m: m.update(slug="other-slug"), "does not match slug"),
        (lambda m: m.update(reading_minutes=0), "reading_minutes must be a positive integer"),
        (lambda m: m.update(updated_at="2026/11/27"), "invalid updated_at"),
        (lambda m: m.update(key_takeaways=["只有一条"]), "requires at least 2"),
        (lambda m: m["board"].update(code="1036"), "invalid board code"),
        (lambda m: m.update(chain=[]), "chain must be a non-empty list"),
        (lambda m: m["chain"][0]["nodes"][0]["leaders"][0].update(code=301269), "invalid company code"),
        (lambda m: m["chain"][0]["nodes"][0]["leaders"][0].update(code="30126"), "invalid company code"),
        (
            lambda m: m["chain"][0]["nodes"][0]["leaders"].append(
                copy.deepcopy(m["chain"][0]["nodes"][0]["leaders"][0])
            ),
            "duplicate company code",
        ),
        (
            lambda m: m["chain"][1]["nodes"][0]["leaders"].append(
                {"code": "002371", "name": "错误简称", "highlight": "冲突名称"}
            ),
            "conflicting company name",
        ),
        (
            lambda m: m["glossary"].append(copy.deepcopy(m["glossary"][0])),
            "duplicate glossary term",
        ),
    ],
)
def test_meta_validation_errors(tmp_path, mutator, fragment):
    validator = _validator()
    topic_dir = _copy_topic(tmp_path, "semiconductor")
    _mutate_meta(topic_dir, mutator)
    with pytest.raises(validator.KnowledgeValidationError, match=fragment):
        validator.validate_topic(topic_dir)


def test_chain_must_contain_at_least_one_leader(tmp_path):
    validator = _validator()
    topic_dir = _copy_topic(tmp_path, "semiconductor")

    def clear_leaders(meta):
        for stage in meta["chain"]:
            for node in stage["nodes"]:
                node["leaders"] = []

    _mutate_meta(topic_dir, clear_leaders)
    with pytest.raises(validator.KnowledgeValidationError, match="at least one A-share leader"):
        validator.validate_topic(topic_dir)


@pytest.mark.parametrize(
    ("content", "fragment"),
    [
        ("", "article.md must not be empty"),
        ("## 只有一章\n\n内容", "requires at least 2"),
        ("## 第一章\n\n## 第二章\n\n内容", "empty section body"),
        ("## 第一章\n\n:::figure old\n\n## 第二章\n\n内容", "legacy ::: marker is not allowed"),
    ],
)
def test_article_markdown_validation_errors(tmp_path, content, fragment):
    validator = _validator()
    topic_dir = _copy_topic(tmp_path, "semiconductor")
    (topic_dir / "article.md").write_text(content, encoding="utf-8")
    with pytest.raises(validator.KnowledgeValidationError, match=fragment):
        validator.validate_topic(topic_dir)
