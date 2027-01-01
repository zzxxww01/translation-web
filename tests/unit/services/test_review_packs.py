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


def picture_set(export, counts, names=("01.png", "02.jpg", "03.png"), last=None):
    data = io.BytesIO()
    pictures = [b"\x89PNG\r\n\x1a\nA", b"\xff\xd8\xffB", last or b"\x89PNG\r\n\x1a\nC"]
    with ZipFile(data, "w") as z:
        for name, blob in zip(names, pictures):
            z.writestr(name, blob)
    sha = hashlib.sha256(data.getvalue()).hexdigest()
    path = export.path.with_name(sha + ".zip")
    path.write_bytes(data.getvalue())
    export.raw["deliveryPack"].update(sha=sha, kind="pictures", count=3, pictureCounts=counts)
    export.state["delivery"] = delivery.info(export.raw, [], detail=True)
    return sha, path, pictures


def test_pictures_follow_their_captions_and_verify_the_exact_archive(export, monkeypatch):
    sha, path, pictures = picture_set(export, [1, 2])
    assert export.state["delivery"]["pack"]["sets"] == [["1"], ["2", "3"]]
    for index, blob in enumerate(pictures, 1):
        response = review.download_picture("id", index, "2", sha)
        assert response.body == blob
        assert response.media_type == ("image/jpeg" if index == 2 else "image/png")
        assert response.headers["x-content-type-options"] == "nosniff"
        assert "no-store" in response.headers["cache-control"]
    for pos, version, stamp in [(0, "2", sha), (4, "2", sha), (1, "3", sha), (1, "2", "b" * 64)]:
        with pytest.raises(HTTPException) as exc:
            review.download_picture("id", pos, version, stamp)
        assert exc.value.status_code == 409
    values = iter([export.state, dict(export.state, blocked=True)])
    with monkeypatch.context() as m:
        m.setattr(review, "_item", lambda key: next(values))
        with pytest.raises(HTTPException):
            review.download_picture("id", 1, "2", sha)
    path.write_bytes(path.read_bytes()[:-1] + b"!")
    with pytest.raises(HTTPException):
        review.download_picture("id", 2, "2", sha)


@pytest.mark.parametrize("counts", [None, [], [2], [3, 0], [-1, 4], [True, 2], "3", [1, 2.0]])
def test_legacy_and_invalid_pictures_allow_only_whole_pack(export, counts):
    sha, _, _ = picture_set(export, counts)
    assert "sets" not in export.state["delivery"]["pack"]
    assert review.download_pack("id", "2", sha).status_code == 200
    with pytest.raises(HTTPException):
        review.download_picture("id", 1, "2", sha)


@pytest.mark.parametrize("names,last", [
    (("01.png", "02.jpg", "../03.png"), None),
    (("01.png", "02.jpg", "03.png"), b"<svg></svg>"),
    (("01.png", "02.jpg"), None),
])
def test_no_picture_from_wrong_member_type_or_count(export, names, last):
    sha, _, _ = picture_set(export, [3], names, last)
    with pytest.raises(HTTPException) as e:
        review.download_picture("id", 3, "2", sha)
    assert e.value.status_code == 409


def test_video_set_cannot_be_used_as_an_image_source(export):
    with pytest.raises(HTTPException):
        review.download_picture("id", 1, "2", export.sha)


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
