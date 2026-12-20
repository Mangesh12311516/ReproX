"""Offline S3 contract tests. Never construct a real AWS client."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from uuid import uuid4

import httpx
import pytest
from botocore.exceptions import ClientError

from backend import dashboard, main
from engine import faultlab
from engine.experiment import FaultExperimentResult
from engine.verification import VerificationReport
from sdk.capsule import FailureCapsule
from storage.cloud import CloudError, Connection, MAX_BYTES, S3Store
from storage.verifications import summarize


def failure(code):
    return ClientError({"Error": {"Code": code, "Message": "private account info"}}, "S3")


class FakeS3:
    def __init__(self):
        self.objects = {}
        self.error = None
        self.pages = 0

    def put_object(self, **params):
        assert params["ServerSideEncryption"] == "AES256"
        assert params["StorageClass"] == "STANDARD" and params["IfNoneMatch"] == "*"
        if self.error:
            raise failure(self.error)
        self.objects[params["Key"]] = params["Body"]

    def get_object(self, Key, **kwargs):
        if self.error:
            raise failure(self.error)
        if Key not in self.objects:
            raise failure("NoSuchKey")
        raw = self.objects[Key]
        return {"Body": BytesIO(raw), "ContentLength": len(raw)}

    def list_objects_v2(self, Prefix, ContinuationToken="0", **kwargs):
        if self.error:
            raise failure(self.error)
        self.pages += 1
        keys = sorted(k for k in self.objects if k.startswith(Prefix))
        start = int(ContinuationToken)
        return {"Contents": [{"Key": k} for k in keys[start:start + 2]],
                "IsTruncated": start + 2 < len(keys), "NextContinuationToken": str(start + 2)}


@pytest.fixture
def cloud(monkeypatch):
    fake = FakeS3()
    conn = Connection("synthetic-test", fake)
    incidents = S3Store(conn, "incidents", FailureCapsule, lambda c: c.summary)
    experiments = S3Store(conn, "experiments", FaultExperimentResult)
    reports = S3Store(conn, "verifications", VerificationReport, summarize)
    monkeypatch.setattr(main, "connection", conn)
    for module in (main, dashboard):
        monkeypatch.setattr(module, "store", incidents)
    for module in (main, faultlab):
        monkeypatch.setattr(module, "experiments", experiments)
    monkeypatch.setattr(main, "verifications", reports)
    monkeypatch.setattr(faultlab, "SUITE_DELAY_MS", 1)
    return fake


def local():
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://test")


@pytest.mark.asyncio
async def test_cloud_workflow(cloud, monkeypatch):
    async def deny(*args, **kwargs):
        pytest.fail("Unexpected live HTTP")

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", deny)
    async with local() as api:
        assert (await api.get("/storage")).json()["status"] == "list_verified"
        summary = (await api.post("/demo/incident")).json()
        key = summary["request_id"]
        assert (await api.get("/incidents?eligibility=true")).json() == [summary]
        assert (await api.get("/incidents/" + key)).json()["dependencies"][0]["status"] == 503
        assert (await api.post("/replay/" + key)).json()["outcome"] == "reproduced"
        results = (await api.post(f"/faults/{key}/suite")).json()["results"]
        history = (await api.get("/experiments")).json()
        assert len(results) == len(history) == 5
        for r in results:
            assert r in history and r["persisted"]
            assert (await api.get("/experiments/" + r["experiment_id"])).json() == r
        report = (await api.post("/verify/" + key)).json()
        assert report["verdict"] == "verified" and report["persisted"]
        assert report["baseline"]["pass_rate_percent"] == 40
        assert report["candidate"]["pass_rate_percent"] == 100
        assert (await api.get("/verifications/" + report["verification_id"])).json() == report
        assert (await api.get("/verifications")).json()[0]["verification_id"] == report["verification_id"]
        assert len(cloud.objects) == 7


def test_recent_order_and_validation(cloud):
    repo = main.store
    now = datetime.now(UTC)
    for day in range(5):
        repo.save(FailureCapsule(
            request_id=uuid4(), timestamp=now - timedelta(days=day), service="order-service",
            app_version="0.1.0", method="POST", path="/checkout", duration_ms=1,
            observed_status=500, exception_type=None, request_body={}, response_body={},
            dependencies=[], replay_blockers=["test"]))
    other = uuid4()
    for raw in (b"bad", b"x" * (MAX_BYTES + 1), next(iter(cloud.objects.values()))):
        cloud.objects[repo.key(other)] = raw
        with pytest.raises(ValueError):
            repo.get(other)
    assert [r.timestamp for r in repo.list(3)] == [now - timedelta(days=d) for d in range(3)]
    assert cloud.pages == 3
    with pytest.raises(FileNotFoundError):
        repo.get(uuid4())
    with pytest.raises(ValueError):
        repo.get("../other")


@pytest.mark.asyncio
@pytest.mark.parametrize("code", ["AccessDenied", "ExpiredToken", "NoSuchBucket", "SlowDown"])
async def test_aws_errors(cloud, code):
    cloud.error = code
    async with local() as api:
        status = (await api.get("/storage")).json()
        assert status["status"] == "unavailable" and "private" not in str(status)
        for path in ("/incidents", "/verifications", "/experiments", "/incidents/" + str(uuid4())):
            response = await api.get(path)
            assert response.status_code == 503 and "private" not in response.text
        assert (await api.post("/demo/incident")).status_code == 503
    assert not cloud.objects
    with pytest.raises(CloudError):
        main.store.get(uuid4())


@pytest.mark.asyncio
async def test_local_never_initializes_aws(monkeypatch):
    monkeypatch.setattr(Connection, "_connect", lambda *_: pytest.fail("Unexpected AWS call"))
    async with local() as api:
        assert (await api.get("/storage")).json() == {"backend": "local", "status": "configured"}
