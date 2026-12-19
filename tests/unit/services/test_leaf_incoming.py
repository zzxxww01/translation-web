from types import SimpleNamespace
from src.services.leaf_sources import SlackSource


def test_channel_media_finds_intermediate_replies_and_preserves_versions():
    def messages(channel_ids, since, limit):
        assert set(channel_ids) == {"C11"}
        return [
            dict(channel_id="C11", thread_ts="1700000000.1", ts=f"170000000{n}.2",
                 files=[dict(id="F01", version=v, name="Talk.wav", mimetype="audio/wav", url_private="redacted")])
            for n, v in enumerate(("one", "two", "two"))
        ] + [dict(channel_id="C11", ts="1700000004.1", text="end of thread")]

    inbox = SimpleNamespace(
        conversations=lambda: [dict(id="C11", name="media", kind="channel"), dict(id="D22", name="dm", kind="im")],
        db=SimpleNamespace(messages_in=messages),
        normalize_message=lambda cid, msg: msg,
    )
    items = SlackSource(inbox).incoming()
    assert [(i["version"], i["thread"]) for i in items] == [("two", "1700000000.1"), ("one", "1700000000.1")]
    assert all(i["target"] == "F01" and i["kind"] == "audio" for i in items)
    assert "redacted" not in str(items)
