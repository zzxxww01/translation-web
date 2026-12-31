"""Integration checks for targeted repairs using real project files and a local runner double."""
import json
from types import SimpleNamespace as NS

import pytest
from fastapi import Response

from src.api.routers import automation, publications, review, review_producers, wechat_articles as wa
from src.core.models import InlineElement, Paragraph, ProjectMeta, ProjectStatus, Section
from src.core.models.project import ArticleMetadata
from src.core.project import ProjectManager
from src.services import article_sent, article_variants, longform_repair as lr
from src.services.semianalysis import MODEL, Queue, digest

URL = "https://newsletter.semianalysis.com/p/chips"
LINK = "https://example.org/chips"
TITLE = "How chips work"
LABEL = "A closer look at 2026"
TARGET = "[[[LINK_1|细看 2026 年的市场]]]"


class Runner:
    def __init__(self):
        self.jobs = {}
        self.values = {"g1": "芯片如何工作", "g2": TARGET}
        self.original = ""

    def _json(self, method, path):
        assert (method, path) == ("GET", "/runs")
        return list(self.jobs.values())

    def start(self, **kwargs):
        assert kwargs["harness"] == "codex" and kwargs["model"] == "gpt-6.3-astra"
        assert b"<pre>" in kwargs["html"] and "润色" in kwargs["message"]
        rid = f"repair-{len(self.jobs) + 1}"
        self.jobs[rid] = {**kwargs, "id": rid, "skill": lr.SKILL, "status": "idle",
                          "actual_model": MODEL, "result_ok": True}
        return self.jobs[rid]

    def run(self, rid):
        return self.jobs[rid]

    def files(self, rid):
        if rid == "source":
            return [{"path": f"output/{lang}.md", "mtime": 12} for lang in ("zh", "en")]
        return [{"path": "output/repair.json"}]

    def read(self, rid, filename):
        if rid == "source":
            assert filename == "output/zh.md"
            return self.original
        assert filename == "output/repair.json"
        return json.dumps(self.values)


@pytest.fixture
def env(tmp_path, monkeypatch):
    pm = ProjectManager(projects_path=tmp_path / "projects")
    meta = ProjectMeta(id="chips", title="Chip outlook", title_translation="芯片展望", source_file="source.md",
                       status=ProjectStatus.REVIEWING, metadata=ArticleMetadata(original_url=URL))
    anchor = InlineElement(type="link", text=LABEL, start=0, end=len(LABEL), href=LINK, span_id="LINK_1")
    p = Paragraph(id="link", index=12, source=LABEL, inline_elements=[anchor],
                  parent_inline_elements=[anchor], expected_tokens=["LINK_1"])
    p.add_translation(f"[{LABEL}]({LINK})", "claude")
    manual = Paragraph(id="manual", index=18, source="A human reviewed this sentence.")
    manual.add_translation("这句话已由人工审校。", "manual")
    s = Section(section_id="s1", title=TITLE, title_translation=TITLE, paragraphs=[p, manual])
    meta.update_progress([s])
    pm.save_meta(meta)
    pm._save_section(meta.id, s)
    q, runner = Queue(tmp_path / "queue.json"), Runner()
    for module in (wa, publications, review_producers):
        monkeypatch.setattr(module, "get_project_manager", lambda: pm)
    monkeypatch.setattr(automation, "get_skill_runner", lambda: runner)
    monkeypatch.setattr(publications, "queue", lambda: q)
    monkeypatch.setattr(publications, "get_substack_library", lambda: NS(posts=lambda: []))
    return pm, q, runner


def test_full_count_is_checked_before_wechat_and_review_is_not_duplicated(env):
    pm, q, runner = env
    summary = pm.get_translation_summary("chips")
    assert summary.translated_paragraphs == summary.total_paragraphs == 2
    before = pm.get_sections("chips")[0].paragraphs[1]
    wa.prepare_all()
    assert wa.preview("chips", Response()) == {"state": "repairing", "total": 2}
    assert not q.items()
    # A restart can occur between creating a remote run and saving the local run id.
    lr._path(pm, "chips").unlink()
    wa.prepare_all()
    assert len(runner.jobs) == 1
    wa.prepare_all()
    item = q.items()["chips"]
    assert item["repair_count"] == 2 and item["repair_run"] == "repair-1"
    assert lr.record(pm, "chips")["state"] == "done"
    after = pm.get_sections("chips")[0]
    assert after.paragraphs[1] == before and after.title_translation == "芯片如何工作"
    assert after.paragraphs[0].has_export_ready_translation()
    assert after.paragraphs[0].latest_translation().model == MODEL
    key = "sa-" + digest("chips")
    md = q.result(key, item["revision"])["text"]
    assert f"[细看 2026 年的市场]({LINK})" in md and LABEL not in md
    wa.prepare_all()
    assert wa.preview("chips", Response(), key, item["revision"], True)["state"] == "ready"
    q.mark(key, digest(item), True)
    wa.prepare_all()
    assert q.items()["chips"]["done"] and len(runner.jobs) == 1


def test_desk_reader_uses_the_same_saved_edit_as_the_wechat_preview(env, monkeypatch):
    pm, q, _ = env
    q.request("chips", URL)
    q.update("chips", project="chips")
    item = q.finish("chips", "# 原定稿\n\n正文", "chips", 2)
    key, rev = "sa-" + digest("chips"), item["revision"]
    monkeypatch.setattr(wa, "_body_edited", lambda *args: False)
    before = review.prepared_result(key, rev, Response())
    assert "原定稿" in before["text"]
    monkeypatch.setattr(wa, "_body_edited", lambda *args: True)
    monkeypatch.setattr(pm.project_export_service, "export_markdown",
                        lambda pid, preview_only: "# 人工修改后\n\n最新正文" if preview_only and pid == "chips" else "")
    current = review.prepared_result(key, rev, Response())
    assert current["text"] == wa._source("chips", key, rev)[1]() == "# 人工修改后\n\n最新正文"
    assert current["version"] != before["version"]
    assert q.result(key, rev)["text"] == before["text"]


def test_missing_document_title_blank_body_and_inflight_human_edit(env):
    pm, q, runner = env
    pm.merge_meta_fields("chips", fields={"title_translation": None})
    section = pm.get_sections("chips")[0]
    section.title_translation = "芯片如何工作"
    p = section.paragraphs[0]
    p.translations.clear()
    pm._save_section("chips", section)
    assert pm.get_translation_summary("chips").translated_paragraphs == 1
    runner.values["g1"] = "芯片展望"
    wa.prepare_all()
    assert lr.record(pm, "chips")["count"] == 2
    p.confirmed, p.confirmed_tokenized = "人工译文", "[[[LINK_1|人工译文]]]"
    pm._save_section("chips", section)
    wa.prepare_all()
    assert len(runner.jobs) == 2
    runner.values = {"g1": "芯片展望"}
    wa.prepare_all()
    assert pm.get("chips").title_translation == "芯片展望"
    assert pm.get_sections("chips")[0].paragraphs[0].confirmed == "人工译文"
    assert q.items()["chips"]["repair_count"] == 1


def test_invalid_output_is_not_partially_applied_and_retries_stop(env, monkeypatch):
    pm, _, runner = env
    now = [1000.0]
    monkeypatch.setattr(lr, "time", NS(time=lambda: now[0]))
    before = pm.get_sections("chips")
    for i in range(3):
        assert lr.advance(pm, "chips", "chips", runner) == "running"
        if i == 0:
            runner.jobs["repair-1"]["actual_model"] = "wrong-model"
        if i == 1:
            runner.values["g2"] = "缺少链接标记 2026"
        if i == 2:
            runner.values["g2"] = TARGET.replace("2026", "2027")
        assert lr.advance(pm, "chips", "chips", runner) == ("attention" if i == 2 else "running")
        assert pm.get_sections("chips") == before
        if i < 2:
            assert lr.advance(pm, "chips", "chips", runner) == "running"
            assert len(runner.jobs) == i + 1
        now[0] += 300
    assert lr.advance(pm, "chips", "chips", runner) == "attention" and len(runner.jobs) == 3


def test_preserve_protected_cancelled_sent_and_non_primary_versions(env, monkeypatch):
    pm, _, runner = env
    assert not lr.eligible(NS(total_paragraphs=5, translated_paragraphs=0, status=ProjectStatus.CREATED))
    s = pm.get_sections("chips")[0]
    s.title_translation = "芯片如何工作"
    s.paragraphs[0].add_translation(LABEL, "manual")
    pm._save_section("chips", s)
    assert lr.advance(pm, "chips", "chips", runner) == "protected"
    pm.merge_meta_fields("chips", fields={"primary_target": "new"})
    assert lr.advance(pm, "chips", "chips", runner) == "paused"
    pm.merge_meta_fields("chips", fields={"primary_target": None})
    article_sent.mark(pm, "chips", "chips")
    assert lr.advance(pm, "chips", "chips", runner) == "paused"
    article_sent.clear(pm, "chips")
    monkeypatch.setattr(lr.runs, "is_cancelled", lambda pid: True)
    assert lr.advance(pm, "chips", "chips", runner) == "paused"
    assert not runner.jobs


@pytest.mark.asyncio
async def test_slack_waits_for_the_repaired_copy(env, monkeypatch):
    pm, q, runner = env
    monkeypatch.setattr(publications, "slack_match", lambda target: None)
    work = NS(target=URL)
    pending = await review_producers._article(work, {"project": "chips"})
    assert pending["state"] == "running" and "补译" in pending["message"]
    result = await review_producers._article(work, pending)
    assert result["state"] == "ready" and len(runner.jobs) == 1
    assert not lr.plan(pm.get("chips"), pm.get_sections("chips"))


def test_new_codex_edition_keeps_rich_markdown_outside_the_repaired_lines(env, monkeypatch):
    pm, q, runner = env
    extra = "[![图示](https://example.org/img.png)](https://example.org/details)"
    runner.original = f"# 芯片展望\n\n## {TITLE}\n\n[{LABEL}]({LINK})\n\n这句话已由人工审校。\n\n{extra}"
    runner.jobs["source"] = dict(status="idle", model=MODEL, actual_model=MODEL, skill=lr.SKILL,
                                 harness="codex", result_ok=True)
    article_variants._write_import_record(pm, "chips", {"run_id": "source", "model": MODEL})
    store = {"chips": {"codex": {"run_id": "source", "variant_id": "chips", "status": "done"}}}
    monkeypatch.setattr(automation, "get_agent_store", lambda: store)
    q.request("chips", URL)
    q.update("chips", state="running", project="chips", run="source")
    publications.check(q, "chips", q.items()["chips"])
    assert q.items()["chips"]["state"] == "running"
    publications.check(q, "chips", q.items()["chips"])
    item = q.items()["chips"]
    assert item["state"] == "ready" and item["repair_count"] == 2, item
    final = q.result("sa-" + digest("chips"), item["revision"])["text"]
    assert final == runner.original.replace(TITLE, "芯片如何工作").replace(LABEL, "细看 2026 年的市场")


def test_blank_body_repaired_after_interrupted_run(env):
    pm, q, runner = env
    pm.merge_meta_fields("chips", fields={"status": ProjectStatus.IN_PROGRESS})
    s = pm.get_sections("chips")[0]
    s.paragraphs[0].translations.clear()
    pm._save_section("chips", s)
    wa.prepare_all()
    assert runner.jobs and not q.items()
    wa.prepare_all()
    assert q.items()["chips"]["repair_count"] == 2
    assert pm.get_translation_summary("chips").translated_paragraphs == 2


def test_user_finished_while_waiting_and_stale_job_cannot_replace_their_text(env):
    pm, _, runner = env
    wa.prepare_all()
    s = pm.get_sections("chips")[0]
    s.title_translation = "我的标题"
    s.paragraphs[0].add_translation("直接审校 2026", "manual", tokenized_text="[[[LINK_1|直接审校 2026]]]")
    pm._save_section("chips", s)
    wa.prepare_all()
    assert lr.record(pm, "chips")["state"] == "superseded"
    assert wa.preview("chips", Response())["state"] == "ready"
    assert pm.get_sections("chips") == [s] and len(runner.jobs) == 1


def test_reject_injected_links_and_changed_math():
    formula = r"\sum x"
    span = InlineElement(type="math", text=formula, start=0, end=len(formula), span_id="MATH_1")
    gap = NS(source=r"[[[MATH_1|\sum x]]] is used at https://example.org")
    good = r"[[[MATH_1|\sum x]]] 用于 https://example.org"
    assert lr._check(gap, good, [span]) == good
    for bad in (good + " https://other.test", good.replace("sum", "max"), good + " <script>"):
        with pytest.raises(ValueError):
            lr._check(gap, bad, [span])


def test_preserve_exact_technical_labels_but_repair_missing_or_untranslated_prose(env):
    pm, _, _ = env
    s = pm.get_sections("chips")[0]
    s.title = s.title_translation = "High-NA EUV"
    p = Paragraph(id="label", index=7, source="2. FLOPs")
    p.add_translation(p.source, "codex")
    s.paragraphs = [p]
    assert not lr.plan(pm.get("chips"), [s])
    s.title_translation = None
    p.source = "2. FLOPs are increasing."
    p.add_translation(p.source, "codex")
    assert [g.kind for g in lr.plan(pm.get("chips"), [s])] == ["section_title", "body"]


def test_technical_heading_can_go_directly_to_layout_but_a_linked_article_needs_translation(env):
    pm, q, runner = env
    s = pm.get_sections("chips")[0]
    s.title = s.title_translation = "FlexAttention API"
    assert [g.kind for g in lr.plan(pm.get("chips"), [s])] == ["body"]
    s.paragraphs[0].add_translation("细看 2026 年的市场", "codex", tokenized_text=TARGET)
    pm._save_section("chips", s)
    wa.prepare_all()
    assert not runner.jobs and wa.preview("chips", Response())["state"] == "ready"
    s.title = s.title_translation = "Why developers use the FlexAttention API"
    assert [g.kind for g in lr.plan(pm.get("chips"), [s])] == ["section_title"]


def test_complete_article_does_one_local_coverage_check_without_model_work(env, monkeypatch):
    pm, _, runner = env
    s = pm.get_sections("chips")[0]
    s.title_translation = "芯片如何工作"
    s.paragraphs[0].add_translation("细看 2026 年的市场", "codex", tokenized_text=TARGET)
    pm._save_section("chips", s)
    from unittest.mock import Mock
    check = Mock(wraps=lr.build_translation_completeness)
    monkeypatch.setattr(lr, "build_translation_completeness", check)
    assert lr.advance(pm, "chips", "chips", runner) == "complete"
    check.assert_called_once()
    assert not runner.jobs


def test_an_unrelated_edit_survives_patching_the_original(env):
    pm, _, runner = env
    article_variants._write_import_record(pm, "chips", {"run_id": "source", "model": MODEL})
    s = pm.get_sections("chips")[0]
    s.paragraphs.append(Paragraph(id="final", index=19, source="A conclusion."))
    s.paragraphs[-1].add_translation("原来的结论。", "codex")
    pm._save_section("chips", s)
    assert lr.advance(pm, "chips", "chips", runner) == "running"
    s.paragraphs[-1].confirmed = "新的人工结论。"
    pm._save_section("chips", s)
    assert lr.advance(pm, "chips", "chips", runner) == "done"
    raw = f"# 芯片展望\n\n## {TITLE}\n\n[{LABEL}]({LINK})\n\n这句话已由人工审校。\n\n原来的结论。"
    final, count = lr.patched_markdown(pm, "chips", "source", raw)
    assert count == 2 and "新的人工结论。" in final and "原来的结论。" not in final
    with pytest.raises(ValueError, match="figures"):
        lr.patched_markdown(pm, "chips", "source", raw + "\n\n![](https://example.org/image.png)")


def test_month_spelled_in_prose_can_be_localized_but_not_invented():
    gap = lr.Gap("body", "s", "p", "Prices from August, 2025 for 12 GPUs.", "", "", "", "")
    text = "12 块 GPU 的价格取自 2025 年 8 月。"
    assert lr._check(gap, text, []) == text
    for bad in ("12 块 GPU 的价格取自 2025 年 9 月。", "8 块 GPU 的价格取自 2025 年 12 月。",
                "12 块 GPU 的价格取自 2026 年 8 月。"):
        with pytest.raises(ValueError):
            lr._check(gap, bad, [])


def test_historical_completed_primary_is_in_library_once_and_stale_copy_fails(env):
    pm, q, runner = env
    section = pm.get_sections("chips")[0]
    section.title_translation = "芯片是如何工作的"
    section.paragraphs[0].add_translation("细看 2026 年的市场", "human", tokenized_text=TARGET)
    pm._save_section("chips", section)
    wa.prepare_all()
    assert not q.items() and not runner.jobs
    row, = wa.history(q, [])
    output, = row["production"]
    assert row["historyOnly"] and row["title"] == "芯片展望"
    assert not wa.history(q, [row])
    assert wa._current("chips", row["id"], output["key"])["state"] == "ready"
    pm.merge_meta_fields("chips", fields={"title_translation": "我手改的标题"})
    with pytest.raises(wa.HTTPException) as exc:
        wa._current("chips", row["id"], output["key"])
    assert exc.value.status_code == 409
    wa.prepare_all()
    assert wa.history(q, [])[0]["title"] == "我手改的标题"
    article_sent.mark(pm, "chips", "chips")
    assert wa.history(q, []) == []


def test_publication_edited_heading_wins_over_richer_immutable_copy(env):
    pm, q, runner = env
    wa.prepare_all()
    wa.prepare_all()
    row, = q.present([])
    item = q.items()["chips"]
    assert "补译" in row["production"][0]["label"]
    key, output = row["id"], item["revision"]
    assert "芯片展望" in wa.review_text("chips", key, output)["text"]
    pm.merge_meta_fields("chips", fields={"title_translation": "人工修改的标题"})
    assert "人工修改的标题" in wa.review_text("chips", key, output)["text"]
    assert "人工修改的标题" not in q.result(key, output)["text"]


def test_polished_reading_card_missing_from_editor_is_repaired_only_once(env):
    from src.services import reading_cards

    pm, q, runner = env
    text = "# 人工标题\n\n原有手改。\n\n#### [A closer look at 2026](" + URL + ")\n\n" + \
        "#### [完整中文](" + URL + ")\n\n[English prose stays here](" + URL + ")\n\n![图片](https://example.org/a.jpg)\n"
    runner.values = {"g1": "细看 2026 年的市场"}
    meta = pm.get("chips")
    root = wa.root()
    token = digest(text)
    load = lambda: text
    reading_cards.advance(root, token, load, lambda: meta, lambda: runner)
    assert len(runner.jobs) == 1
    reading_cards.advance(root, token, load, lambda: meta, lambda: runner)
    rev, get = reading_cards.edition(root, token, load)
    assert rev != token
    assert get() == text.replace("A closer look at 2026", "细看 2026 年的市场")
    reading_cards.advance(root, token, lambda: pytest.fail("already checked"), lambda: meta, lambda: runner)
    assert len(runner.jobs) == 1
    assert reading_cards.edition(root, digest("manual"), lambda: "manual")[1]() == "manual"
    with pytest.raises(ValueError):
        reading_cards.edition(root, token, lambda: "manual")[1]()


def test_reading_cards_never_change_link_destinations_or_technical_tokens(env):
    from src.services import reading_cards

    pm, q, runner = env
    links = ["High-NA EUV", "Claude 4", "AI GPU CPU", "完整中文", "Cerebras — Faster Tokens Please"]
    source = "\n".join(f"#### [{name}]({URL})" for name in links)
    source += "\n\n#### [Outside newsletter reference](https://example.com/p/abc)"
    assert [g.source for g in reading_cards.gaps(source)] == [links[-1]]
    for invalid in ("注入](https://wrong.com)[", "正文[链接]", "换成 5 个"):
        with pytest.raises(ValueError):
            reading_cards.replace(source, [invalid])
