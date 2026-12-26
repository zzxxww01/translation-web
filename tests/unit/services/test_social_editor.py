import asyncio

from src.services import social_intake as gate
from src.services import social_editor as editor
from src.services.slack_store import SlackStore

C = "C12345678"
P = "C77777777"
T = "1770000000.123456"
M = "U44444444"
OPS = "U55555555"
RULES = {"publishers": [OPS], "aliases": ["Editor"]}
TEXT = (
    "We ran the latest comparison across several accelerators. Our new throughput measurements are ready."
)
URL = "https://x.com/SemiAnalysis_/status/1234567890123456789"


def m(i, text, user=OPS, **kw):
    return dict(ts=f"177000000{i}.123456", thread_ts=T, text=text, user=user, **kw)


def topic(*records):
    return [m(0, TEXT, user="U444"), *records]


def propose(raw):
    d = gate.evaluate(raw, M, RULES)
    return editor.proposal(raw, d, M, RULES, since=1)


def test_publication_requires_actual_proof_and_relevant_material():
    assert not propose(topic(m(1, f"will post tomorrow <@{M}>")))
    assert not propose(topic(m(1, "posted"), m(2, "hold off")))
    assert not propose(topic(m(1, "posted"), m(2, "posted to XHS", user=M)))
    assert not propose(topic(m(1, "posted", user="U404")))
    assert not propose(topic(m(1, "not posted yet")))
    assert not propose(topic(m(1, "sch 8", user=OPS)))
    assert propose(topic(m(1, "posted on socials")))["state"] == "judge"
    assert (
        propose(topic(m(1, "posted on socials")))["event"]
        == propose(topic(m(1, "posted on socials"), m(2, "posted on socials"), m(3, "thanks")))["event"]
    )
    assert (
        propose(topic(m(1, "posted on socials"), m(2, "correction: replace 20 with 35")))["event"]
        != propose(topic(m(1, "posted on socials")))["event"]
    )


def test_short_named_order_after_chinese_preview_reopens_the_same_source():
    preview = m(2, "Chinese version", user=M, files=[{"id": "F1", "mimetype": "image/png"}])
    raw = topic(m(1, f"poasted <@{M}> for china"), preview)
    assert not propose(raw)
    for body in (f"please post <@{M}>!", f"<@{M}> pls repost this", f"<@{M}> 帮我发一下"):
        updated = [*raw, m(3, body, user="U123")]
        job = propose(updated)
        assert job and job["direct"] and job["proofs"][-1] == updated[-1]["ts"]
        assert job["parts"] == [T]
        assert not propose([*updated, m(4, "not ready, hold off")])
    for body in (f"<@{M}> can we post?", f"please post <@U321>!", f"<@{M}> post after approval"):
        assert not propose([*raw, m(3, body, user="U123")])


def test_card_requires_authentic_url_no_fabricated_evidence():
    raw = [m(0, f"POASTED <@{M}> {URL}", attachments=[{"text": TEXT, "from_url": URL}])]
    proposal = propose(raw)
    assert proposal["cards"] == [raw[0]["ts"]]
    reply = {
        "state": "send",
        "proof": 0,
        "parts": [],
        "card": 0,
        "platform": "微信",
        "why": "官号已发实测",
    }
    out = editor.resolve(raw, proposal, reply)
    assert out["state"] == "go" and out["card"] == raw[0]["ts"] and out["direct"]
    assert editor.resolve(raw, proposal, dict(reply, proof=1))["state"] != "go"
    assert editor.resolve(raw, proposal, dict(reply, card=1))["state"] != "go"
    assert editor.resolve(raw, proposal, dict(reply, state="wait"))["state"] != "go"
    assert not propose(
        [m(0, "posting rn " + URL, attachments=[{"text": "A different release…", "from_url": URL}])]
    )


def test_model_cache_and_withdrawal(tmp_path):
    raw = topic(m(1, "posted on socials"))
    req = propose(raw)
    db = SlackStore(tmp_path / "copy.db")
    db.upsert(C, raw, True)
    ((key, rev),) = db.social_changes(C)
    db.social_checked(C, key, rev, req)
    calls = []

    async def model(prompt):
        calls.append(prompt)
        return {
            "state": "send",
            "proof": 1,
            "parts": [0],
            "card": -1,
            "why": "确认上线",
            "platform": "小红书",
        }

    async def run():
        return await editor.poll(db, [C], tmp_path, M, {C: RULES}, model)

    assert asyncio.run(run()) == 1
    assert db.social_current(C, T)["state"] == "go"
    assert asyncio.run(run()) == 0 and len(calls) == 1
    db.upsert(C, [m(2, "posted again")], False)
    ((key, rev),) = db.social_changes(C)
    db.social_checked(C, key, rev, propose(db.thread(C, T)))
    assert asyncio.run(run()) == 1 and len(calls) == 1
    assert db.social_current(C, T)["state"] == "go"
    db.upsert(C, [m(3, "correction: 35 not 20")], False)
    ((key, rev),) = db.social_changes(C)
    db.social_checked(C, key, rev, propose(db.thread(C, T)))

    async def race(prompt):
        db.upsert(C, [m(4, "do not post")], False)
        return await model(prompt)

    asyncio.run(editor.poll(db, [C], tmp_path, M, {C: RULES}, race))
    assert not db.social_active(C)
    assert db.social_changes(C)
    db.close()


def test_cross_channel_lookup_resolves_reply_inside_enterprise_url(tmp_path):
    link = f"https://demo.enterprise.slack.com/archives/{C}/p1770000001123456?thread_ts={T}&amp;cid={C}"
    raw = [m(0, f"<@{M}> please repost this to WeChat {link}")]
    result = gate.evaluate(raw, M, RULES)
    assert result["refs"] == [[C, T]]
    assert editor.referral(raw, M, RULES, C)["state"] == "link"
    assert not editor.referral([m(0, f"don't post this <@{M}> {link}")], M, RULES, C)
    assert not editor.referral([m(0, f"Would this work? {link}")], M, RULES, C)
    db = SlackStore(tmp_path / "test.db")
    db.upsert(C, topic(m(1, "sch")), True)
    ((k, r),) = db.social_changes(C)
    db.social_checked(C, k, r, {"state": "wait"})
    db.seed_topics(C, {"one": [T]})
    assert len(db.social_changes(C)) == 1
    ((k, r),) = db.social_changes(C)
    db.social_checked(C, k, r, {"state": "wait"})
    db.seed_topics(C, {"one": [T]})
    assert not db.social_changes(C)
    db.close()


def test_topic_and_format_are_independent():
    from src.services.review_types import social_topic

    assert social_topic("GPU 数据中心的电网扩建", "") == "数据中心与能源"
    assert social_topic("DeepSeek 推理每秒吞吐量", "") == "推理与评测"
    assert social_topic("AI 智能体如何规划任务", "") == "模型与应用"
    assert social_topic("英特尔新制程", "") == "芯片与供应链"


def test_chinese_assignment_to_confirmed_thread_survives_restart_and_deletion(tmp_path):
    from types import SimpleNamespace
    from src.services.social_feed import approved, sync_referrals

    db = SlackStore(tmp_path / "test.db")
    db.upsert(C, topic(m(1, "sch tomorrow")), True)
    ((k, r),) = db.social_changes(C)
    db.social_checked(C, k, r, gate.evaluate(db.thread(C, T), M, RULES))
    link = f"https://demo.enterprise.slack.com/archives/{C}/p1770000001123456?thread_ts={T}&amp;cid={C}"
    box = SimpleNamespace(db=db)
    origin = m(0, f"Editor, does this kind of post work? {link}")
    db.upsert(P, [origin], True)

    def sweep():
        sync_referrals(box, tmp_path, P, C, M, RULES, 1)
        return dict(approved(db, C, [P]))

    assert not sweep()
    db.upsert(P, [dict(m(1, "I'll try posting this on XHS", user=M), thread_ts=None)], True)
    assert sweep()[T]["viaCid"] == P
    assert sweep()[T]["platform"] == "小红书"
    db.mark_deleted(P, [T])
    assert not sweep()
    db.close()
