import httpx
import pytest

from backend.main import app
from storage.local import store

pytestmark = pytest.mark.asyncio


async def test_demo(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "directory", tmp_path)

    async def deny(*args, **kwargs):
        pytest.fail("Network transport reached")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                 base_url="http://test") as client:
        result = await client.post("/demo/incident")
        assert result.status_code == 201
        data = result.json()
        assert data["replay_blocker"] is None and data["observed_status"] == 500
        key = data["request_id"]
        capsule = store.get(key)
        assert capsule.request_body.data["amount"] == 7500
        assert capsule.dependencies[0].status == 503
        assert (await client.get("/incidents?eligibility=true")).json() == [data]
        assert "replay_blocker" not in (await client.get("/incidents")).json()[0]
        assert (await client.post(f"/replay/{key}")).json()["outcome"] == "reproduced"
        assert len(store.list()) == 1
        capsule.replay_blockers.append("blocked")
        store.save(capsule)
        assert (await client.get("/incidents?eligibility=true")).json()[0]["replay_blocker"]


async def test_demo_restrictions(tmp_path, monkeypatch):
    monkeypatch.setattr(store, "directory", tmp_path)

    def broken(capsule):
        raise OSError("private")

    monkeypatch.setattr(store, "save", broken)
    for host, status in [("192.0.2.1", 403), ("127.0.0.1", 503)]:
        transport = httpx.ASGITransport(app=app, client=(host, 1000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/demo/incident")
            assert response.status_code == status and "private" not in response.text
    assert not store.list()
