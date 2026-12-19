import json

import pytest

from scripts.agent_glossary import resolve
from src.api.middleware import ConflictException
from src.api.routers.glossary import Decision, decide
from src.core.glossary import GlossaryManager
from src.core.glossary_exports import in_sync, publish
from src.core.glossary_prompt import select_glossary_terms_for_text, render_glossary_prompt_block
from src.core.models import Glossary, GlossaryTerm
from src.services.glossary_review import candidates, review


def sample():
    return Glossary(terms=[
        GlossaryTerm(original="data center", translation="数据中心"),
        GlossaryTerm(original="foundry", translation="代工厂"),
        GlossaryTerm(original="MW", strategy="preserve", note="禁译兆瓦"),
        GlossaryTerm(original="MWh", strategy="preserve"),
        GlossaryTerm(original="capex", translation="资本开支"),
        GlossaryTerm(original="HBM4", strategy="preserve", note="禁译，禁展开成中文全称。"),
        GlossaryTerm(original="OpenAI", strategy="preserve", note="保留英文"),
        GlossaryTerm(original="ARR", translation="年度经常性收入"),
        GlossaryTerm(original="yield", translation="良率/收益率"),
    ])


def test_short_expansion_uses_explicit_name_and_never_instructions():
    g = sample()
    g.terms.append(GlossaryTerm(original="ABC", strategy="preserve", short_name="测试全称", note="保持大小写"))
    block = render_glossary_prompt_block(g.terms, short_form=True)
    assert "测试全称（ABC）" in block
    for key in ["MW", "OpenAI", "HBM4"]:
        assert f"（{key}）" not in block


def test_match_and_bridge_share_aliases_and_skip_non_prose():
    g = sample()
    g.terms[0].aliases = ["DCampus"]
    text = "DCampus Datacenters foundries 200MWh CapEx `300MW` https://x/ARR"
    keys = {t.original for t in select_glossary_terms_for_text(g, text)}
    assert keys == {"data center", "foundry", "MWh", "capex"}
    media = resolve(g, {"source": text, "local": {"CapEx": "错误", "ZX": "保留"}})
    assert set(media["terms"]) == keys
    assert media["mapping"]["ZX"] == "保留" and "CapEx" not in media["mapping"]
    assert media["terms"]["data center"]["count"] == 2
    assert resolve(g, {"source": "ARR", "local": {"ARR": "年化收入"}})["mapping"]["ARR"] == "年度经常性收入"


def test_suggestions_are_idempotent_and_preserve_links_code_numbers():
    rows = [dict(key="a", source="CapEx 10MW and 1MWh",
                 text="资本支出10兆瓦（MW）和1兆瓦时。`资本支出` [图](https://a/兆瓦)")]
    first = review(sample(), rows)
    assert first["rows"][0]["after"] == "资本开支10 MW 和1 MWh。`资本支出` [图](https://a/兆瓦)"
    assert review(sample(), [dict(rows[0], text=first["rows"][0]["after"])])["rows"] == []
    assert not review(sample(), [dict(key="b", source="yield", text="收益率")])["rows"]


def test_approval_alias_ignore_and_undo(tmp_path):
    gm = GlossaryManager(tmp_path / "glossary", tmp_path / "projects")
    gm.save_global(sample())
    def run(action, word, value=""):
        current = gm.load_global()
        return decide(gm, Decision(version=current.version, action=action, original=word, value=value))
    assert in_sync(gm.global_path, gm.load_global())
    assert run("add", "ChipCo", "芯片公司")["synced"]
    with pytest.raises(ConflictException):
        decide(gm, Decision(version=1, action="ignore", original="ChipCo"))
    run("alias", "ChipCorp", "ChipCo")
    assert select_glossary_terms_for_text(gm.load_global(), "ChipCorp")[0].original == "ChipCo"
    run("undo", "ChipCorp")
    run("undo", "ChipCo")
    assert not gm.load_global().get_term("ChipCo")
    for i in [1, 2]:
        path = gm.projects_path / str(i)
        path.mkdir(parents=True)
        (path / "meta.json").write_text(json.dumps({"title": f"article {i}"}))
        section = path / "sections" / "one"
        section.mkdir(parents=True)
        (section / "meta.json").write_text(json.dumps({"paragraphs": [
            {"source": "XYZ XYZ `ZZZ`"}, {"element_type": "image", "source": "IMG"}]}))
    assert candidates(gm, gm.load_global())["items"][0]["count"] == 2
    run("ignore", "XYZ")
    assert candidates(gm, gm.load_global())["items"] == []
    run("undo", "XYZ")
    assert len(candidates(gm, gm.load_global())["items"]) == 1


def test_failed_export_preserves_previous_copy(tmp_path, monkeypatch):
    g = sample()
    assert publish(tmp_path, g)
    path = tmp_path / "agents/glossary-en-zh.md"
    snapshot = path.read_bytes()
    g.version += 1
    with monkeypatch.context() as m:
        m.setattr("src.core.glossary_exports.os.replace", lambda *_: 1 / 0)
        assert not publish(tmp_path, g)
        assert path.read_bytes() == snapshot
    assert publish(tmp_path, g) and in_sync(tmp_path, g)


def test_address_and_domain_are_not_brand_mentions():
    g = sample()
    g.terms.append(GlossaryTerm(original="Example", strategy="preserve"))
    text = "Reach team+ABC@example.com (mailto:press@example.com) example.com/…/200MW/ARR"
    assert select_glossary_terms_for_text(g, text) == []
    assert review(g, [{"key": "contact", "source": text, "text": "请来信"}])["rows"] == []
    assert list(resolve(g, {"source": "Example writes to " + text})["terms"]) == ["Example"]


def test_redundant_power_annotation_is_deferred_to_human():
    row = dict(key="unit", source="10 MW", text="10 MW（兆瓦）")
    warning = review(sample(), [row])["rows"][0]
    assert warning["after"] == row["text"]
    assert "重复括注" in warning["issues"][0]


def test_user_text_copied_into_another_version_stays_protected():
    from types import SimpleNamespace
    from src.api.routers.workbench import _protected_targets

    def paragraph(text, manual=False):
        return SimpleNamespace(confirmed=text if manual else None,
                               best_translation_text=lambda: text, element_type="p")

    assert _protected_targets({
        "initial": paragraph("保留这一段", True),
        "new": paragraph("保留这一段"),
        "other": paragraph("不同的稿件"),
        "missing": None,
    }) == ["initial", "new"]
