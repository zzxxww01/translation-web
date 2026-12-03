import json

import pytest
from starlette.requests import Request

from src.api.middleware import (
    APIException,
    BadRequestException,
    ConflictException,
    NotFoundException,
    ServiceUnavailableException,
)
from src.api.routers import workbench
from src.core.models import ParagraphStatus
from src.core.project import ProjectManager
from src.services import article_primary, article_variants

HTML = """<html><head><title>Demo Post</title><meta property="og:image" content="https://cdn.example.com/cover.png"></head><body>
<article class="newsletter-post post">
<div class="post-header"><h1 class="post-title">Demo Post</h1></div>
<div class="available-content"><div class="body markup">
<p>First paragraph about wafer supply and the 2027 buildout of datacenters.</p>
<h2>Second Section</h2>
<p>Another paragraph explaining why HBM demand keeps outrunning supply.</p>
</div></div>
</article></body></html>"""


def _request(method="PUT"):
    return Request({"type": "http", "method": method, "path": "/api/x", "headers": [], "client": ("127.0.0.1", 1)})


class FakeStatus:
    async def get_translation_progress(self, project_id):
        return {"active_run_id": None, "status": "idle", "translated_paragraphs": 0, "total_paragraphs": 2}


@pytest.mark.asyncio
async def test_workbench_revision_skips_body_read_but_returns_live_status(pm, main_id, monkeypatch):
    status = FakeStatus()
    initial = await workbench.get_workbench(main_id, pm, status)

    async def progress(project_id):
        return {"active_run_id": "r1", "status": "processing", "translated_paragraphs": 1}

    def refuse_body(*args):
        pytest.fail("An unchanged workbench must not read the article body")

    monkeypatch.setattr(status, "get_translation_progress", progress)
    monkeypatch.setattr(pm, "get_sections", refuse_body)
    polled = await workbench.get_workbench(main_id, pm, status, if_revision=initial["revision"])
    assert polled["unchanged"] is True
    assert "rows" not in polled
    assert polled["statuses"][main_id]["run_id"] == "r1"
    assert polled["statuses"][main_id]["translated"] == 1


@pytest.mark.asyncio
async def test_workbench_revision_detects_section_only_save_and_added_variant(pm, main_id):
    status = FakeStatus()
    initial = await workbench.get_workbench(main_id, pm, status)
    section_id, paragraph = _body_paragraphs(pm, main_id)[0]
    await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
        target=main_id, section_id=section_id, paragraph_id=paragraph.id, text="人工译文"), pm)
    edited = await workbench.get_workbench(main_id, pm, status, if_revision=initial["revision"])
    assert edited["revision"] != initial["revision"]
    assert any(row["web"] == "人工译文" for row in edited["rows"])

    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")
    added = await workbench.get_workbench(main_id, pm, status, if_revision=edited["revision"])
    assert added["variants"][0]["id"] == variant


@pytest.fixture
def pm(tmp_path):
    return ProjectManager(projects_path=str(tmp_path / "projects"))


@pytest.fixture
def main_id(pm, tmp_path):
    source = tmp_path / "demo.html"
    source.write_text(HTML, encoding="utf-8")
    return pm.create("demo", str(source)).id


def _body_paragraphs(pm, project_id):
    return [(s.section_id, p) for s in pm.get_sections(project_id) for p in s.paragraphs if not p.is_metadata]


def test_variant_mirrors_structure_without_translations_and_is_hidden_from_lists(pm, main_id):
    section_id, first = _body_paragraphs(pm, main_id)[0]
    pm.confirm_paragraph(main_id, section_id, first.id, "主项目的译文")

    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")

    assert variant == f"{main_id}--argon"
    main_ids = [p.id for _, p in _body_paragraphs(pm, main_id)]
    assert [p.id for _, p in _body_paragraphs(pm, variant)] == main_ids
    assert all(not p.best_translation_text() for _, p in _body_paragraphs(pm, variant))
    meta = pm.get(variant)
    assert (meta.variant_of, meta.variant_kind, meta.variant_label) == (main_id, "model", "argon")
    assert [s.id for s in pm.list_summaries()] == [main_id]
    assert [s.id for s in article_variants.list_variants(pm, main_id)] == [variant]
    with pytest.raises(ValueError):
        article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")


def test_claude_import_aligns_text_into_its_own_variant(pm, main_id):
    en = ("# Demo Post\n\nFirst paragraph about wafer supply and the 2027 buildout of datacenters.\n\n"
          "## Second Section\n\nAnother paragraph explaining why HBM demand keeps outrunning supply.\n")
    zh = "# 演示文章\n\n关于晶圆供给和 2027 年数据中心建设的第一段。\n\n## 第二节\n\n解释 HBM 需求为何持续超过供给的一段。\n"

    result = article_variants.import_claude_translation(pm, main_id, zh_markdown=zh, en_markdown=en, run_id="r1")

    variant = result["variant_id"]
    texts = [p.best_translation_text() for _, p in _body_paragraphs(pm, variant)]
    assert texts == ["关于晶圆供给和 2027 年数据中心建设的第一段。", "解释 HBM 需求为何持续超过供给的一段。"]
    assert all(p.status == ParagraphStatus.TRANSLATED for _, p in _body_paragraphs(pm, variant))
    assert pm.get(variant).title_translation == "演示文章"
    assert "第二节" in [s.title_translation for s in pm.get_sections(variant)]
    assert article_variants.read_import_record(pm, variant)["run_id"] == "r1"
    # 主项目不受影响；重导是整篇替换
    assert all(not p.best_translation_text() for _, p in _body_paragraphs(pm, main_id))
    article_variants.import_claude_translation(pm, main_id, zh_markdown=zh, en_markdown=en)
    assert [s.id for s in article_variants.list_variants(pm, main_id)] == [variant]


def test_deleting_main_project_removes_its_variants(pm, main_id):
    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")
    article_variants.delete_with_variants(pm, main_id)
    assert pm.list_summaries(include_variants=True) == []
    with pytest.raises(FileNotFoundError):
        pm.get(variant)


@pytest.mark.asyncio
async def test_workbench_rows_line_up_both_versions_and_save_to_either(pm, main_id):
    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")
    section_id, first = _body_paragraphs(pm, main_id)[0]

    await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
        target=main_id, section_id=section_id, paragraph_id=first.id, text="译本一"), pm)
    await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
        target=variant, section_id=section_id, paragraph_id=first.id, text="译本二"), pm)
    second_section = pm.get_sections(main_id)[-1].section_id
    await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
        target=variant, section_id=second_section, text="第二节"), pm)

    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    row = next(r for r in data["rows"] if r["key"] == f"{section_id}/{first.id}")
    assert (row["web"], row["alt"][variant]) == ("译本一", "译本二")
    heading = next(r for r in data["rows"] if r["key"] == f"section:{second_section}")
    assert heading["source"] == "Second Section" and heading["alt"][variant] == "第二节"
    assert [v["label"] for v in data["variants"]] == ["argon"]
    assert data["project"]["cover_image"] == "https://cdn.example.com/cover.png"


@pytest.mark.asyncio
async def test_reading_mark_is_kept_on_the_server_and_can_be_removed(pm, main_id):
    section_id, first = _body_paragraphs(pm, main_id)[0]
    stale_meta = pm.get(main_id)
    key = f"{section_id}/{first.id}"
    assert (await workbench.get_workbench(main_id, pm, FakeStatus()))["reading_mark"] is None

    saved = await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=key), pm)
    assert saved["reading_mark"]["key"] == key
    pm.save_meta(stale_meta)
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert data["reading_mark"]["key"] == key
    assert all("block" in row for row in data["rows"] if row["paragraph_id"])
    # 书签不进 meta.json，后台翻译存 meta 时不会冲掉它
    assert "reading" not in (pm._project_dir(main_id) / "meta.json").read_text(encoding="utf-8")

    await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=None), pm)
    assert (await workbench.get_workbench(main_id, pm, FakeStatus()))["reading_mark"] is None
    with pytest.raises(APIException):
        await workbench.set_reading_mark("no-such-article", workbench.ReadingMarkRequest(key=key), pm)


@pytest.mark.asyncio
async def test_reading_mark_rejects_unknown_rows_without_replacing_existing_mark(pm, main_id):
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    key = next(row["key"] for row in data["rows"] if row["kind"] == "section")
    saved = await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=key), pm)
    for invalid in ("no-such-row", "section:no-such-section", "../meta.json"):
        with pytest.raises(BadRequestException):
            await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=invalid), pm)
    assert (await workbench.get_workbench(main_id, pm, FakeStatus()))["reading_mark"] == saved["reading_mark"]


@pytest.mark.asyncio
async def test_reading_mark_cannot_be_saved_to_hidden_variant(pm, main_id):
    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")
    section_id, first = _body_paragraphs(pm, variant)[0]
    for key in (f"{section_id}/{first.id}", None):
        with pytest.raises(BadRequestException):
            await workbench.set_reading_mark(variant, workbench.ReadingMarkRequest(key=key), pm)


@pytest.mark.asyncio
@pytest.mark.parametrize("record", [
    [], "invalid", 17, {}, {"key": []},
    {"key": "stale/paragraph", "at": "2026-10-27T12:00:00"},
    {"key": "$valid", "at": {}}, {"key": "$valid", "at": "invalid"},
])
async def test_invalid_or_stale_reading_marks_do_not_break_workbench(pm, main_id, record):
    if isinstance(record, dict) and record.get("key") == "$valid":
        record = {**record, "key": (await workbench.get_workbench(main_id, pm, FakeStatus()))["rows"][0]["key"]}
    path = pm._project_dir(main_id) / "artifacts" / "reading-mark.json"
    pm._write_json(path, record)
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert data["rows"]
    assert data["reading_mark"] is None
    assert json.loads(path.read_text(encoding="utf-8")) == record


@pytest.mark.asyncio
@pytest.mark.parametrize("contents", [b"{broken", b"\xff\xfe"])
async def test_unreadable_reading_mark_does_not_break_workbench(pm, main_id, contents):
    path = pm._project_dir(main_id) / "artifacts" / "reading-mark.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(contents)
    assert (await workbench.get_workbench(main_id, pm, FakeStatus()))["reading_mark"] is None


@pytest.mark.asyncio
async def test_reading_mark_write_failure_reports_failure_and_preserves_previous_mark(pm, main_id, monkeypatch):
    rows = (await workbench.get_workbench(main_id, pm, FakeStatus()))["rows"]
    saved = await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=rows[0]["key"]), pm)

    def fail_write(*args):
        raise PermissionError("read-only storage")

    monkeypatch.setattr(pm, "_write_json", fail_write)
    with pytest.raises(ServiceUnavailableException):
        await workbench.set_reading_mark(main_id, workbench.ReadingMarkRequest(key=rows[-1]["key"]), pm)
    assert (await workbench.get_workbench(main_id, pm, FakeStatus()))["reading_mark"] == saved["reading_mark"]


@pytest.mark.asyncio
async def test_saving_into_a_project_that_is_not_this_articles_variant_is_refused(pm, main_id, tmp_path):
    other_source = tmp_path / "other.html"
    other_source.write_text(HTML.replace("Demo Post", "Other Post"), encoding="utf-8")
    other = pm.create("other", str(other_source)).id
    section_id, first = _body_paragraphs(pm, main_id)[0]
    with pytest.raises(APIException):
        await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
            target=other, section_id=section_id, paragraph_id=first.id, text="不该写进去"), pm)
    with pytest.raises(APIException):
        await workbench.save_text(_request(), main_id, workbench.SaveTextRequest(
            target=main_id, section_id=section_id, paragraph_id=first.id, text="   "), pm)


@pytest.mark.parametrize(("agent", "label"), [("claude", "Claude"), ("codex", "Codex"), ("antigravity", "Gemini")])
def test_agent_import_gets_its_own_variant(pm, main_id, agent, label):
    body = workbench.ImportClaudeRequest(run_id="r1", zh_markdown=ZH_FULL, en_markdown=EN_FULL, agent=agent, model="m-1")
    result = article_variants.import_claude_translation(
        pm, main_id, zh_markdown=body.zh_markdown, en_markdown=body.en_markdown, agent=body.agent, model=body.model)
    assert result["variant_id"] == f"{main_id}--{agent}"
    assert pm.get(result["variant_id"]).variant_label == label
    record = article_variants.read_import_record(pm, result["variant_id"])
    assert (record["agent"], record["model"], record["run_id"]) == (agent, "m-1", None)


def test_import_refuses_an_english_draft_that_does_not_match_the_download(pm, main_id):
    half_en = "First paragraph about wafer supply and the 2027 buildout of datacenters.\n"
    half_zh = "关于晶圆供给和 2027 年数据中心建设的第一段。\n"
    with pytest.raises(article_variants.AlignmentTooLow) as caught:
        article_variants.import_claude_translation(pm, main_id, zh_markdown=half_zh, en_markdown=half_en, agent="codex")
    assert (caught.value.aligned, caught.value.total) == (1, 3)  # 两段正文 + 一个章节标题
    assert "1/3" in str(caught.value)
    assert article_variants.list_variants(pm, main_id) == []  # 没建孪生项目

    result = article_variants.import_claude_translation(
        pm, main_id, zh_markdown=half_zh, en_markdown=half_en, agent="codex", force=True)
    assert result["aligned"] >= 1


def test_primary_target_is_stored_in_meta_and_list_summary(pm, main_id):
    variant = article_variants.create_variant(pm, main_id, kind="claude", label="Codex", suffix="codex")
    pm.merge_meta_fields(main_id, fields={"primary_target": variant})
    assert pm.get(main_id).primary_target == variant
    [summary] = pm.list_summaries()
    assert summary.primary_target == variant


EN_FULL = ("# Demo Post\n\nFirst paragraph about wafer supply and the 2027 buildout of datacenters.\n\n"
           "## Second Section\n\nAnother paragraph explaining why HBM demand keeps outrunning supply.\n")
ZH_FULL = "# 演示文章\n\n关于晶圆供给和 2027 年数据中心建设的第一段。\n\n## 第二节\n\n解释 HBM 需求为何持续超过供给的一段。\n"


def test_primary_defaults_to_web_once_it_has_started(pm, main_id):
    variant = article_variants.import_claude_translation(
        pm, main_id, zh_markdown=ZH_FULL, en_markdown=EN_FULL, agent="codex")["variant_id"]
    resolve = article_primary.resolve_primary
    assert resolve(pm, main_id, [variant], primary_target=None, main_started=True) == main_id
    assert resolve(pm, main_id, [variant], primary_target=None, main_started=False) == variant
    assert resolve(pm, main_id, [], primary_target=None, main_started=False) == main_id


def test_primary_default_picks_latest_import_and_honours_explicit_choice(pm, main_id, monkeypatch):
    records = {f"{main_id}--codex": "2026-10-28T10:00:00", f"{main_id}--claude": "2026-10-28T11:00:00"}
    monkeypatch.setattr(article_variants, "read_import_record",
                        lambda _pm, vid: {"imported_at": records[vid]} if vid in records else None)
    ids = list(records) + [f"{main_id}--argon"]
    resolve = article_primary.resolve_primary
    assert resolve(pm, main_id, ids, primary_target=None, main_started=False) == f"{main_id}--claude"
    assert resolve(pm, main_id, ids, primary_target=f"{main_id}--argon", main_started=True) == f"{main_id}--argon"
    assert resolve(pm, main_id, ids, primary_target=main_id, main_started=False) == main_id
    # 指向已经不存在的版本：退回默认规则
    assert resolve(pm, main_id, ids, primary_target=f"{main_id}--gone", main_started=True) == main_id


@pytest.mark.asyncio
async def test_workbench_reports_and_changes_the_primary_version(pm, main_id):
    variant = article_variants.import_claude_translation(
        pm, main_id, zh_markdown=ZH_FULL, en_markdown=EN_FULL, agent="codex", model="gpt-5.5")["variant_id"]

    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    # 旧数据（有 Agent 版却没存过主译本）：第一次打开就把当时显示的那一版记下来
    assert data["project"]["primary_target"] == variant
    assert data["project"]["primary"] == variant  # 网页版没开始，默认是刚导入的 Agent 版
    assert data["variants"][0]["import"]["model"] == "gpt-5.5"

    saved = await workbench.set_primary(main_id, workbench.PrimaryRequest(target=main_id), pm)
    assert saved == {"ok": True, "primary_target": main_id}
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert (data["project"]["primary_target"], data["project"]["primary"]) == (main_id, main_id)


@pytest.mark.asyncio
async def test_primary_must_be_this_article_or_its_variant(pm, main_id, tmp_path):
    other_source = tmp_path / "other.html"
    other_source.write_text(HTML.replace("Demo Post", "Other Post"), encoding="utf-8")
    other = pm.create("other", str(other_source)).id
    with pytest.raises(BadRequestException):
        await workbench.set_primary(main_id, workbench.PrimaryRequest(target=other), pm)
    with pytest.raises(NotFoundException):
        await workbench.set_primary(main_id, workbench.PrimaryRequest(target=f"{main_id}--nope"), pm)
    variant = article_variants.create_variant(pm, main_id, kind="model", label="argon", suffix="argon")
    with pytest.raises(BadRequestException):
        await workbench.set_primary(variant, workbench.PrimaryRequest(target=variant), pm)


@pytest.mark.asyncio
async def test_import_endpoint_reports_mismatched_draft_as_conflict(pm, main_id):
    body = workbench.ImportClaudeRequest(
        zh_markdown="关于晶圆供给和 2027 年数据中心建设的第一段。\n",
        en_markdown="First paragraph about wafer supply and the 2027 buildout of datacenters.\n", agent="codex")
    with pytest.raises(ConflictException) as caught:
        await workbench.import_claude_variant(_request("POST"), main_id, body, pm)
    assert caught.value.error_code == "ALIGNMENT_LOW" and "可能不是这篇下载的原文" in caught.value.detail
    forced = await workbench.import_claude_variant(_request("POST"), main_id, body.model_copy(update={"force": True}), pm)
    assert forced["variant_id"] == f"{main_id}--codex"


def _start_web(pm, main_id):
    section_id, first = _body_paragraphs(pm, main_id)[0]
    pm.confirm_paragraph(main_id, section_id, first.id, "网页版里手写的一段")


def _import_body(agent):
    return workbench.ImportClaudeRequest(zh_markdown=ZH_FULL, en_markdown=EN_FULL, agent=agent)


@pytest.mark.asyncio
async def test_first_agent_import_is_pinned_and_later_changes_do_not_move_the_primary(pm, main_id):
    codex = (await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm))["variant_id"]
    assert pm.get(main_id).primary_target == codex  # 网页版还没开始：主译本就是这一版，并且记下来

    await workbench.import_claude_variant(_request("POST"), main_id, _import_body("claude"), pm)
    _start_web(pm, main_id)  # 再加一个 Agent 版、在网页版里写一段，都不该让主译本自己换
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert (data["project"]["primary_target"], data["project"]["primary"]) == (codex, codex)


@pytest.mark.asyncio
async def test_agent_import_keeps_a_started_web_version_as_primary(pm, main_id):
    _start_web(pm, main_id)
    await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm)
    assert pm.get(main_id).primary_target == main_id


def _machine_partial_web(pm, main_id):
    """网页版自动翻了一段就停了（没在跑、也没人手写）。"""
    section_id, first = _body_paragraphs(pm, main_id)[0]
    section = next(s for s in pm.get_sections(main_id) if s.section_id == section_id)
    paragraph = next(p for p in section.paragraphs if p.id == first.id)
    paragraph.add_translation("机器翻的一段", "gpt")
    paragraph.status = ParagraphStatus.TRANSLATED
    pm._save_section(main_id, section)


@pytest.mark.asyncio
async def test_agent_import_replaces_a_web_version_stalled_midway(pm, main_id):
    # 2026-11-23：网页版早停在 9%，claude 版翻完了，主译本还挂在半截的网页版上，文章一直显示失败
    _machine_partial_web(pm, main_id)
    codex = (await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm))["variant_id"]
    assert pm.get(main_id).primary_target == codex


@pytest.mark.asyncio
async def test_explicitly_chosen_stalled_version_is_kept(pm, main_id):
    _machine_partial_web(pm, main_id)
    await workbench.set_primary(main_id, workbench.PrimaryRequest(target=main_id), pm)
    await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm)
    assert pm.get(main_id).primary_target == main_id and pm.get(main_id).primary_chosen


@pytest.mark.asyncio
async def test_agent_import_never_overrides_an_explicit_primary(pm, main_id):
    codex = (await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm))["variant_id"]
    await workbench.set_primary(main_id, workbench.PrimaryRequest(target=main_id), pm)
    await workbench.import_claude_variant(_request("POST"), main_id, _import_body("codex"), pm)  # 重新翻译
    assert pm.get(main_id).primary_target == main_id
    assert codex in [v.id for v in article_variants.list_variants(pm, main_id)]


@pytest.mark.asyncio
async def test_workbench_without_agent_versions_does_not_pin_anything(pm, main_id):
    _start_web(pm, main_id)
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert (data["project"]["primary_target"], data["project"]["primary"]) == (None, main_id)


def test_new_variant_does_not_inherit_the_primary_pointer(pm, main_id):
    pm.merge_meta_fields(main_id, fields={"primary_target": main_id})
    variant = article_variants.create_variant(pm, main_id, kind="claude", label="Codex", suffix="codex")
    assert pm.get(variant).primary_target is None


@pytest.mark.asyncio
async def test_workbench_skips_a_variant_that_vanishes_while_loading(pm, main_id, monkeypatch):
    # 重新翻译导入时孪生项目目录会先删后建；这时打开工作台不该整页 404
    variant = article_variants.create_variant(pm, main_id, kind="claude", label="Codex", suffix="codex")
    real_get = pm.get

    def flaky_get(project_id):
        if project_id == variant:
            raise FileNotFoundError(project_id)
        return real_get(project_id)

    monkeypatch.setattr(pm, "get", flaky_get)
    data = await workbench.get_workbench(main_id, pm, FakeStatus())
    assert data["variants"] == []


@pytest.mark.parametrize("source", [".", "https://x.com/SemiAnalysis_/status/2122439949907841067"])
def test_punctuation_or_link_only_paragraph_is_kept_as_is(pm, main_id, source):
    # 原网页残留的一个「.」，或嵌入推文拆出来的裸链接：Agent 稿里没有对应块，也不该算缺译
    section = pm.get_sections(main_id)[-1]
    last = section.paragraphs[-1]
    section.paragraphs.append(last.model_copy(deep=True, update={"id": "pdot", "index": last.index + 1, "source": source}))
    pm._save_section(main_id, section)
    variant = article_variants.import_claude_translation(
        pm, main_id, zh_markdown=ZH_FULL, en_markdown=EN_FULL, agent="codex")["variant_id"]
    paragraph = next(p for s in pm.get_sections(variant) for p in s.paragraphs if p.id == "pdot")
    assert paragraph.latest_translation(non_empty=True).text == source
