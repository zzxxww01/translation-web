"""A prepared export must stay paired with its original inputs and current account."""
from __future__ import annotations

import hashlib
import io
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from fastapi import HTTPException

from src.api.routers import review
from src.services import review_delivery as delivery


@pytest.fixture
def export(tmp_path, monkeypatch):
    data = io.BytesIO()
    with ZipFile(data, "w") as z:
        z.writestr("clip.srt", "1\n00:00:00,000 --> 00:00:01,000\n测试\n")
    body = data.getvalue()
    sha = hashlib.sha256(body).hexdigest()
    owner = tmp_path / "review"
    dest = owner / "delivery" / "packs" / (sha + ".zip")
    dest.parent.mkdir(parents=True)
    dest.write_bytes(body)
    social = dict(historyOnly=True, mediaStamp="m", material="s", videoIds=["F11111111", "F22222222"])
    raw = dict(source="post", social=social, title="两段", body="【1/2】甲\n第一条\n\n【2/2】乙\n第二条")
    raw["deliveryPack"] = dict(source=delivery.pack_stamp(raw), sha=sha, kind="subtitle", count=2,
                               sets=[["F11111111"], ["F22222222"]])
    state = dict(version="2", state="ready", blocked=False, historyOnly=True, delivery=delivery.info(raw, []))
    monkeypatch.setattr(review, "_item", lambda key: state)
    monkeypatch.setattr(review, "_current", lambda: (SimpleNamespace(path=owner), {}))
    return SimpleNamespace(state=state, raw=raw, path=dest, sha=sha, body=body)


def test_current_export_and_caption_pairing(export):
    info = export.state["delivery"]
    assert info["pack"]["sets"] == [["F11111111"], ["F22222222"]]
    assert "source" not in info["pack"]
    response = review.download_pack("id", "2", export.sha)
    assert response.body == export.body
    assert response.media_type == "application/zip" and response.headers["cache-control"] == "no-store"


def test_pack_hidden_after_replacement_or_promoting_to_live_queue(export):
    raw = export.raw
    assert not delivery.info(dict(raw, source="changed"), []).get("pack")
    # Manual wording changes can keep the same subtitle files.
    assert delivery.info(dict(raw, body="新稿"), [])["pack"]["sha"] == export.sha
    for patch in [dict(mediaStamp="new"), dict(material="revision"), dict(historyOnly=False),
                  dict(videoIds=["F12345678"]), dict(missingFiles=1)]:
        assert not delivery.info(dict(raw, social=raw["social"] | patch), []).get("pack")


def test_export_rejects_stale_versions_corruption_and_outside_paths(export, monkeypatch):
    for version, sha in (("3", export.sha), ("2", "f" * 64), ("2", "../x")):
        with pytest.raises(HTTPException) as e:
            review.download_pack("id", version, sha)
        assert e.value.status_code == 409
    export.path.write_bytes(b"short")
    with pytest.raises(HTTPException):
        review.download_pack("id", "2", export.sha)
    export.path.write_bytes(export.body)
    values = iter([export.state, dict(export.state, blocked=True)])
    monkeypatch.setattr(review, "_item", lambda key: next(values))
    with pytest.raises(HTTPException) as e:
        review.download_pack("id", "2", export.sha)
    assert e.value.status_code == 409


def test_pack_never_follows_link_outside_owner(export, tmp_path):
    target = tmp_path / "other.zip"
    export.path.rename(target)
    try:
        export.path.symlink_to(target)
    except OSError:
        pytest.skip("symlinks unavailable")
    with pytest.raises(HTTPException):
        review.download_pack("id", "2", export.sha)


def test_video_is_versioned_and_only_the_selected_rendition_can_be_served(export, monkeypatch):
    from src.services import review_delivery

    body = b"\x00\x00\x00\x20ftypisom" + bytes(100)
    sha = hashlib.sha256(body).hexdigest()
    output = export.path.parent / (sha + ".mp4")
    output.write_bytes(body)
    pack = export.raw["deliveryPack"]
    clip = dict(sha=sha, name="带字幕.mp4", size=len(body))
    pack["cuts"] = {"F11111111": clip, "FSKIPPED00": clip}
    data = review_delivery.info(export.raw, [])
    assert "cuts" not in data["pack"]
    export.state["delivery"] = review_delivery.info(export.raw, [], detail=True)
    assert list(export.state["delivery"]["pack"]["cuts"]) == ["F11111111"]
    response = review.download_clip("id", "F11111111", "2", sha)
    assert response.media_type == "video/mp4" and response.path == output
    assert response.headers["content-disposition"].startswith("inline")
    assert "no-store" in response.headers["cache-control"]
    for fid, version, stamp in (("FSKIPPED00", "2", sha), ("F11111111", "1", sha), ("F11111111", "2", "x"*64)):
        with pytest.raises(HTTPException):
            review.download_clip("id", fid, version, stamp)
    # A same-size overwrite in one filesystem clock tick can preserve every
    # stat field. Reproduce that case even on high-resolution filesystems.
    original_stat = type(output).stat
    stamp_before = output.stat()

    def unchanged_stamp(path, *args, **kwargs):
        return stamp_before if path == output else original_stat(path, *args, **kwargs)

    monkeypatch.setattr(type(output), "stat", unchanged_stamp)
    output.write_bytes(body[:-1] + b"X")
    for download in (False, True):
        with pytest.raises(HTTPException) as exc:
            review.download_clip("id", "F11111111", "2", sha, download=download)
        assert exc.value.status_code == 409
    output.write_bytes(body)
    assert review.download_clip("id", "F11111111", "2", sha, download=True).path == output
