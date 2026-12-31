import datetime as dt

import pytest

from src.services import social_monthly as mo


def ts(date):
    return str(dt.datetime.fromisoformat(date).replace(tzinfo=mo.ZONE).timestamp())


def report(month, date="2026-12-02", who="me"):
    return dict(
        user=who,
        ts=ts(date),
        text=f"""Hi Michelle! Here’s the social media update for {month}:
*Xiaohongshu (XHS)*
• *Followers:* 13,977 (+4.4% MoM)
• *Growth:* 645 new followers
• *Top Content:* X
*WeChat*
• *Followers:* 4,865 (+15.5% MoM)
• *Top Content:* Y""",
    )


def test_match_actual_report_not_a_request_or_a_summary_or_a_different_month():
    receipts = mo.receipts(
        [
            report("November"),
            report("December", who="other"),
            report("January"),
            report("December", "2026-12-02"),
            dict(ts=ts("2026-12-04"), user="me", text="XHS 123, WeChat 456"),
        ],
        "me",
    )
    assert list(receipts) == ["2026-11"]
    assert receipts["2026-11"]["followers"] == {"x": 13977, "w": 4865}
    assert "2026-12" in mo.receipts([report("December", "2027-01-01")], "me")


def test_rollover_and_only_a_confirmed_delivery_retires_a_due_month():
    history = mo.receipts([report("November")], "me")
    assert mo.focus("2026-12-31", "2026-12", history) == "2026-12"
    assert mo.focus("2027-01-01", "2026-12", history) == "2026-12"
    assert mo.deadline("2026-12") == "2027-01-01"
    history.update(mo.receipts([report("December", "2027-01-01")], "me"))
    assert mo.focus("2027-01-01", "2026-12", history) == "2027-01"
    assert mo.deadline("2028-02") == "2028-03-01"


def test_math_from_totals_never_treat_gross_or_a_posts_follows_as_account_growth():
    data = dict(
        xFollowers=13977,
        wFollowers=4865,
        xNew=645,
        xTitle="Launch",
        xViews=15000,
        xFollows=141,
        wTitle="Inference",
        wReads=896,
    )
    output = mo.compose("2026-11", data, {"x": 13389, "w": 4212}, [], "2026-12-01")
    assert not output["missing"]
    text = output["body"]
    assert "13,977" in text and "+588" in text and "+4.4%" in text
    assert "645" in text and "141" in text and "+653" in text and "+15.5%" in text
    assert "November" in text and "Michelle" in text
    assert "13,977" in output["quick"] and "4,865" in output["quick"]
    assert not mo.receipts([dict(ts=ts("2026-12-01"), text=output["quick"], user="me")], "me")
    assert "2026-11" in mo.receipts([dict(ts=ts("2026-12-01"), text=text, user="me")], "me")


def test_partial_export_is_never_presented_as_the_winner_or_as_complete():
    data = dict(xTitle="Hardware", xViews=1204, xThrough="2026-12-06", xFollowers=13300)
    out = mo.compose("2026-12", data, {"x": 13977, "w": 4865}, [], "2027-01-01")
    assert "Top Content" not in out["body"] and "December 6" in out["body"]
    assert "-677" in out["body"] and "4,865" not in out["body"]
    assert out["missing"] and not out["quick"]
    assert not mo.compose("2027-01", {}, {}, [], "2027-01-01")["body"]


def test_best_note_is_for_the_calendar_month_only_and_uses_views():
    rows = [
        {"date": "2026-11-04", "title": "Old", "views": 9999},
        {"date": "2026-12-01", "title": "A", "views": 99, "likes": 30},
        {"date": "2026-12-02", "title": "B", "views": 100, "likes": 1},
    ]
    assert mo.best(rows, "2026-12", "2026-12-06") == {
        "xTitle": "B",
        "xViews": 100,
        "xLikes": 1,
        "xThrough": "2026-12-06",
    }
    assert not mo.best(rows, "2027-01", "2026-12-06")


def test_only_valid_fields_can_enter_the_draft():
    assert mo.clean_fields({"xFollowers": "13,977", "wLikes": 0}) == {"xFollowers": 13977, "wLikes": 0}
    for bad in (
        {"xFollowers": -1},
        {"xFollowers": True},
        {"xTitle": "<!channel>"},
        {"wTitle": "https://example.org"},
        {"unexpected": "anything"},
        {"xNew": "1.2K"},
    ):
        with pytest.raises(ValueError):
            mo.clean_fields(bad)


def make_desk(tmp_path):
    from types import SimpleNamespace
    from src.services.slack_store import SlackStore
    from src.core.file_utils import write_json_atomic

    db = SlackStore(tmp_path / "slack.db")
    db.upsert("DM", [report("November")], True)
    db.upsert("OTHER", [report("December", "2027-01-01")], True)
    db.upsert(
        "SOC",
        [
            dict(ts=ts("2026-12-10"), user="me", text="I scheduled a WeChat post"),
            dict(ts=ts("2026-12-11"), user="other", text="I have posted in WeChat"),
            dict(ts=ts("2026-12-12"), user="me", text="I have posted in Wechat:party_blob:"),
            dict(
                ts=ts("2026-12-14"), user="me", text="【Video - Demo | 小红书】 <https://xhslink.com/o/abc>"
            ),
        ],
        True,
    )
    (tmp_path / "monthly").mkdir()
    write_json_atomic(
        tmp_path / "monthly/settings.json",
        dict(owner="me", dm="DM", channel="SOC", exports=["OTHER"], start="2026-12"),
    )
    return SimpleNamespace(inbox=SimpleNamespace(db=db, auth=lambda: {"user_id": "me"}), path=tmp_path)


def test_daily_worker_deduplicates_uses_only_allowed_signals_and_refuses_stale_updates(tmp_path):
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC", "OTHER"}
    try:
        assert agent.collect(desk, allowed, "2027-01-01")
        assert not agent.collect(desk, allowed, "2027-01-01")
        v = agent.view(desk, allowed, today="2027-01-01")
        assert v["period"] == "2026-12" and v["status"] == "due"
        assert len(v["events"]) == 2 and v["base"] == {"x": 13977, "w": 4865}
        assert not agent.summary(desk, {"OTHER"})
        with pytest.raises(KeyError):
            agent.view(desk, {"DM"}, today="2027-01-01")
        data = dict(
            xFollowers=15000, wFollowers=5000, xTitle="Hardware", wTitle="Cloud", xViews=100, wReads=24
        )
        saved = agent.save(desk, allowed, v["period"], v["version"], data, today="2027-01-01")
        assert saved["status"] == "ready" and "15,000" in saved["body"]
        with pytest.raises(agent.Stale):
            agent.save(desk, allowed, v["period"], v["version"], {}, today="2027-01-01")
        db = desk.inbox.db
        db.upsert("DM", [dict(ts=ts("2027-01-01"), user="me", text=saved["body"])], True)
        assert agent.collect(desk, allowed, "2027-01-01")
        assert agent.view(desk, allowed, today="2027-01-01")["period"] == "2027-01"
        assert agent.view(desk, allowed, today="2027-01-01")["base"]["x"] == 15000
        assert agent.view(desk, allowed, "2026-12", today="2027-01-01")["status"] == "sent"
        with pytest.raises(agent.Stale):
            agent.save(desk, allowed, v["period"], saved["version"], {}, today="2027-01-01")
        db.mark_deleted("DM", [ts("2027-01-01")])
        agent.collect(desk, allowed, "2027-01-01")
        assert agent.view(desk, allowed, today="2027-01-01")["body"] == saved["body"]
        desk.inbox.auth = lambda: {"user_id": "another"}
        assert not agent.summary(desk, allowed)
    finally:
        desk.inbox.db.close()


@pytest.mark.asyncio
async def test_paste_does_not_write_or_forward_old_messages_or_accept_a_different_period():
    from src.services import monthly_import as imp

    async def good(prompt, images):
        assert "4212" not in prompt and images == []
        return {"period": "2026-12", "values": {"wReads": 521, "wTitle": "Systems", "wFollowers": 5020}}

    async def wrong(prompt, images):
        return {"period": "2026-11", "values": {"xViews": 1000}}

    text = "December WeChat 5,020 followers, top article Systems 521 reads"
    values = await imp.extract("2026-12", text, [], good)
    assert values["wReads"] == 521 and values["wFollowers"] == 5020
    with pytest.raises(ValueError):
        await imp.extract("2026-12", text, [], wrong)
    with pytest.raises(ValueError):
        await imp.extract("2026-12", text, ["https://example.org/file.png"], good)
    with pytest.raises(ValueError):
        await imp.extract("2026-12", "WeChat has 90 followers.", [], good)


def test_notes_export_maps_headers_and_ignores_formulas(tmp_path):
    from zipfile import ZipFile
    from src.services.social_reports import note_metrics

    file = tmp_path / "x.xlsx"
    with ZipFile(file, "w") as z:
        z.writestr(
            "xl/worksheets/sheet1.xml",
            """<worksheet><sheetData><row>
<c r="A1"><v>笔记标题</v></c><c r="B1"><v>首次发布时间</v></c><c r="D1"><v>曝光</v></c>
<c r="E1"><v>观看量</v></c><c r="F1"><v>评论</v></c><c r="G1"><v>涨粉</v></c></row>
<row><c r="A2"><v>Paper</v></c><c r="B2"><v>2025年03月04日10时12分11秒</v></c>
<c r="D2"><v>290</v></c><c r="E2"><v>82</v></c><c r="F2"><f>ref</f><v>20</v></c>
<c r="G2"><v>3</v></c></row></sheetData></worksheet>""",
        )
    assert note_metrics(file) == [{"title": "Paper", "date": "2025-03-04", "views": 82, "follows": 3}]


def test_real_routes_dont_touch_tasks_or_mark_copy_as_sent(tmp_path, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from src.api.routers import review
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC"}
    monkeypatch.setattr(review, "_current", lambda: (desk, allowed))
    monkeypatch.setattr(review, "_connected", lambda: True)
    monkeypatch.setattr(
        agent, "day", lambda stamp: "2027-01-01" if isinstance(stamp, float) else mo.day(stamp)
    )
    try:
        agent.collect(desk, allowed)
        app = FastAPI()
        app.include_router(review.router)
        client = TestClient(app)
        url = "/review/monthly/report"
        response = client.get(url)
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        info = response.json()
        body = dict(period=info["period"], version=info["version"], changes={"xFollowers": 15678})
        assert client.post(url, json=body).json()["status"] == "due"
        assert client.post(url, json=body).status_code == 409
        assert client.get(url + "?period=../../2026").status_code in (404, 422)
        allowed.remove("DM")
        assert client.get(url).status_code == 404
    finally:
        desk.inbox.db.close()


def test_rolling_history_needs_verified_match_and_cannot_be_misread_as_delivery():
    from src.services.social_intake import digest

    msg = dict(
        user="me",
        ts=ts("2026-08-08"),
        text="Past 30 days. Xiaohongshu Current Followers: 2,000 WeChat Followers: 105",
    )
    assert not mo.receipts([msg], "me")
    match = {msg["ts"]: digest(msg["text"])}
    assert mo.receipts([msg], "me", match)["2026-07"]["rolling"]
    msg["text"] += " corrected"
    assert not mo.receipts([msg], "me", match)


def test_preliminary_figures_cannot_become_final_just_because_a_month_ended(tmp_path):
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC"}
    try:
        agent.collect(desk, allowed, "2026-12-22")
        v = agent.view(desk, allowed, today="2026-12-22")
        fields = dict(xFollowers=15000, wFollowers=5000, xTitle="Tech", xViews=70, wTitle="World", wReads=20)
        agent.save(desk, allowed, v["period"], v["version"], fields, today="2026-12-22")
        agent.collect(desk, allowed, "2027-01-01")
        v = agent.view(desk, allowed, today="2027-01-01")
        assert v["status"] == "due" and "December 22" in v["body"]
        assert "Top Content" not in v["body"]
        finished = agent.save(desk, allowed, v["period"], v["version"], fields, today="2027-01-01")
        assert finished["status"] == "ready" and not finished["missing"]
    finally:
        desk.inbox.db.close()


@pytest.mark.asyncio
async def test_agent_summarizes_only_top_subjects_once_and_preserves_automatic_numbers(
    tmp_path, monkeypatch
):
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC"}
    monkeypatch.setattr(
        agent, "day", lambda stamp: "2027-01-01" if isinstance(stamp, float) else mo.day(stamp)
    )
    calls = []

    async def model(prompt):
        calls.append(prompt)
        assert "Tech" in prompt and "World" in prompt
        assert "13977" not in prompt and "Hi Michelle" not in prompt
        return {
            "insight": "Hardware led on XHS while global trade led on WeChat.",
            "idea": "I suggest testing a regional angle in the next post.",
        }

    try:
        agent.collect(desk, allowed)
        v = agent.view(desk, allowed)
        fields = dict(xFollowers=15000, wFollowers=5000, xTitle="Tech", xViews=70, wTitle="World", wReads=20)
        agent.save(desk, allowed, v["period"], v["version"], fields)
        await agent.run(desk, allowed, model)
        await agent.run(desk, allowed, model)
        assert len(calls) == 1
        v = agent.view(desk, allowed)
        assert "global trade" in v["body"] and "15,000" in v["body"]
        v = agent.save(desk, allowed, v["period"], v["version"], {"xTitle": "New"})
        assert "global trade" not in v["body"] and "70 views" not in v["body"]
    finally:
        desk.inbox.db.close()


def test_export_collection_both_platforms_dated_and_reversible(tmp_path):
    import os
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC"}
    folder = desk.path / "monthly/imports"
    folder.mkdir()
    wx = folder / "公众号图文分析.csv"
    wx.write_text(
        "发布时间,标题,图文阅读次数,分享次数\n2026-12-02,Paper,200,6\n2026-12-05,Best,401,20\n2026-11-01,Other,580,60\n",
        encoding="gb18030",
    )
    owners = folder / "社媒月报.csv"
    owners.write_text(
        "月份,平台,粉丝总数,热门笔记,观看量\n2026-12,小红书,15500,Report,650\n2026-12,公众号,5001,,\n",
        encoding="utf-8-sig",
    )
    for source in (owners, wx):
        os.utime(source, (float(ts("2027-01-01")),) * 2)
    try:
        agent.collect(desk, allowed, "2027-01-01")
        v = agent.view(desk, allowed, today="2027-01-01")
        assert v["status"] == "ready" and not v["missing"]
        assert v["values"]["xFollowers"] == 15500 and v["values"]["wFollowers"] == 5001
        assert (
            v["values"]["wReads"] == 401 and v["values"]["wShares"] == 20 and v["values"]["wTitle"] == "Best"
        )
        assert v["values"]["xViews"] == 650 and not agent.collect(desk, allowed, "2027-01-01")
        agent.save(desk, allowed, v["period"], v["version"], {"wFollowers": 5010}, today="2027-01-01")
        owners.write_text("月份,平台,粉丝总数\n2026-12,公众号,5123\n", encoding="utf-8")
        wx.unlink()
        agent.collect(desk, allowed, "2027-01-01")
        v = agent.view(desk, allowed, today="2027-01-01")
        assert v["values"]["wFollowers"] == 5010 and "wTitle" not in v["values"]
        assert "xFollowers" not in v["values"] and v["status"] == "due"
    finally:
        desk.inbox.db.close()


def test_scoped_slack_exports_and_explicit_stats_do_not_turn_into_receipts(tmp_path):
    from src.services import monthly_agent as agent

    desk = make_desk(tmp_path)
    fid = "F123456789"
    file = tmp_path / "blob"
    file.write_text("日期,累积关注人数,新增关注人数\n2026-12-15,4999,42\n", encoding="utf-8")
    desk.inbox.normalize_message = lambda c, m: m
    desk.inbox.file = lambda ident: (file, "", "")
    report_file = dict(
        ts=ts("2026-12-20"), user="me", text="", files=[dict(id=fid, name="微信用户分析.csv", size=100)]
    )
    lines = "2026-12 小红书月报\n粉丝总数：15,100\n热门笔记：Chips\n观看量：750"
    desk.inbox.db.upsert(
        "SOC",
        [
            report_file,
            dict(ts=ts("2027-01-01"), user="me", text=lines),
            dict(ts=ts("2027-01-02"), user="other", text=lines.replace("15,100", "16,000")),
        ],
        True,
    )
    try:
        agent.collect(desk, {"DM", "SOC"}, "2027-01-02")
        v = agent.view(desk, {"DM", "SOC"}, today="2027-01-02")
        assert v["values"]["wFollowers"] == 4999 and "wNew" not in v["values"]
        assert "公众号月末粉丝总数" in v["missing"]
        assert v["values"]["xFollowers"] == 15100 and v["values"]["xViews"] == 750
        assert "2026-12" not in v["sent"] and v["status"] == "due"
        agent.collect(desk, {"DM"}, "2027-01-02")
        assert not agent.view(desk, {"DM"}, today="2027-01-02")["values"]
    finally:
        desk.inbox.db.close()


def test_upload_normalizes_only_selected_period_and_rejects_replay(tmp_path):
    from src.services import monthly_agent as agent
    import base64

    desk = make_desk(tmp_path)
    allowed = {"DM", "SOC"}
    try:
        today = "2027-01-01"
        agent.collect(desk, allowed, today)
        v = agent.view(desk, allowed, today=today)
        csv = "月份,平台,粉丝总数,热门文章,阅读量\n2026-12,公众号,5001,Markets,100\n2026-11,公众号,10,Other,50\n"
        payload = base64.b64encode(csv.encode()).decode()
        args = (desk, allowed, v["period"], v["version"], "公众号数据.csv", payload)
        v2 = agent.import_book(*args, today=today)
        assert v2["values"]["wFollowers"] == 5001 and v2["values"]["wTitle"] == "Markets"
        assert not v2["manual"] and v2["status"] == "due"
        with pytest.raises(agent.Stale):
            agent.import_book(*args, today=today)
        assert not list((tmp_path / "monthly").glob("*.csv"))
        assert not agent.collect(desk, allowed, today)
        assert agent.view(desk, allowed, today=today)["values"] == v2["values"]
    finally:
        desk.inbox.db.close()


def test_unnamed_leader_does_not_promote_the_runner_up():
    from src.services import monthly_sources as stats

    rows = [
        dict(key="x", published="2026-11-21", Views="15100"),
        dict(key="x", published="2026-11-13", Views="3000", title="Runner-up"),
    ]
    values = stats.combine([(1, "2026-12-06", "", rows)], "2026-12-10")["2026-11"]["values"]
    assert values["xViews"] == 15100 and "xTitle" not in values


def test_explicit_inclusive_month_end_is_not_a_missing_report(tmp_path):
    from src.services import monthly_sources as stats

    for end, observed, ready in [
        ("2026-12-31", "2027-01-01", True),
        ("2026-12-31 08:00", "2027-01-01", False),
        ("2026-12-06", "2027-01-01", False),
        ("2026-12-31", "2026-12-31", False),
    ]:
        path = tmp_path / "XHS-WeChat.csv"
        path.write_text("platform,month,cutoff,followers,title,views,reads\n"
                        f"XHS,2026-12,{end},123,Alpha,45,\nWeChat,2026-12,{end},100,Beta,,65\n")
        rows = stats.read_table(path, path.name)
        pick = stats.combine([(1, observed, "", rows)], "2027-01-01")["2026-12"]
        values = pick["values"]
        assert all(s["date"] == end[:10] for s in pick["sources"].values())
        report = mo.compose("2026-12", values, {}, [], "2027-01-01")
        assert len(report["missing"]) == (0 if ready else 4)
