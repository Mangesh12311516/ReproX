from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from backend.main import app
from storage.local import store
from storage.experiments import experiments
from storage.verifications import verifications

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def isolate(tmp_path, monkeypatch):
    for name, collection in (("incidents", store), ("experiments", experiments),
                             ("verifications", verifications)):
        monkeypatch.setattr(collection, "directory", tmp_path / name)


def client(peer="127.0.0.1", host="127.0.0.1:8000"):
    transport = httpx.ASGITransport(app=app, client=(peer, 32123))
    return httpx.AsyncClient(transport=transport, base_url="http://" + host)


@pytest.mark.parametrize("peer,headers", [
    ("192.0.2.10", {"X-Forwarded-For": "127.0.0.1"}),
    ("127.0.0.1", {"Sec-Fetch-Site": "cross-site"}),
    ("127.0.0.1", {"Origin": "https://example.test"}),
    ("127.0.0.1", {"Origin": "null"}),
    ("127.0.0.1", {"Origin": "http://127.0.0.1:9999"}),
    ("127.0.0.1", {"Host": "example.test", "Origin": "http://example.test"}),
    ("127.0.0.1", {"Sec-Fetch-Site": "same-site"}),
    ("127.0.0.1", [("Origin", "http://127.0.0.1:8000"), ("Origin", "null")]),
])
async def test_reject_before_execution(peer, headers, tmp_path):
    key = uuid4()
    async with client(peer) as api:
        for path in ("/demo/incident", f"/verify/{key}", f"/replay/{key}",
                     f"/faults/{key}", f"/faults/{key}/suite"):
            response = await api.post(path, headers=headers)
            assert response.status_code == 403
        assert (await api.get("/incidents", headers=headers)).status_code == 403
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("peer,host", [
    ("127.0.0.1", "127.0.0.1:5173"), ("127.0.0.1", "localhost:4173"),
    ("::1", "[::1]:8000"),
])
async def test_allow_local_browser_and_cli(peer, host):
    async with client(peer, host) as api:
        headers = {"Origin": "http://" + host, "Sec-Fetch-Site": "same-origin"}
        response = await api.post("/demo/incident", headers=headers)
        assert response.status_code == 201
        replay = await api.post("/replay/" + response.json()["request_id"])
        assert replay.json()["outcome"] == "reproduced"


async def test_no_false_capture_log(monkeypatch, capsys):
    def broken(capsule):
        raise PermissionError("private path")

    monkeypatch.setattr(store, "save", broken)
    async with client() as api:
        response = await api.post("/demo/incident")
    output = capsys.readouterr().out
    assert response.status_code == 503
    assert "Incident captured:" not in output
    assert "storage failed" in output
    assert "private path" not in output + response.text


async def test_storage_unavailable(monkeypatch):
    def denied(*args):
        raise PermissionError("private path")

    monkeypatch.setattr(Path, "iterdir", denied)
    for collection in (store, experiments, verifications):
        monkeypatch.setattr(collection, "get", denied)
    async with client() as api:
        for collection in ("incidents", "verifications", "experiments"):
            for suffix in ("", "/" + str(uuid4())):
                response = await api.get("/" + collection + suffix)
                assert response.status_code == 503
                assert response.json() == {"detail": "Local storage unavailable"}
        key = uuid4()
        for path in (f"/verify/{key}", f"/replay/{key}", f"/faults/{key}", f"/faults/{key}/suite"):
            response = await api.post(path, json={"fault_type": "normal"})
            assert response.status_code == 503
            assert response.json() == {"detail": "Local storage unavailable"}
