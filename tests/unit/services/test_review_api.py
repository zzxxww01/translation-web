from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import review
from src.services.review import Conflict


def test_cold_worker_and_board_share_one_desk(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier, Event
    from types import SimpleNamespace

    start, duplicate = Barrier(3), Event()
    constructed = []
    inbox = SimpleNamespace(conversations=lambda: [])

    def actor():
        start.wait(timeout=5)
        return "same-owner"

    def build(*args, **kwargs):
        desk = SimpleNamespace(inbox=inbox, rows={})
        constructed.append(desk)
        if len(constructed) > 1:
            duplicate.set()
        duplicate.wait(0.2)  # overlap the first load from disk
        return desk

    monkeypatch.setattr(review.leaf_intake, "actor", actor)
    monkeypatch.setattr(review.leaf, "workspace", lambda: SimpleNamespace(root=tmp_path))
    monkeypatch.setattr(review, "get_slack_inbox", lambda: inbox)
    monkeypatch.setattr(review.post_drafts, "get_draft_store", lambda: None)
    monkeypatch.setattr(review, "Desk", build)
    review._desk.cache_clear()
    try:
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(review._current) for _ in range(3)]
            worker, board, reports = [f.result(timeout=7)[0] for f in futures]
        assert len(constructed) == 1
        worker.rows["draft"] = "ready"
        assert board.rows["draft"] == reports.rows["draft"] == "ready"
    finally:
        review._desk.cache_clear()


def test_absent_account_has_no_demo_rows(monkeypatch):
    api = FastAPI()
    api.include_router(review.router)
    monkeypatch.setattr(review, "_connected", lambda: False)
    response = TestClient(api).get("/review")
    assert response.json()["items"] == [] and not response.json()["enabled"]
    assert response.headers["cache-control"] == "no-store"


def test_review_version_and_access(monkeypatch):
    class Fake:
        def detail(self, key, allowed, command):
            assert allowed == {"C": "ch"}
            if key != "known":
                raise KeyError(key)
            if command and command["version"] != "1":
                raise Conflict("内容已变化")
            return command or {"state": "ready"}

    api = FastAPI()
    api.include_router(review.router)
    monkeypatch.setattr(review, "_current", lambda: (Fake(), {"C": "ch"}))
    client = TestClient(api)
    assert client.get("/review/unknown").status_code == 404
    assert client.get("/review/known").json() == {"state": "ready"}
    assert client.post("/review/known", json={"op": "copy", "version": "0"}).status_code == 409
    assert client.post("/review/known", json={"op": "publish", "version": "1"}).status_code == 422
    body = {"op": "copy", "version": "1"}
    assert client.post("/review/known", json=body).json() == body


def test_source_image_bundle_checks_version_and_scope_and_ignores_original_paths(tmp_path, monkeypatch):
    from io import BytesIO
    from types import SimpleNamespace
    from zipfile import ZipFile

    received = []

    def download(fid):
        received.append(fid)
        image = tmp_path / fid
        image.write_bytes(b"content")
        return image, "image/png", "../not-a-filename"

    def detail(key, allowed, command):
        if key != "row" or "C" not in allowed:
            raise KeyError()
        return {"version": "1", "materials": {"files": [
            {"id": "F1234567", "kind": "image"}, {"id": "F9999999", "kind": "video"},
        ]}}

    desk = SimpleNamespace(detail=detail, inbox=SimpleNamespace(file=download))
    api = FastAPI()
    api.include_router(review.router)
    monkeypatch.setattr(review, "_current", lambda: (desk, {"C": "news"}))
    client = TestClient(api)
    assert client.get("/review/absent/images?version=1").status_code == 404
    assert client.get("/review/row/images?version=2").status_code == 409
    assert not received
    result = client.get("/review/row/images?version=1")
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
    with ZipFile(BytesIO(result.content)) as bundle:
        assert bundle.namelist() == ["01.png"] and bundle.read("01.png") == b"content"
    assert received == ["F1234567"]
