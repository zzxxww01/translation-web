from types import SimpleNamespace as NS

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pyvips as vips
import pytest

from src.api.routers import wechat_articles as wa
from src.core.project_export_service import ExportBlockedError
from src.services import semianalysis, wechat_editions as ed, wechat_images as wi


def raster(color="red"):
    image = vips.Image.black(30, 20) + ([255, 0, 0] if color == "red" else [0, 0, 255])
    return image.cast("uchar").pngsave_buffer()


def test_still_and_animation_validation(monkeypatch):
    assert wi.normalize(raster())[1] == "png"
    with pytest.raises(ValueError):
        wi.normalize(b"<html>sign in</html>")
    assert wi.NAME.fullmatch("f" * 64 + ".gif")
    assert not wi.NAME.fullmatch("../" + "f" * 64 + ".gif")
    with pytest.raises(ValueError):
        wi._source(None, "demo", "file:///etc/passwd")
    with pytest.raises(ValueError):
        wi._source(None, "demo", "data:image/svg+xml;base64,QQ==")
    noisy = vips.Image.gaussnoise(120, 360, mean=127, sigma=40).cast("uchar").copy()
    noisy.set_type(vips.GValue.array_int_type, "delay", [250, 90, 190])
    noisy.set_type(vips.GValue.gint_type, "loop", 0)
    raw = noisy.gifsave_buffer(page_height=120)
    assert wi.normalize(raw) == (raw, "gif")
    monkeypatch.setattr(wi, "MAX_GIF", int(len(raw) * .7))
    data, kind = wi.normalize(raw)
    image = vips.Image.gifload_buffer(data)
    assert kind == "gif" and image.get("loop") == 0
    assert image.get("delay") == [250, 90, 190]


def test_incomplete_figures_resume_without_redownloading_or_issuing_tokens(tmp_path, monkeypatch):
    requests = []
    def fetch(url, **kwargs):
        requests.append(url)
        if url.endswith("bad") and requests.count(url) == 1:
            raise TimeoutError()
        return raster("blue" if url.endswith("bad") else "red"), {}
    monkeypatch.setattr(wi, "fetch_public_bytes", fetch)
    source = "# 稿件\n\n## 小节\n\n![](https://ex.com/ok) ![](https://ex.com/bad) ![](https://ex.com/ok)"
    ed.prepare(tmp_path, None, "p", "a", lambda: source)
    task = ed.lookup(tmp_path, "a")
    assert task["state"] == "retry" and task["processed"] == 2 and "html" not in task
    monkeypatch.setattr(ed.time, "time", lambda: task["after"] + 5)
    ed.prepare(tmp_path, None, "p", "a", lambda: source)
    ed.prepare(tmp_path, None, "p", "a", lambda: pytest.fail("should be cached"))
    assert requests.count("https://ex.com/ok") == 1
    ready = ed.lookup(tmp_path, "a")
    assert ready["state"] == "ready" and ready["total"] == 3
    assert len(set(ready["images"])) == 2 and ready["html"].count("<img ") == 3
    assert "ex.com" not in ready["html"]
    assert not (tmp_path / "grants").exists()
    token = wi.grant(tmp_path, ready["images"][:1])
    assert wi.redeem(tmp_path, token, ready["images"][0]).exists()
    for name in ("../anything", ready["images"][1]):
        with pytest.raises(FileNotFoundError):
            wi.redeem(tmp_path, token, name)
    monkeypatch.setattr(ed.time, "time", lambda: task["after"] + wi.LIFETIME + 10)
    with pytest.raises(FileNotFoundError):
        wi.redeem(tmp_path, token, ready["images"][0])


def test_layout_safety_and_export_block(tmp_path):
    text = """# 标题

<img src="https://example.org/img" onerror="no()" srcset="something" style="background:url(x)">

<video poster="hidden"></video><script>bad</script><a href="file:///bad">文本</a>
"""
    html = str(ed.layout(text))
    assert "文本" in html and "标题" in html
    assert all(word not in html for word in ("script", "onerror", "srcset", "url(", "file://", "video"))
    def blocked():
        raise ExportBlockedError("blocked")
    ed.prepare(tmp_path, None, "p", "a", blocked)
    assert ed.lookup(tmp_path, "a")["state"] == "blocked"


def test_review_grants_only_current_copy_and_handles_done(monkeypatch, tmp_path):
    q = semianalysis.Queue(tmp_path / "queue.json")
    q.request("test", "https://newsletter.semianalysis.com/p/test")
    q.update("test", project="p")
    q.finish("test", "# 中文稿\n\n![示例](https://ex.com/p.png)", "v", 2)
    pm = NS(list_summaries=lambda **kwargs: [], _project_dir=lambda pid: tmp_path / pid)
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wi, "fetch_public_bytes", lambda *a, **kw: (raster(), {}))
    wa.prepare_all()
    entry, = q.present([])
    params = dict(key=entry["id"], output=entry["production"][0]["key"])
    app = FastAPI()
    app.include_router(wa.router)
    client = TestClient(app)
    url = "/api/wechat/articles/p"
    assert "html" not in client.get(url, params=params).json()
    result = client.get(url, params=dict(params, full="true")).json()
    assert result["state"] == "ready" and "中文稿" in result["html"]
    assert not (wa.root() / "grants").exists()
    src = result["html"].split('src="')[1].split('"')[0]
    assert client.get(src).headers["content-type"] == "image/png"
    assert client.post(url + "/copy", params=params, json=dict(version="0"*32)).status_code == 409
    version = dict(version=result["version"])
    grant = client.post(url + "/copy", params=params, json=version).json()
    headers = {"X-WX-File": src.split("/")[-1], "X-WX-Ticket": grant["ticket"]}
    assert client.get("/internal/wechat-figure").status_code == 404
    assert client.get("/internal/wechat-figure", headers=headers).content == client.get(src).content
    assert client.head("/internal/wechat-figure", headers=headers).status_code == 200
    assert client.post("/internal/wechat-figure", headers=headers).status_code == 405
    q.mark(entry["id"], entry["version"], True)
    assert client.post(url + "/copy", params=params, json=version).status_code == 409
    assert not q.items()["test"].get("sent")


def test_new_manual_and_slack_primary_rebuild_after_edits(tmp_path, monkeypatch):
    (tmp_path / "meta.json").write_text("{}")
    section = tmp_path / "sections" / "1"
    section.mkdir(parents=True)
    data = section / "meta.json"
    data.write_text("one")
    q = semianalysis.Queue(tmp_path / "jobs.json")
    visible = NS(id="p", primary_target="v", variant_of=None)
    variant = NS(id="v", primary_target=None, variant_of="p")
    pm = NS(list_summaries=lambda **kwargs: [visible, variant], _project_dir=lambda pid: tmp_path,
            get_translation_summary=lambda pid: NS(total_paragraphs=3, translated_paragraphs=3),
            project_export_service=NS(export_markdown=lambda pid, preview_only: data.read_text()))
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wa.article_sent, "read", lambda *args: None)
    wa.prepare_all()
    first = wa._current("v", "", "")
    assert first["state"] == "ready"
    data.write_text("two revised")
    assert wa._current("v", "", "")["state"] == "pending"
    wa.prepare_all()
    assert wa._current("v", "", "")["version"] != first["version"]
    monkeypatch.setattr(wa.review, "_current", lambda: (None, {}))
    monkeypatch.setattr(wa.review_preparation, "resolve", lambda *a: (NS(kind="article"), dict(project="v")))
    assert wa._current("v", "review", "key")["state"] == "ready"


def test_desk_uses_current_heading_without_requiring_second_body_copy_for_title_only_edits():
    from src.api.routers.wechat_articles import _layout_info

    def preview(title, change="body", suggested=None):
        return _layout_info({"state": "ready", "total": 1, "version": title,
                             "html": '<section style="margin:0">\n<h1><span>' + title +
                                     '</span></h1><p>' + change + '</p><h1>Second</h1></section>'}, suggested)
    a = preview("A &amp; B")
    b = preview("New")
    c = preview("New", "edited")
    assert a["heading"] == "A & B" and a["imageCount"] == 1
    assert a["titleStamp"] != b["titleStamp"] == c["titleStamp"]
    assert a["bodyStamp"] == b["bodyStamp"] != c["bodyStamp"]
    suggestion = {"original": "A & B", "title": "Short"}
    assert preview("A &amp; B", suggested=suggestion)["heading"] == "Short"
    assert preview("User edit", suggested=suggestion)["heading"] == "User edit"
    assert _layout_info({"state": "preparing"}) == {"state": "preparing"}


def test_private_archive_is_copyable_only_with_owner_and_current_markdown(monkeypatch, tmp_path):
    from threading import Lock
    from src.api.routers.substack import _desk_editions
    from src.core.file_utils import write_json_atomic
    from src.services import review_delivery

    pm = NS(list_summaries=lambda **kwargs: [])
    q = semianalysis.Queue(tmp_path / "queue.json")
    desk = NS(path=tmp_path / "owner", lock=Lock(), rows={}, items=lambda _: [])
    shelf = desk.path / "delivery" / "shelf"
    shelf.mkdir(parents=True)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.review, "_current", lambda: (desk, {}))
    monkeypatch.setattr(wa.review, "cached_desk", lambda: desk)
    monkeypatch.setattr(wa.review.review_preparation, "present", lambda *_: [])
    monkeypatch.setattr(wa.review.monthly_agent, "summary", lambda *_: None)
    slug = "example"
    key = "archive-" + semianalysis.digest(slug)
    text = "# 这份手改过\n\n保留，作为独立历史副本。"
    rev = semianalysis.digest(text)
    article = shelf / (rev + ".md")
    article.write_text(text, encoding="utf-8")
    item = dict(project=key, revision=rev, date="2026-12-01", title="这份手改过", images=0,
                originalTitle="Example", url="https://newsletter.semianalysis.com/p/" + slug, label="留存译稿")
    write_json_atomic(shelf / "index.json", [item])
    assert not wa.history(q, [], desk=desk)
    assert _desk_editions(pm) == {}
    ed.prepare(wa.root(), pm, key, rev, lambda: text)
    assert _desk_editions(pm)[slug].task == key
    assert _desk_editions(pm)[slug].kind == "saved"
    assert not wa.history(q, [])  # Slack disconnected or a different account.
    row, = wa.history(q, [], desk=desk)
    assert row["id"] == key and row["historyOnly"] and row["production"][0]["key"] == rev
    assert row["archiveKind"] == "saved" and "sentProject" not in row
    assert wa.layouts([row], {})[key]["heading"] == "这份手改过"
    app = FastAPI()
    app.include_router(wa.router)
    app.include_router(wa.review.router)
    client = TestClient(app)
    params = {"key": key, "output": rev}
    base = "/api/wechat/articles/" + key
    assert client.get(base, params=dict(params, key="archive-other")).status_code == 409
    result = client.get(base, params=dict(params, full="true")).json()
    assert "手改过" in result["html"]
    link = f"/review/followups/{key}/result/{rev}"
    assert client.get(link).json()["text"] == text
    payload = dict(version=result["version"])
    assert client.post(base + "/copy", params=params, json=payload).status_code == 200
    change = dict(owner=review_delivery.digest(desk.path.name), key=key, platform="wechat", step="title", stamp=rev)
    assert client.post("/review/usage", json=change).json()["wechat"]["title"]["stamp"] == rev
    assert client.post("/review/usage", json=dict(change, owner="0"*24)).status_code == 409
    assert not q.items() and article.read_text(encoding="utf-8") == text
    write_json_atomic(shelf / "index.json", [dict(item, archiveKind="translated")])
    assert wa.history(q, [], desk=desk)[0]["archiveKind"] == "translated"
    write_json_atomic(shelf / "index.json", [dict(item, archiveKind="library")])
    edition, = wa.history(q, [], desk=desk)
    assert edition["archiveKind"] == "library" and edition["historyOnly"]
    assert client.get(base, params=params).status_code == 200
    write_json_atomic(shelf / "index.json", [dict(item, archiveKind="library", sentProject="my-article")])
    assert not wa.history(q, [], desk=desk)
    published = {"at": "2026-12-01T00:00:00+00:00", "digest": "old"}
    restored = dict(item, archiveKind="restored", sentProject="my-article", sentStamp=semianalysis.digest(published))
    main = NS(id="my-article", original_url=item["url"], variant_of=None, primary_target=None)
    pm.list_summaries = lambda **kwargs: [main]
    monkeypatch.setattr(wa.article_sent, "read", lambda *args: published)
    for bad in [dict(restored, sentProject="../outside"), dict(restored, archiveKind="saved"),
                dict(restored, sentStamp="stale"), dict(item, archiveKind="restored")]:
        write_json_atomic(shelf / "index.json", [bad])
        assert not wa.history(q, [], desk=desk)
        assert client.get(link).status_code in (404, 409)
    write_json_atomic(shelf / "index.json", [restored])
    copy, = wa.history(q, [], desk=desk)
    assert copy["archiveKind"] == "restored" and copy["sentProject"] == "my-article"
    assert "sentStamp" not in copy and client.get(link).json()["text"] == text
    assert client.post(base + "/copy", params=params, json=payload).status_code == 200
    main.original_url = item["url"] + "-different"
    assert not wa.history(q, [], desk=desk)
    main.original_url = item["url"]
    published["digest"] = "changed"
    assert not wa.history(q, [], desk=desk)
    assert _desk_editions(pm) == {}
    assert client.post(base + "/copy", params=params, json=payload).status_code == 409
    assert client.get(link).status_code in (404, 409)
    write_json_atomic(shelf / "index.json", [item])
    pm.list_summaries = lambda **kwargs: []
    old = desk
    desk = NS(path=tmp_path / "stranger", lock=Lock())
    assert not wa.history(q, [], desk=desk)
    assert _desk_editions(pm) == {}
    assert client.post(base + "/copy", params=params, json=payload).status_code == 409
    desk = old
    article.write_text("# 别的稿子", encoding="utf-8")
    assert _desk_editions(pm) == {}
    assert client.get(base, params=params).status_code == 409
    assert client.post(base + "/copy", params=params, json=payload).status_code == 409
    assert client.get(link).status_code in (404, 409)
    assert not wa.history(q, [], desk=desk)
    write_json_atomic(shelf / "index.json", [dict(item, revision="../outside")])
    assert not wa.history(q, [], desk=desk)


def test_fix_only_anchored_newsletter_galleries_and_scale_large_images(tmp_path):
    from urllib.parse import quote
    from src.services.article_figures import restore

    first, middle, last = [f"https://substack-post-media.s3.amazonaws.com/public/images/{i:08}-1234-abcd-1234-100000000000_"
                           + ("8200x3600.png" if i == 2 else "800x530.png") for i in range(1, 4)]
    preview = "https://substackcdn.com/image/fetch/$s_!aa!,w_1456,c_limit,f_auto/" + quote(middle, safe="")
    source = tmp_path / "source.html"
    original = f"# 中文\n\n![原图]({first})\n\n*图源：作者*"
    assert restore(source, original) == original
    source.write_text(f'<div class="body markup"><figure><img src="{first}"><img src="{preview}">'
                      f'<img src="{last}"></figure></div>', encoding="utf-8")
    complete = original.replace("\n\n*图源", f"\n\n![]({preview})\n\n![]({last})\n\n*图源")
    assert restore(source, original) == complete
    assert restore(source, complete) == complete
    assert restore(source, complete.replace(preview, middle)) == complete
    assert restore(source, original + "\n" + original) == original + "\n" + original
    for text in ("明确不配图", "行内" + original.splitlines()[2], "~~~\n" + original + "\n~~~"):
        assert restore(source, text) == text
    for bad in ("file:///secret.png", "https://substackcdn.com.evil.test/z", "https://elsewhere.test/x"):
        source.write_text(f'<div class="body markup"><figure><img src="{first}"><img src="{bad}"></figure></div>')
        assert restore(source, original) == original


def test_empty_substack_download_controls_are_replaced_only_for_matching_attachments(tmp_path):
    from src.services.article_figures import restore

    icon = "https://substackcdn.com/image/fetch/foo/https%3A%2F%2Fsubstack.com%2Fimg%2Fattachment_icon.svg"
    source = tmp_path / "source.html"
    card = (f'<div class="file-embed-wrapper"><img src="{icon}">'
            '<div class="file-embed-details-h2">5.63MB ∙ PDF file</div>'
            '<a class="file-embed-button wide" href="">Download</a>'
            '<a class="file-embed-button narrow" href="">Download</a></div>')
    html = f'<div class="body markup">{card}{card.replace("5.63MB", "24.4KB").replace("PDF", "XLSX")}</div>'
    source.write_text(html, encoding="utf-8")
    controls = "[下载]()\n\n[下载]()"
    first = f"![]({icon})\n\n光互连资料\n\n5.63 MB ∙ PDF 文件\n\n{controls}"
    second = first.replace("光互连资料", "预测模型").replace("5.63 MB ∙ PDF", "24.4 KB ∙ XLSX")
    text = f"开头\n\n{first}\n\n{second}\n\n结尾"
    clean = text.replace(controls, "如需下载，请查看原文中的附件。")
    assert restore(source, text) == clean
    assert restore(source, clean) == clean
    assert restore(source, first.replace("[下载]()", "下载")) == first.replace(controls, "如需下载，请查看原文中的附件。")
    for unchanged in (f"~~~\n{first}\n~~~", first.replace("5.63", "5.36"), first.replace("PDF", "PPTX"),
                      first.replace(icon, icon + "2"), first.replace("[下载]()", "[下载](https://example.org/a.pdf)", 1),
                      first.replace(controls, "[下载]()\n\n[查看数据]()"), f"{first}\n\n{first}"):
        assert restore(source, unchanged) == unchanged
    source.write_text(html.replace('wide" href=""', 'wide" href="https://example.org/a.pdf"'), encoding="utf-8")
    assert restore(source, text) == text
    other = card.replace('wide" href=""', 'wide" href="https://example.org/b.pdf"')
    source.write_text(f'<div class="body markup">{card}{other}</div>', encoding="utf-8")
    assert restore(source, first) == first


def test_quoted_post_uses_identical_media_id_only_for_missing_newsletter_thumbnail(monkeypatch, tmp_path):
    from src.core.public_resources import UnsafeResourceError

    original = "https://pbs.substack.com/media/ABcD0e_a-pQRs1.jpg"
    canonical = "https://pbs.twimg.com/media/ABcD0e_a-pQRs1.jpg"
    seen = []

    def fetch(url, *, timeout, max_bytes):
        assert timeout == 22 and max_bytes == wi.MAX_INPUT
        seen.append(url)
        if url == canonical:
            return raster(), "image/png"
        raise UnsafeResourceError("Resource HTTP status 403")

    monkeypatch.setattr(wi, "fetch_public_bytes", fetch)
    asset = wi.cache(tmp_path, None, "project", original)
    assert wi.cache(tmp_path, None, "project", original) == asset
    assert seen == [original, canonical]
    for url in (original + "?file=arb", original.replace("com/", "com.example/"),
                original.replace("ABcD", "../ABcD"), original.replace("ABcD", "%2fABcD")):
        seen.clear()
        with pytest.raises(UnsafeResourceError):
            wi._source(None, "project", url)
        assert seen == [url]


def test_bare_contact_address_is_kept_as_mail_not_a_relative_web_page():
    soup = ed.layout("[联系销售](Sales@example.com) 和 [联系](mailto:ops@example.org) "
                     "[相对链接](internal/doc.pdf) [假地址](admin@example.org/foo)")
    assert [link["href"] for link in soup.select("a[href]")] == ["mailto:Sales@example.com", "mailto:ops@example.org"]
    assert "相对链接" in soup.get_text() and "假地址" in soup.get_text()


def test_renaming_a_frozen_article_keeps_the_same_polished_body_and_embedded_gallery(tmp_path, monkeypatch):
    q = semianalysis.Queue(tmp_path / "jobs.json")
    q.request("test", "https://newsletter.semianalysis.com/p/test")
    q.update("test", project="story")
    body = "\n\n导语\n\n![](https://example.com/a.png)\n\n![](https://example.com/b.png)\n"
    q.finish("test", "# 原题" + body, "version", 2)
    version = tmp_path / "version"
    version.mkdir()
    (version / "meta.json").write_text("{}")
    meta = NS(title_translation="原题")
    pm = NS(get=lambda pid: meta, list_summaries=lambda **kwargs: [], _project_dir=lambda pid: tmp_path / pid,
            get_translation_summary=lambda pid: NS(total_paragraphs=3, translated_paragraphs=3),
            project_export_service=NS(export_markdown=lambda *a, **kw: "# 主编改题\n\n段落编辑器的内容"))
    monkeypatch.setattr(wa, "get_project_manager", lambda: pm)
    monkeypatch.setattr(wa.publications, "queue", lambda: q)
    monkeypatch.setattr(wi, "fetch_public_bytes", lambda url, **kw: (raster("red" if "a.png" in url else "blue"), {}))
    entry, = q.present([])
    args = ("story", entry["id"], entry["production"][0]["key"])
    wa.prepare_all()
    before = wa._layout_info(wa._current(*args))
    meta.title_translation = "主编改题"
    assert wa._current(*args)["state"] == "pending"
    wa.prepare_all()
    after = wa._layout_info(wa._current(*args))
    assert after["heading"] == "主编改题" and after["imageCount"] == 2
    assert after["bodyStamp"] == before["bodyStamp"] and after["titleStamp"] != before["titleStamp"]
    assert wa.review_text(*args)["text"] == "# 主编改题" + body
    assert q.result(*args[1:])["text"] == "# 原题" + body
    (version / "sections").mkdir()
    section = version / "sections" / "1.json"
    section.write_text("{}")
    import os
    newer = q._file("test", args[2]).stat().st_mtime_ns + 2_000_000_000
    os.utime(section, ns=(newer, newer))
    assert wa.review_text(*args)["text"] == "# 主编改题\n\n段落编辑器的内容"


def test_long_animation_has_a_bounded_frame_budget_without_losing_pauses(monkeypatch):
    pages = 639
    delays = [20, 40, 70] * 213
    image = vips.Image.gaussnoise(72, 40 * pages, mean=128, sigma=50, seed=3).cast("uchar").copy()
    image.set_type(vips.GValue.array_int_type, "delay", delays)
    image.set_type(vips.GValue.gint_type, "loop", 0)
    raw = image.gifsave_buffer(page_height=40)
    assert vips.Image.gifload_buffer(raw).get_n_pages() == pages
    assert wi.normalize(raw) == (raw, "gif")
    monkeypatch.setattr(wi, "MAX_GIF", int(len(raw) * .8))
    encoded, ext = wi.normalize(raw)
    assert ext == "gif" and len(encoded) <= wi.MAX_GIF
    assert vips.Image.gifload_buffer(encoded).get("delay") == delays
    for w, h, count in [(8, 8, 1001), (1200, 720, 639)]:
        oversized = NS(width=w, get_page_height=lambda: h, get_n_pages=lambda: count)
        with pytest.raises(ValueError, match="Animation too large"):
            wi._gif(raw, oversized)
