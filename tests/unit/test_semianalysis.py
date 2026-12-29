from types import SimpleNamespace as NS

import pytest

from src.services import semianalysis as sa
from src.services.review_actions import Conflict


def post(slug, day=22):
    return NS(slug=slug, title=slug, zh_title="", post_date=f"2026-12-{day}T00:00:00Z",
              url="https://newsletter.semianalysis.com/p/" + slug)


@pytest.fixture
def queue(tmp_path):
    q = sa.Queue(tmp_path / "jobs.json")
    q.discover([post("existing", 20)])
    return q


def test_cold_start_and_new_publications_survive_restarts(queue):
    assert queue.items() == {}
    old, new, renamed = post("late-history", 10), post("new"), post("second")
    other = post("other")
    other.url = "https://newsletter.semianalysis.com.example.org/p/other"
    queue.discover([new, old, other, renamed])
    queue.update("new", project="proj", state="running", run="r")
    q2 = sa.Queue(queue.path)
    q2.discover([new, renamed, post("existing", 20)])
    assert set(q2.items()) == {"new", "second"}
    assert q2.items()["new"]["run"] == "r"
    assert q2.owns(new.url + "?utm_source=slack")
    assert not q2.owns(other.url)
    assert not q2.owns(post("existing", 20).url)


def test_only_committed_review_copy_is_exposed(queue):
    queue.discover([post("a")])
    row, = queue.present([])
    key = row["id"]
    with pytest.raises(Conflict):
        queue.result(key, "outdated")
    queue.update("a", project="p", run="r", state="running")
    text = "# 中文标题\n\n## 小节\n\n数字 12 [链接](https://example.com)"
    queue.finish("a", text, "p--codex", 3)
    ready, = queue.present([])
    assert ready["title"] == "中文标题"
    output, = ready["production"]
    assert output["state"] == "ready"
    assert queue.result(key, output["key"])["text"] == text
    with pytest.raises(Conflict):
        queue.mark(key, row["version"], True)
    done = queue.mark(key, ready["version"], True)
    assert done["state"] == "done"
    with pytest.raises(Conflict):
        queue.result(key, output["key"])
    assert queue.mark(key, done["version"], False)["state"] == "open"
    with pytest.raises(KeyError):
        queue.result("sa-../../x", output["key"])


def test_slack_reference_does_not_duplicate_work(queue):
    queue.discover([post("a")])
    link = post("a").url + "?utm_medium=slack"
    item = {"kind": "article", "material": {"articles": [{"url": link}]}}
    assert len(queue.present([item])) == 1
    assert len(queue.present([dict(item, kind="dm")])) == 2


def test_runner_contract(monkeypatch, tmp_path):
    from src.services.agent_translate import SkillRunnerClient
    c = SkillRunnerClient("http://localhost", tmp_path)
    calls = []
    monkeypatch.setattr(c, "_json", lambda method, path, **kw: calls.append(kw) or ([] if method == "GET" else {"id": "r"}))
    assert c.start_article(html=b"html", filename="a.html", title="article", token="abc")["id"] == "r"
    payload = calls[-1]["data"].decode()
    for value in ("codex", "gpt-6.3-astra", "four-step-translate", "润色", "zh.md"):
        assert value in payload
    assert "翻译和润色一次完成" in payload and "链接里的文章标题" in payload
    assert "盲读" not in payload and "对照校订" not in payload
    monkeypatch.setattr(c, "_json", lambda method, path, **kw: [{"title": "SA-abc · article", "skill": "four-step-translate",
                        "harness": "codex", "model": sa.MODEL, "id": "r"}] if method == "GET" else pytest.fail("duplicate"))
    assert c.start_article(html=b"html", filename="a.html", title="article", token="abc")["id"] == "r"


def test_partial_work_files_are_not_a_delivery():
    from src.services.agent_translate import find_outputs
    interim = [{"path": "work/check/" + f + ".md", "mtime": 100} for f in ("en", "zh")]
    final = [{"path": "output/" + f + ".md", "mtime": 50} for f in ("en", "zh")]
    assert find_outputs(interim, final_only=True) is None
    assert find_outputs(final + interim, final_only=True)["zh"] == "output/zh.md"


@pytest.mark.asyncio
async def test_expired_cookie_recovers_and_does_not_block_other_articles(queue, monkeypatch):
    from src.api.routers import publications
    from src.api.middleware import APIException
    queue.discover([post("paid"), post("free")])
    hits = []

    async def launch(q, slug, item):
        hits.append(slug)
        if slug == "paid" and not item.get("failures"):
            raise APIException(error_code="COOKIE_EXPIRED")
        q.update(slug, state="ready")

    monkeypatch.setattr(publications, "launch", launch)
    await publications.process(queue)
    assert hits == ["paid", "free"] and queue.items()["paid"]["state"] == "attention"
    await publications.process(queue)
    assert hits == ["paid", "free"]
    queue.update("paid", after=0)
    await publications.process(queue)
    assert hits == ["paid", "free", "paid"]
