from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.api.routers import review
from src.services.review import Conflict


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
