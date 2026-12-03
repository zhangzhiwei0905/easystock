import pytest

SHIPPED_SLUGS = ("semiconductor", "memory-chip", "electric-power", "nonferrous-metals", "pharma")


@pytest.mark.parametrize("slug", SHIPPED_SLUGS)
def test_load_topic_reads_all_five_v3_topics(slug):
    from services import knowledge

    topic = knowledge.load_topic(slug)
    assert topic["slug"] == slug
    assert topic["template_version"] == 3
    assert len(topic["sections"]) >= 2
    assert all(section["id"].startswith("sec-") and section["body"] for section in topic["sections"])
    assert len(topic["chain"]) >= 2
    assert len(topic["companies"]) >= 5
    assert len(topic["glossary"]) >= 5


def test_grounding_context_includes_sections_chain_and_matched_glossary():
    from services import knowledge

    topic = knowledge.load_topic("semiconductor")
    context, section_ids = knowledge.grounding_context(topic, "什么是晶圆和光刻机？北方华创做什么？")
    assert section_ids
    assert any(f"[SECTION:{sec_id}]" in context for sec_id in section_ids)
    assert "[CHAIN]" in context
    assert "北方华创" in context
    assert "[GLOSSARY]" in context
    assert "晶圆" in context


def test_validate_answer_filters_unknown_sections_and_downgrades_empty():
    from services import knowledge

    topic = knowledge.load_topic("semiconductor")
    valid_id = topic["sections"][0]["id"]
    result = knowledge.validate_answer(
        {"answer": "基于本文的解释。", "grounding": "knowledge", "section_ids": [valid_id, "invented"]},
        topic,
        [valid_id],
    )
    assert result == {
        "answer": "基于本文的解释。",
        "grounding": "knowledge",
        "section_ids": [valid_id],
    }

    downgraded = knowledge.validate_answer(
        {"answer": "扩展科普回答。", "grounding": "knowledge", "section_ids": ["bad"]},
        topic,
        [],
    )
    assert downgraded["grounding"] == "extended"
    assert downgraded["section_ids"] == []


def test_validate_answer_handles_malformed_ids_and_empty_text():
    from services import knowledge

    topic = knowledge.load_topic("memory-chip")
    valid_id = topic["sections"][0]["id"]
    result = knowledge.validate_answer(
        {"answer": "有效回答", "grounding": "knowledge", "section_ids": 123},
        topic,
        [valid_id],
    )
    assert result["section_ids"] == [valid_id]

    with pytest.raises(ValueError, match="空回答"):
        knowledge.validate_answer({"answer": "   "}, topic, [])


@pytest.mark.parametrize("slug", ["missing", "../semiconductor", "Bad Slug"])
def test_load_topic_rejects_unknown_or_unsafe_slug(slug):
    from services import knowledge

    with pytest.raises(knowledge.KnowledgeNotFoundError):
        knowledge.load_topic(slug)
